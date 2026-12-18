"""Generate 2 years of mock Games Workshop distribution supply chain data.

Writes raw files (CSV / newline-delimited JSON) to a landing directory that the
Bronze layer ingests with Auto Loader:

  <output>/products/            product master CDC feed (price + lifecycle changes)
  <output>/distribution_centers/
  <output>/suppliers/
  <output>/customers/
  <output>/release_calendar/
  <output>/sales_orders/        monthly CSV, order lines (with injected DQ issues)
  <output>/shipments/           monthly CSV, shipped order lines
  <output>/inventory_snapshots/ monthly CSV, daily end-of-day stock per SKU x DC
  <output>/purchase_orders/     monthly NDJSON
  <output>/po_receipts/         monthly NDJSON

Demand, inventory, replenishment and shipments come from one day-by-day
simulation so the datasets reconcile with each other.

Run locally:   python generate_mock_data.py --output /tmp/gw_landing
Run on Databricks (job task): --output /Volumes/<catalog>/bronze/raw_landing
"""

import argparse
import os
import shutil
import sys

import numpy as np
import pandas as pd

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:  # running as a notebook cell
    pass

import catalog_gw as gw  # noqa: E402
import dq_injection as dq  # noqa: E402

FAMILY_CODE = {
    "combat_patrol": 71, "40k_unit": 48, "codex": 41, "spearhead": 70, "aos_unit": 96, "battletome": 79,
    "kill_team": 102, "horus_heresy": 31, "underworlds": 110, "starter": 40, "paint_base": 21,
    "paint_layer": 22, "paint_shade": 24, "paint_contrast": 29, "paint_technical": 27, "spray": 62,
    "tool": 66, "brush": 63, "novel": 60, "white_dwarf": 99, "edition_box": 1,
}
POPULAR_FACTIONS = {"Space Marines": 1.9, "Stormcast Eternals": 1.5, "Necrons": 1.3, "Tyranids": 1.3,
                    "Skaven": 1.25, "Orks": 1.2, "Astra Militarum": 1.15}
PRICE_CHANGE_DATES = ["2025-04-01", "2026-04-01"]
CARRIERS = {"DC-MEM": ["UPS", "FedEx"], "DC-NOT": ["DPD", "Royal Mail"], "DC-EUR": ["DHL", "GLS"],
            "DC-SYD": ["StarTrack", "Australia Post"]}
CITIES = {
    "US": ["Memphis", "Chicago", "Seattle", "Austin", "Denver", "Atlanta", "Boston", "Portland", "Phoenix", "Columbus"],
    "CA": ["Toronto", "Vancouver", "Calgary", "Ottawa"], "MX": ["Mexico City", "Monterrey"],
    "GB": ["Nottingham", "London", "Manchester", "Leeds", "Bristol", "Glasgow", "Birmingham", "Cardiff"],
    "IE": ["Dublin", "Cork"], "DE": ["Berlin", "Hamburg", "Munich", "Cologne"], "FR": ["Paris", "Lyon", "Lille"],
    "NL": ["Amsterdam", "Utrecht"], "ES": ["Madrid", "Barcelona"], "IT": ["Milan", "Rome"],
    "SE": ["Stockholm", "Gothenburg"], "PL": ["Warsaw", "Krakow"], "AU": ["Sydney", "Melbourne", "Brisbane", "Perth"],
    "NZ": ["Auckland", "Wellington"], "JP": ["Tokyo", "Osaka"],
}
STOCKIST_WORDS_A = ["Dice", "Dragon", "Iron", "Warp", "Golden", "Crimson", "Rolling", "Knight's", "Wyvern", "Arcane",
                    "Hobby", "Tabletop", "Fortress", "Banner", "Citadel"]
STOCKIST_WORDS_B = ["Games", "Hobbies", "Emporium", "Gaming Lounge", "Hobby Centre", "Wargames", "Collectibles"]


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True)
    p.add_argument("--start-date", default="2024-11-01")
    p.add_argument("--end-date", default="2026-10-31")
    p.add_argument("--seed", type=int, default=40000)
    p.add_argument("--clean", action="store_true", help="delete existing files in --output first")
    return p.parse_args()


# --------------------------------------------------------------------------
# Master data
# --------------------------------------------------------------------------
def saturdays_between(start, end):
    days = pd.date_range(start, end, freq="D")
    return days[days.dayofweek == 5]


def build_products(rng, start, end):
    items = []  # (family, name, faction)
    for faction, units in gw.FORTY_K_FACTIONS.items():
        items.append(("combat_patrol", f"Combat Patrol: {faction}", faction))
        items += [("40k_unit", f"{faction}: {u}", faction) for u in units]
        items.append(("codex", f"Codex: {faction}", faction))
    for faction, units in gw.AOS_FACTIONS.items():
        items.append(("spearhead", f"Spearhead: {faction}", faction))
        items += [("aos_unit", f"{faction}: {u}", faction) for u in units]
        items.append(("battletome", f"Battletome: {faction}", faction))
    items += [("kill_team", n, None) for n in gw.KILL_TEAMS]
    items += [("horus_heresy", n, None) for n in gw.HORUS_HERESY]
    items += [("underworlds", n, None) for n in gw.UNDERWORLDS]
    items += [("starter", n, None) for n in gw.STARTERS]
    for fam, names in gw.PAINTS.items():
        items += [(fam, f"{gw.FAMILY[fam][1]}: {n}" if fam != "spray" else n, None) for n in names]
    items += [("tool", n, None) for n in gw.TOOLS]
    items += [("brush", n, None) for n in gw.BRUSHES]
    items += [("novel", f"Black Library: {n}", None) for n in gw.NOVELS]
    items.append(("white_dwarf", "White Dwarf Monthly", None))

    start_ts, end_ts = pd.Timestamp(start), pd.Timestamp(end)
    window_sats = saturdays_between(start_ts + pd.Timedelta(days=30), end_ts - pd.Timedelta(days=45))
    edition_launch = pd.Timestamp(gw.EDITION_LAUNCH["launch_date"])
    post_edition_sats = window_sats[window_sats > edition_launch + pd.Timedelta(days=7)]

    rows, seq = [], {}
    for fam, name, faction in items:
        cat, sub, sup, price, cost_ratio, case_pack, weight, base_lines, mean_qty = gw.FAMILY[fam]
        seq[fam] = seq.get(fam, 0) + 1
        launch, limited = None, False
        if fam in gw.LAUNCH_FAMILIES and rng.random() < 0.30:
            # New 40K codexes release in waves after the edition launch
            pool = post_edition_sats if fam == "codex" else window_sats
            launch = pd.Timestamp(rng.choice(pool))
            limited = fam in {"kill_team", "combat_patrol", "spearhead"} and rng.random() < 0.25
        if launch is None:
            launch = start_ts - pd.Timedelta(days=int(rng.integers(60, 1800)))
        rows.append(dict(
            family=fam, product_name=name, faction=faction, category=cat, subcategory=sub, supplier_id=sup,
            gbp_price=round(price * rng.uniform(0.9, 1.15), 2) if not fam.startswith("paint") else price,
            cost_ratio=cost_ratio, case_pack=case_pack, weight_kg=weight,
            base_lines=base_lines * rng.lognormal(0, 0.45) * POPULAR_FACTIONS.get(faction, 1.0),
            mean_qty=mean_qty, launch_date=launch, is_limited_edition=limited,
        ))
    # Edition launch box: limited, huge pre-order, halo effect across 40K
    rows.append(dict(
        family="edition_box", product_name=gw.EDITION_LAUNCH["name"], faction=None, category="Warhammer 40,000",
        subcategory="Launch Box", supplier_id="SUP-GWF", gbp_price=165.0, cost_ratio=0.30, case_pack=3,
        weight_kg=3.2, base_lines=1.2, mean_qty=1.8, launch_date=edition_launch, is_limited_edition=True,
    ))
    seq["edition_box"] = 1

    df = pd.DataFrame(rows)
    df["sku"] = [f"GW-{FAMILY_CODE[f]:02d}-{i:03d}" for f, i in
                 zip(df.family, df.groupby("family").cumcount() + 1)]
    df["unit_cost_gbp"] = (df.gbp_price * df.cost_ratio).round(2)
    df["in_window_launch"] = df.launch_date >= start_ts
    df["preorder_date"] = df.launch_date - pd.Timedelta(days=7)

    # A few established, non-paint lines get "Last Chance to Buy" and are discontinued
    df["lctb_date"] = pd.NaT
    eligible = (~df.in_window_launch) & (~df.family.str.startswith("paint")) & (df.family != "white_dwarf")
    pick = df[eligible].sample(frac=0.06, random_state=int(rng.integers(1e9))).index
    lctb_days = rng.integers(120, (end_ts - start_ts).days - 60, size=len(pick))
    df.loc[pick, "lctb_date"] = [start_ts + pd.Timedelta(days=int(d)) for d in lctb_days]

    # Annual price rises (~85% of range each April)
    for i, d in enumerate(PRICE_CHANGE_DATES):
        bump = np.where(rng.random(len(df)) < 0.85, rng.uniform(1.03, 1.08, len(df)), 1.0)
        prev = df.gbp_price if i == 0 else df[f"gbp_price_v{i}"]
        df[f"gbp_price_v{i + 1}"] = (prev * bump).round(2)
    return df.reset_index(drop=True)


def build_customers(rng):
    rows, n = [], 0
    dc_ids = [d[0] for d in gw.DCS]
    dc_share = np.array([d[5] for d in gw.DCS])
    for ctype, count, _, _ in gw.CUSTOMER_TYPES:
        for i in range(count):
            if ctype == "Webstore":
                dc = dc_ids[i]
                country = gw.COUNTRIES_BY_DC[dc][0][0]
                name = f"Warhammer Webstore ({dict((d[0], d[3]) for d in gw.DCS)[dc]})"
                city = None
            else:
                dc = rng.choice(dc_ids, p=dc_share / dc_share.sum())
                ctry, w = zip(*gw.COUNTRIES_BY_DC[dc])
                country = rng.choice(ctry, p=np.array(w) / sum(w))
                city = rng.choice(CITIES[country])
                name = (f"Warhammer {city}" if ctype == "Warhammer Store"
                        else f"{rng.choice(STOCKIST_WORDS_A)} {rng.choice(STOCKIST_WORDS_B)} {city}")
            n += 1
            rows.append(dict(customer_id=f"CUS-{n:05d}", customer_name=name, customer_type=ctype,
                             country=country, city=city, home_dc_id=dc,
                             open_date=str((pd.Timestamp("2010-01-01") + pd.Timedelta(days=int(rng.integers(0, 5200)))).date())))
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------
# Demand
# --------------------------------------------------------------------------
def seasonal_index(dates):
    dow = np.array([1.10, 1.00, 1.00, 1.05, 1.10, 1.30, 0.50])[dates.dayofweek]
    month = np.array([0.85, 0.90, 0.95, 0.95, 0.95, 1.00, 0.95, 0.95, 1.00, 1.05, 1.25, 1.45])[dates.month - 1]
    idx = dow * month
    for y in sorted(set(dates.year)):
        nov = pd.date_range(f"{y}-11-01", f"{y}-11-30")
        black_friday = nov[nov.dayofweek == 3][3] + pd.Timedelta(days=1)  # day after 4th Thursday
        idx = np.where((dates >= black_friday - pd.Timedelta(days=3)) & (dates <= black_friday + pd.Timedelta(days=3)),
                       idx * 1.7, idx)
        idx = np.where((dates >= pd.Timestamp(f"{y}-12-24")) & (dates <= pd.Timestamp(f"{y}-12-26")), idx * 0.25, idx)
    trend = 1 + 0.06 * (dates - dates[0]).days / 365.0
    return idx * trend


def build_demand_rates(rng, products, dates):
    """Expected order lines per day for every SKU x DC series, shape (N, T)."""
    T, P, D = len(dates), len(products), len(gw.DCS)
    dc_share = np.array([d[5] for d in gw.DCS])
    season = seasonal_index(dates)
    day = np.arange(T)
    start = dates[0]

    sku_rate = np.zeros((P, T))
    preorder_lines = np.zeros(P)  # extra lines on launch day, ordered on pre-order day
    edition_day = (pd.Timestamp(gw.EDITION_LAUNCH["launch_date"]) - start).days
    halo = np.where(day >= edition_day, 1 + 0.45 * np.exp(-(day - edition_day) / 28.0), 1.0)

    for i, p in products.iterrows():
        r = np.full(T, p.base_lines * 4.0) * season
        if p.category in ("Warhammer 40,000", "Kill Team"):
            r = r * halo
        if p.in_window_launch:
            L = (p.launch_date - start).days
            spike, tau = rng.uniform(3, 7), rng.uniform(10, 20)
            if p.family == "edition_box":
                spike, tau = 6.0, 10.0
            r = np.where(day < L, 0.0, r * (1 + spike * np.exp(-(day - L) / tau)))
            preorder_lines[i] = p.base_lines * 4.0 * rng.uniform(6, 12) * (3 if p.family == "edition_box" else 1)
        if pd.notna(p.lctb_date):
            C = (p.lctb_date - start).days
            r = np.where((day >= C) & (day < C + 21), r * 1.5, r)
            r = np.where(day >= C + 21, 0.0, r)
        sku_rate[i] = r

    # Split to DCs, add SKU x DC affinity (e.g. some ranges sell better in some regions)
    affinity = rng.lognormal(0, 0.2, size=(P, D))
    lam = (sku_rate[:, None, :] * (dc_share * affinity)[:, :, None]).reshape(P * D, T)
    pre = (preorder_lines[:, None] * dc_share * affinity).reshape(P * D)
    return lam, pre


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------
def simulate(rng, products, customers, dates):
    T, P, D = len(dates), len(products), len(gw.DCS)
    N = P * D
    start = dates[0]
    sku_idx = np.repeat(np.arange(P), D)
    dc_idx = np.tile(np.arange(D), P)
    dc_ids = np.array([d[0] for d in gw.DCS])

    lam, pre = build_demand_rates(rng, products, dates)
    mean_qty = products.mean_qty.values[sku_idx]

    # Order lines -------------------------------------------------------
    noise = rng.gamma(8.0, 1 / 8.0, size=lam.shape)
    counts = rng.poisson(lam * noise)
    flat = np.repeat(np.arange(N * T), counts.ravel())
    line_series, line_day = flat // T, flat % T
    line_order_day = line_day.copy()
    line_pre = np.zeros(len(flat), dtype=bool)

    launch_day = (products.launch_date - start).dt.days.values
    in_window = products.in_window_launch.values
    pre_counts = rng.poisson(pre * in_window[sku_idx])
    pre_series = np.repeat(np.arange(N), pre_counts)
    pre_day = launch_day[sku_idx[pre_series]]
    line_series = np.concatenate([line_series, pre_series])
    line_day = np.concatenate([line_day, pre_day])
    line_order_day = np.concatenate([line_order_day, pre_day - 7])
    line_pre = np.concatenate([line_pre, np.ones(len(pre_series), dtype=bool)])

    # Customers: choose type by share, then a customer of that type served by the DC
    n_lines = len(line_series)
    ctypes = [c[0] for c in gw.CUSTOMER_TYPES]
    cshare = np.array([c[2] for c in gw.CUSTOMER_TYPES])
    cqty = {c[0]: c[3] for c in gw.CUSTOMER_TYPES}
    line_ctype = rng.choice(len(ctypes), size=n_lines, p=cshare / cshare.sum())
    line_customer = np.empty(n_lines, dtype=object)
    line_dc = dc_idx[line_series]
    for d, dc in enumerate(dc_ids):
        for t, ct in enumerate(ctypes):
            m = (line_dc == d) & (line_ctype == t)
            pool = customers.customer_id[(customers.home_dc_id == dc) & (customers.customer_type == ct)].values
            line_customer[m] = rng.choice(pool, size=m.sum())
    qty_mult = np.array([cqty[ctypes[t]] for t in range(len(ctypes))])[line_ctype]
    line_qty = 1 + rng.poisson(np.maximum(mean_qty[line_series] - 1, 0) * qty_mult)

    demand = np.zeros((N, T))
    np.add.at(demand, (line_series, line_day), line_qty)

    # Replenishment policy ---------------------------------------------
    sup = {s[0]: s for s in gw.SUPPLIERS}
    transit = np.array([d[6] for d in gw.DCS])
    sup_ids = products.supplier_id.values[sku_idx]
    lt_mean = np.array([sup[s][3] for s in sup_ids]) + transit[dc_idx] * np.where(sup_ids == "SUP-TLS", 0.5, 1.0)
    lt_sd = np.sqrt(np.array([sup[s][4] for s in sup_ids]) ** 2 + (0.25 * transit[dc_idx]) ** 2)
    case_pack = products.case_pack.values[sku_idx]
    moq = case_pack * np.where(sup_ids == "SUP-GWF", 6, 3)

    exp_units = lam * mean_qty[:, None]
    exp_units[np.arange(N), np.clip(launch_day[sku_idx], 0, T - 1)] += pre * in_window[sku_idx] * mean_qty
    csum = np.concatenate([np.zeros((N, 1)), np.cumsum(exp_units, axis=1), np.repeat(np.cumsum(exp_units, axis=1)[:, -1:], 28, axis=1)], axis=1)
    fwd = (csum[:, 28:28 + T] - csum[:, :T]) / 28.0  # planners' forward-looking daily demand
    policy_factor = rng.uniform(0.75, 1.30, N)  # imperfect planning -> some stockouts, some overstock
    s_level = fwd * (lt_mean + 7)[:, None] * policy_factor[:, None]
    S_level = s_level + fwd * 35

    limited = products.is_limited_edition.values[sku_idx]
    lctb_day = np.where(products.lctb_date.notna(), (products.lctb_date - start).dt.days, 10 ** 6)[sku_idx]
    replenishable = ~limited

    H = 260
    arrivals = np.zeros((N, T + H))
    on_hand = np.where(in_window[sku_idx], 0, np.round(s_level[:, 0] + (S_level[:, 0] - s_level[:, 0]) * rng.uniform(0.3, 1.0, N)))
    on_order = np.zeros(N)
    pos, receipts = [], []
    po_seq = [0]
    disruption = (pd.Timestamp("2025-04-15") - start).days, (pd.Timestamp("2025-06-15") - start).days

    def place_po(s, t_order, qty, lt, po_type):
        po_seq[0] += 1
        po_id = f"PO-{po_seq[0]:07d}"
        t_arr = t_order + lt
        quoted = int(round(lt_mean[s]))
        pos.append((po_id, sup_ids[s], dc_ids[dc_idx[s]], products.sku.values[sku_idx[s]], t_order, t_order + quoted,
                    int(qty), po_type))
        splits = [(t_arr, qty)]
        if rng.random() < 0.12:  # partial delivery
            first = int(np.ceil(qty * 0.6 / case_pack[s]) * case_pack[s])
            splits = [(t_arr, first), (t_arr + int(rng.integers(7, 15)), qty - first)]
        for k, (ta, q) in enumerate(splits):
            if q <= 0:
                continue
            receipts.append((f"{po_id}-R{k + 1}", po_id, ta, int(q)))
            if 0 <= ta < T + H:
                arrivals[s, max(ta, 0)] += q
        return qty

    # Launch allocations land a few days before release
    for s in np.where(in_window[sku_idx])[0]:
        L = launch_day[sku_idx[s]]
        alloc = exp_units[s, L:L + 42].sum() * (rng.uniform(0.5, 0.9) if limited[s] else rng.uniform(0.6, 1.4))
        qty = max(case_pack[s], int(np.ceil(alloc / case_pack[s]) * case_pack[s]))
        lt = int(round(lt_mean[s]))
        place_po(s, L - 5 - lt, qty, lt, "Launch Allocation")
        on_order[s] += qty

    shipped = np.zeros((N, T))
    snap_hand = np.zeros((N, T))
    snap_order = np.zeros((N, T))
    for t in range(T):
        arr = arrivals[:, t]
        on_hand += arr
        on_order -= arr
        ship = np.minimum(on_hand, demand[:, t])
        shipped[:, t] = ship
        on_hand -= ship
        if dates[t].dayofweek == 0:  # weekly Monday replenishment run
            ip = on_hand + on_order
            launched_ok = (~in_window[sku_idx]) | (t >= launch_day[sku_idx] + 7)
            need = replenishable & launched_ok & (t < lctb_day) & (ip <= s_level[:, t]) & (fwd[:, t] > 0)
            for s in np.where(need)[0]:
                qty = int(np.ceil(max(S_level[s, t] - ip[s], moq[s]) / moq[s]) * moq[s])
                lt = max(3, int(round(rng.normal(lt_mean[s], lt_sd[s]))))
                if dc_ids[dc_idx[s]] == "DC-MEM" and disruption[0] <= t + lt <= disruption[1]:
                    lt += int(rng.integers(7, 22))  # port congestion on US inbound
                on_order[s] += place_po(s, t, qty, lt, "Replenishment")
        snap_hand[:, t] = on_hand
        snap_order[:, t] = on_order

    lines = pd.DataFrame(dict(series=line_series, fulfil_day=line_day, order_day=line_order_day,
                              is_preorder=line_pre, customer_id=line_customer, qty=line_qty,
                              ctype=np.array(ctypes)[line_ctype]))
    return dict(lines=lines, shipped=shipped, snap_hand=snap_hand, snap_order=snap_order, pos=pos,
                receipts=receipts, sku_idx=sku_idx, dc_idx=dc_idx, dc_ids=dc_ids, launch_day=launch_day,
                lctb_day=lctb_day)


def allocate_shipments(rng, lines, shipped):
    """Allocate each series-day's shipped units across its order lines (pre-orders first)."""
    T = shipped.shape[1]
    lines = lines.assign(_r=rng.random(len(lines)))
    lines = lines.sort_values(["series", "fulfil_day", "is_preorder", "_r"], ascending=[True, True, False, True])
    cum = lines.groupby(["series", "fulfil_day"]).qty.cumsum().values
    avail = shipped.ravel()[lines.series.values * T + lines.fulfil_day.values]
    lines["qty_shipped"] = np.clip(avail - (cum - lines.qty.values), 0, lines.qty.values).astype(int)
    return lines.drop(columns="_r").sort_index()


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
def write_monthly(df, out_dir, entity, month_col, fmt):
    path = os.path.join(out_dir, entity)
    os.makedirs(path, exist_ok=True)
    for month, part in df.groupby(month_col):
        part = part.drop(columns=[month_col])
        f = os.path.join(path, f"{entity}_{month}.{'csv' if fmt == 'csv' else 'json'}")
        if fmt == "csv":
            part.to_csv(f, index=False)
        else:
            part.to_json(f, orient="records", lines=True)
    return len(df)


def write_single(df, out_dir, entity):
    path = os.path.join(out_dir, entity)
    os.makedirs(path, exist_ok=True)
    df.to_json(os.path.join(path, f"{entity}.json"), orient="records", lines=True)
    return len(df)


def product_cdc_feed(products, dates, sold_out_day):
    start, end = dates[0], dates[-1]
    recs = []
    base_cols = ["sku", "product_name", "category", "subcategory", "faction", "supplier_id", "case_pack",
                 "weight_kg", "is_limited_edition"]
    for i, p in products.iterrows():
        def rec(ts, status, version):
            price = p.gbp_price if version == 0 else p[f"gbp_price_v{version}"]
            r = {c: p[c] for c in base_cols}
            r.update(gbp_list_price=float(price), unit_cost_gbp=round(float(price) * p.cost_ratio, 2),
                     launch_date=str(p.launch_date.date()), lifecycle_status=status,
                     updated_at=str(ts) + "T06:00:00Z")
            return r

        first_seen = max(start, p.preorder_date - pd.Timedelta(days=14))
        if first_seen > end:
            continue
        version = sum(first_seen >= pd.Timestamp(d) for d in PRICE_CHANGE_DATES)
        status = "Active" if p.launch_date <= first_seen else "Coming Soon"
        recs.append(rec(first_seen.date(), status, version))
        events = []
        if p.in_window_launch and p.launch_date > first_seen:
            events.append((p.launch_date, "status", "Active"))
        for k, d in enumerate(PRICE_CHANGE_DATES):
            if first_seen < pd.Timestamp(d) <= end:
                events.append((pd.Timestamp(d), "price", k + 1))
        if pd.notna(p.lctb_date):
            events.append((p.lctb_date, "status", "Last Chance to Buy"))
            if p.lctb_date + pd.Timedelta(days=21) <= end:
                events.append((p.lctb_date + pd.Timedelta(days=21), "status", "Discontinued"))
        if sold_out_day.get(i) is not None:
            events.append((start + pd.Timedelta(days=int(sold_out_day[i])), "status", "Sold Out"))
        for ts, kind, val in sorted(events, key=lambda e: e[0]):
            if kind == "price":
                version = val
            else:
                status = val
            recs.append(rec(ts.date(), status, version))
    feed = pd.DataFrame(recs)
    feed["_month"] = feed.updated_at.str[:7]
    return feed


def inject_order_dq(rng, orders):
    n = len(orders)
    dup = orders.sample(frac=0.01, random_state=int(rng.integers(1e9)))
    orders = pd.concat([orders, dup], ignore_index=True)
    m = rng.random(len(orders))
    orders.loc[m < 0.002, "sku"] = None
    orders.loc[(m >= 0.002) & (m < 0.003), "qty_ordered"] *= -1
    fmt = rng.random(len(orders)) < 0.03
    orders.loc[fmt, "order_date"] = pd.to_datetime(orders.loc[fmt, "order_date"]).dt.strftime("%d/%m/%Y")
    # Late-arriving records land in the following month's file
    late = rng.random(len(orders)) < 0.005
    nxt = (pd.PeriodIndex(orders.loc[late, "_month"], freq="M") + 1).astype(str)
    orders.loc[late, "_month"] = nxt
    print(f"  sales_orders DQ: +{len(dup)} duplicates, {int((m < 0.002).sum())} null SKUs, "
          f"{int(((m >= 0.002) & (m < 0.003)).sum())} negative qty, {int(fmt.sum())} dd/MM/yyyy dates, "
          f"{int(late.sum())} late arrivals (base {n})")
    return orders.sample(frac=1.0, random_state=int(rng.integers(1e9)))


def main():
    args = parse_args()
    rng = np.random.default_rng(args.seed)
    dq_rng = np.random.default_rng(args.seed + 1000)  # separate stream: bad rows never change the real data
    dates = pd.date_range(args.start_date, args.end_date, freq="D")
    T = len(dates)
    out = args.output
    if args.clean and os.path.exists(out):
        for entry in os.listdir(out):
            shutil.rmtree(os.path.join(out, entry), ignore_errors=True)
    os.makedirs(out, exist_ok=True)

    print(f"Generating {T} days: {dates[0].date()} -> {dates[-1].date()}")
    products = build_products(rng, args.start_date, args.end_date)
    customers = build_customers(rng)
    print(f"  {len(products)} SKUs, {len(customers)} customers, {len(gw.DCS)} DCs")

    sim = simulate(rng, products, customers, dates)
    lines = allocate_shipments(rng, sim["lines"], sim["shipped"])
    sku_idx, dc_idx, dc_ids = sim["sku_idx"], sim["dc_idx"], sim["dc_ids"]
    D = len(gw.DCS)

    # Sold-out limited editions: network stock hits zero after launch with no replenishment
    sold_out_day = {}
    net_hand = sim["snap_hand"].reshape(len(products), D, T).sum(axis=1)
    for i in np.where(products.is_limited_edition.values)[0]:
        L = max(sim["launch_day"][i], 0)
        z = np.where(net_hand[i, L:] <= 0)[0]
        if len(z):
            sold_out_day[i] = L + z[0]

    counts = {}
    # --- Master data ---
    dcs = pd.DataFrame(gw.DCS, columns=["dc_id", "dc_name", "country", "region", "currency", "demand_share",
                                        "transit_days_from_nottingham"])
    counts["distribution_centers"] = write_single(dcs, out, "distribution_centers")
    sups = pd.DataFrame(gw.SUPPLIERS, columns=["supplier_id", "supplier_name", "country", "quoted_lead_time_days",
                                               "lead_time_sd_days", "order_cost_gbp"])
    counts["suppliers"] = write_single(sups, out, "suppliers")
    counts["customers"] = write_single(dq.inject(dq_rng, customers, "customers", [
        ("null_customer_id", 0.002, dq.set_value("customer_id", None)),
        ("unknown_home_dc", 0.002, dq.set_value("home_dc_id", "DC-XXX")),
    ]), out, "customers")
    rel = products[products.in_window_launch].assign(
        release_type=lambda d: np.where(d.family == "edition_box", "Edition Launch",
                                        np.where(d.is_limited_edition, "Limited Edition", "New Release")),
        preorder_date=lambda d: d.preorder_date.dt.date.astype(str),
        launch_date=lambda d: d.launch_date.dt.date.astype(str),
    )[["sku", "product_name", "preorder_date", "launch_date", "release_type"]]
    counts["release_calendar"] = write_single(rel, out, "release_calendar")
    feed = dq.inject(dq_rng, product_cdc_feed(products, dates, sold_out_day), "products", [
        ("zero_list_price", 0.005, dq.set_value("gbp_list_price", 0.0)),
        ("cost_above_price", 0.003, lambda d: d.assign(unit_cost_gbp=d.gbp_list_price * 3)),
        ("null_sku", 0.002, dq.set_value("sku", None)),
    ])
    counts["products"] = write_monthly(feed, out, "products", "_month", "json")

    # --- Sales orders ---
    cur = np.array([d[4] for d in gw.DCS])
    l_sku = sku_idx[lines.series.values]
    l_dc = dc_idx[lines.series.values]
    order_dates = dates[0] + pd.to_timedelta(lines.order_day.values, unit="D")
    price_v = np.select(
        [order_dates >= pd.Timestamp(PRICE_CHANGE_DATES[1]), order_dates >= pd.Timestamp(PRICE_CHANGE_DATES[0])],
        [products.gbp_price_v2.values[l_sku], products.gbp_price_v1.values[l_sku]],
        products.gbp_price.values[l_sku])
    trade_discount = np.where(lines.ctype.values == "Webstore", 1.0, 0.60)  # trade buys at ~40% off RRP
    lines = lines.assign(
        order_date=order_dates, dc_id=dc_ids[l_dc], sku=products.sku.values[l_sku],
        currency=cur[l_dc],
        unit_price=np.round(price_v * np.vectorize(gw.PRICE_MULT.get)(cur[l_dc]) * trade_discount, 2),
        channel=np.where(lines.ctype.values == "Webstore", "Direct", "Trade"),
    )
    lines["order_id"] = "SO-" + (lines.groupby(["customer_id", "dc_id", "order_day"]).ngroup() + 1).astype(str).str.zfill(8)
    lines = lines.sort_values(["order_day", "order_id"]).reset_index(drop=True)
    lines["order_line_id"] = "SOL-" + (lines.index + 1).astype(str).str.zfill(9)

    orders = lines[lines.order_day >= 0][["order_id", "order_line_id", "order_date", "customer_id", "dc_id", "sku",
                                          "qty", "unit_price", "currency", "channel", "is_preorder"]].rename(columns={"qty": "qty_ordered"})
    orders["_month"] = orders.order_date.dt.strftime("%Y-%m")
    orders["order_date"] = orders.order_date.dt.strftime("%Y-%m-%d")
    orders = inject_order_dq(rng, orders)
    orders = dq.inject(dq_rng, orders, "sales_orders (extra)", [
        ("unknown_sku", 0.003, dq.set_value("sku", dq.UNKNOWN_SKU)),
        ("unknown_customer", 0.002, dq.set_value("customer_id", "CUST-UNKNOWN")),
        ("zero_price", 0.003, dq.set_value("unit_price", 0.0)),
        ("invalid_currency", 0.001, dq.set_value("currency", "XXX")),
    ], id_col="order_line_id")
    counts["sales_orders"] = write_monthly(orders, out, "sales_orders", "_month", "csv")

    # --- Shipments (one shipment per order per ship date) ---
    shp = lines[(lines.qty_shipped > 0) & (lines.order_day >= 0)].copy()
    fulfil_dates = dates[0] + pd.to_timedelta(shp.fulfil_day.values, unit="D")
    shp["ship_date"] = fulfil_dates + pd.to_timedelta(rng.choice([0, 1, 2], size=len(shp), p=[0.5, 0.4, 0.1]), unit="D")
    promised_transit = np.where(shp.channel.values == "Direct", 4, 3)
    shp["promised_delivery_date"] = fulfil_dates + pd.to_timedelta(promised_transit + 1, unit="D")
    peak = (shp.ship_date.dt.month == 12) & (rng.random(len(shp)) < 0.3)
    transit = np.maximum(1, promised_transit - 1 + rng.poisson(0.6, len(shp)) + peak.values.astype(int) * 2)
    shp["actual_delivery_date"] = shp.ship_date + pd.to_timedelta(transit, unit="D")
    shp["carrier"] = [CARRIERS[d][k] for d, k in zip(shp.dc_id, rng.integers(0, 2, len(shp)))]
    shp["shipment_id"] = "SH-" + (shp.groupby(["order_id", "ship_date"]).ngroup() + 1).astype(str).str.zfill(8)
    shp = shp[shp.ship_date <= dates[-1]]
    shp = shp.reset_index(drop=True)
    shp["shipment_line_id"] = "SHL-" + (shp.index + 1).astype(str).str.zfill(9)
    shp["_month"] = shp.ship_date.dt.strftime("%Y-%m")
    for c in ["ship_date", "promised_delivery_date", "actual_delivery_date"]:
        shp[c] = shp[c].dt.strftime("%Y-%m-%d")
    shp = shp[["shipment_id", "shipment_line_id", "order_id", "order_line_id", "dc_id", "sku", "qty_shipped",
               "ship_date", "promised_delivery_date", "actual_delivery_date", "carrier", "_month"]]
    shp = dq.inject(dq_rng, shp, "shipments", [
        ("delivered_before_ship", 0.005, dq.shift_days("actual_delivery_date", -10)),
        ("zero_qty", 0.003, dq.set_value("qty_shipped", 0)),
        ("orphan_order_line", 0.002, dq.set_value("order_line_id", "SOL-MISSING")),
    ], id_col="shipment_line_id")
    counts["shipments"] = write_monthly(shp, out, "shipments", "_month", "csv")

    # --- Inventory snapshots (only when the SKU is stocked/active at that DC) ---
    hand, onord = sim["snap_hand"], sim["snap_order"]
    day = np.arange(T)
    launch_s = sim["launch_day"][sku_idx]
    active = (day[None, :] >= (launch_s - 7)[:, None]) & ~((day[None, :] > sim["lctb_day"][:, None] + 21) & (hand <= 0))
    s_i, t_i = np.where(active)
    inv = pd.DataFrame(dict(snapshot_date=dates[t_i].strftime("%Y-%m-%d"), dc_id=dc_ids[dc_idx[s_i]],
                            sku=products.sku.values[sku_idx[s_i]], qty_on_hand=hand[s_i, t_i].astype(int),
                            qty_on_order=onord[s_i, t_i].astype(int)))
    inv = pd.concat([inv, inv.sample(frac=0.002, random_state=int(rng.integers(1e9)))], ignore_index=True)
    inv = dq.inject(dq_rng, inv, "inventory_snapshots", [
        ("negative_on_hand", 0.002, dq.negate("qty_on_hand")),
        ("null_dc", 0.001, dq.set_value("dc_id", None)),
        ("unknown_sku", 0.001, dq.set_value("sku", dq.UNKNOWN_SKU)),
    ])
    inv["_month"] = inv.snapshot_date.str[:7]
    counts["inventory_snapshots"] = write_monthly(inv, out, "inventory_snapshots", "_month", "csv")

    # --- Purchase orders & receipts ---
    po = pd.DataFrame(sim["pos"], columns=["po_id", "supplier_id", "dc_id", "sku", "t_order", "t_promised",
                                           "qty_ordered", "po_type"])
    po = po[po.t_order <= T - 1]
    cost = products.set_index("sku").unit_cost_gbp
    po["unit_cost_gbp"] = po.sku.map(cost).values
    po["order_date"] = (dates[0] + pd.to_timedelta(po.t_order, unit="D")).dt.strftime("%Y-%m-%d")
    po["promised_date"] = (dates[0] + pd.to_timedelta(po.t_promised, unit="D")).dt.strftime("%Y-%m-%d")
    po["_month"] = po.order_date.str[:7]
    po = po.drop(columns=["t_order", "t_promised"])
    po = dq.inject(dq_rng, po, "purchase_orders", [
        ("non_positive_qty", 0.003, dq.set_value("qty_ordered", 0)),
        ("unknown_supplier", 0.002, dq.set_value("supplier_id", "SUP-UNKNOWN")),
        ("promised_before_order", 0.003, dq.shift_days("promised_date", -120)),
    ], id_col="po_id")
    counts["purchase_orders"] = write_monthly(po, out, "purchase_orders", "_month", "json")

    rc = pd.DataFrame(sim["receipts"], columns=["receipt_id", "po_id", "t_receipt", "qty_received"])
    rc = rc[(rc.t_receipt <= T - 1) & rc.po_id.isin(po.po_id)]
    rc["receipt_date"] = (dates[0] + pd.to_timedelta(rc.t_receipt, unit="D")).dt.strftime("%Y-%m-%d")
    rc["_month"] = rc.receipt_date.str[:7]
    rc = dq.inject(dq_rng, rc, "po_receipts", [
        ("non_positive_qty", 0.003, dq.negate("qty_received")),
        ("orphan_po", 0.002, dq.set_value("po_id", "PO-MISSING")),
    ], id_col="receipt_id")
    counts["po_receipts"] = write_monthly(rc.drop(columns="t_receipt"), out, "po_receipts", "_month", "json")

    total_ordered = lines.qty[lines.order_day >= 0].sum()
    total_shipped = lines.qty_shipped[lines.order_day >= 0].sum()
    print("Row counts:", counts)
    print(f"Unit fill rate: {total_shipped / total_ordered:.3f}; limited editions sold out: {len(sold_out_day)}")


if __name__ == "__main__":
    main()
