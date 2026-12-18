"""Simulated logistics and tariff reference data for inter-DC stock moves, written to the landing volume.

  transfer_lanes      quarterly rate cards per origin DC -> destination DC -> mode (road, sea, air, courier):
                      freight per kg, fixed cost per move, handling per unit, customs fee, insurance, transit time
  tariff_schedule     import duty by destination country x HS heading x shipped-from country, with effective
                      dates (e.g. the US additional tariff on UK-origin goods from 2025-04-05) and what-if
                      scenarios; duty drawback available when re-exporting
  hs_classification   product category -> HS tariff heading
  stock_transfers     2 years of historical inter-DC transfers with actual freight, handling and duty paid
                      (injected DQ issues: duplicates, non-positive units)

All goods are UK-manufactured (country of origin GB). Rates are ILLUSTRATIVE SIMULATED values for a prototype,
not trade or customs advice. Reads the product feed already in the landing volume for SKU weights and costs.

  python src/data_gen/generate_logistics_data.py --output /Volumes/<catalog>/bronze/raw_landing
"""

import argparse
import glob
import os
import shutil
import sys

import numpy as np
import pandas as pd

try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
except NameError:
    pass
import dq_injection as dq  # noqa: E402

DC_COUNTRY = {"DC-NOT": "GB", "DC-EUR": "NL", "DC-MEM": "US", "DC-SYD": "AU"}
CUSTOMS_UNION = {"GB": "GB", "NL": "EU", "US": "US", "AU": "AU"}

# (origin, dest) -> {mode: (transit_mean_days, transit_sd_days, gbp_per_kg, fixed_gbp_per_move)}
LANES = {
    ("DC-NOT", "DC-EUR"): {"Road": (3, 1.0, 0.38, 180), "Courier": (2, 0.5, 4.20, 25)},
    ("DC-NOT", "DC-MEM"): {"Sea": (21, 4.0, 0.32, 650), "Air": (5, 1.2, 3.90, 140), "Courier": (3, 0.8, 8.50, 30)},
    ("DC-NOT", "DC-SYD"): {"Sea": (38, 6.0, 0.41, 720), "Air": (7, 1.5, 5.80, 160), "Courier": (4, 1.0, 11.0, 35)},
    ("DC-EUR", "DC-MEM"): {"Sea": (22, 4.0, 0.33, 650), "Air": (5, 1.2, 4.00, 140), "Courier": (3, 0.8, 8.80, 30)},
    ("DC-EUR", "DC-SYD"): {"Sea": (39, 6.0, 0.42, 720), "Air": (7, 1.5, 5.90, 160), "Courier": (4, 1.0, 11.2, 35)},
    ("DC-MEM", "DC-SYD"): {"Sea": (30, 5.0, 0.37, 690), "Air": (6, 1.3, 5.20, 150), "Courier": (4, 1.0, 10.5, 35)},
}
# per-unit pick/pack at origin and receive/put-away at destination, GBP
HANDLING_OUT = {"DC-NOT": 0.16, "DC-EUR": 0.19, "DC-MEM": 0.21, "DC-SYD": 0.24}
HANDLING_IN = {"DC-NOT": 0.11, "DC-EUR": 0.13, "DC-MEM": 0.14, "DC-SYD": 0.17}
CUSTOMS_FEE = {"GB": 45.0, "EU": 55.0, "US": 85.0, "AU": 70.0}  # broker fee per cross-border move, GBP
INSURANCE_PCT = {"Road": 0.002, "Sea": 0.003, "Air": 0.0025, "Courier": 0.0015}

CATEGORY_HS = {
    "Warhammer 40,000": "9503.00", "Age of Sigmar": "9503.00", "Kill Team": "9503.00", "Horus Heresy": "9503.00",
    "Warhammer Underworlds": "9503.00", "Citadel Colour": "3213.10", "Hobby Tools": "8203.20",
    "Black Library": "4901.99",
}
HS_DESC = {"9503.00": "Scale models and construction kits", "3213.10": "Artists' colours in sets",
           "8203.20": "Pliers, cutters and similar hand tools", "4901.99": "Printed books"}
# Most-favoured-nation duty when no preference applies (illustrative)
MFN = {
    "US": {"9503.00": 0.0, "3213.10": 0.036, "8203.20": 0.033, "4901.99": 0.0},
    "EU": {"9503.00": 0.047, "3213.10": 0.065, "8203.20": 0.037, "4901.99": 0.0},
    "AU": {"9503.00": 0.05, "3213.10": 0.05, "8203.20": 0.05, "4901.99": 0.0},
    "GB": {"9503.00": 0.0, "3213.10": 0.06, "8203.20": 0.02, "4901.99": 0.0},
}
US_ADDITIONAL_FROM = "2025-04-05"
DRAWBACK = {"US": 0.99, "EU": 0.0, "AU": 0.0, "GB": 1.0}  # share of import duty recoverable on re-export
IMPORT_VAT = {"GB": 0.20, "EU": 0.21, "US": 0.0, "AU": 0.10}  # recoverable; cash-flow only


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True)
    p.add_argument("--start-date", default="2024-11-01")
    p.add_argument("--end-date", default="2026-10-31")
    p.add_argument("--transfers-per-week", type=float, default=11.0)
    p.add_argument("--seed", type=int, default=11)
    return p.parse_args()


def load_products(landing):
    files = glob.glob(os.path.join(landing, "products", "**", "*.json"), recursive=True)
    feed = pd.concat(pd.read_json(f, lines=True) for f in files)
    # the feed carries injected bad versions; use only records that would pass the silver product rules
    feed = feed[feed.sku.notna() & (feed.gbp_list_price > 0) & (feed.unit_cost_gbp > 0)
                & (feed.unit_cost_gbp < feed.gbp_list_price)]
    return feed.sort_values("updated_at").groupby("sku").tail(1).reset_index(drop=True)


def rate_cards(rng, start, end):
    """Quarterly rate-card versions; sea and air carry a fuel / congestion index with a mid-2025 sea spike."""
    quarters = pd.date_range(pd.Timestamp(start).to_period("Q").start_time, end, freq="QS")
    rows = []
    for q_i, q in enumerate(quarters):
        valid_to = (quarters[q_i + 1] - pd.Timedelta(days=1)) if q_i + 1 < len(quarters) else pd.Timestamp("2099-12-31")
        sea_idx = 1.0 + 0.04 * q_i / 4 + (0.35 if pd.Timestamp("2025-04-01") <= q < pd.Timestamp("2025-10-01") else 0)
        air_idx = 1.0 + 0.03 * q_i / 4 + rng.normal(0, 0.03)
        road_idx = 1.0 + 0.025 * q_i / 4
        for (o, d), modes in LANES.items():
            for a, b in ((o, d), (d, o)):
                for mode, (t_mean, t_sd, per_kg, fixed) in modes.items():
                    idx = {"Sea": sea_idx, "Air": air_idx, "Road": road_idx, "Courier": air_idx}[mode]
                    cross = CUSTOMS_UNION[DC_COUNTRY[a]] != CUSTOMS_UNION[DC_COUNTRY[b]]
                    rows.append(dict(
                        lane_id=f"{a}>{b}|{mode}", rate_card_version=f"{q.year}Q{q.quarter}",
                        origin_dc_id=a, dest_dc_id=b, mode=mode,
                        transit_days_mean=t_mean, transit_days_sd=t_sd,
                        cost_per_kg_gbp=round(per_kg * idx * rng.uniform(0.97, 1.03), 3),
                        fixed_cost_per_move_gbp=round(fixed * idx, 2),
                        min_charge_gbp=round(max(fixed, 60) * 1.1, 2),
                        handling_out_per_unit_gbp=HANDLING_OUT[a], handling_in_per_unit_gbp=HANDLING_IN[b],
                        customs_fee_per_move_gbp=CUSTOMS_FEE[CUSTOMS_UNION[DC_COUNTRY[b]]] if cross else 0.0,
                        insurance_pct_of_value=INSURANCE_PCT[mode],
                        co2_kg_per_kg=round({"Road": 0.06, "Sea": 0.03, "Air": 2.1, "Courier": 2.4}[mode]
                                            * (1 + t_mean / 60), 3),
                        valid_from=str(q.date()), valid_to=str(valid_to.date())))
    return pd.DataFrame(rows)


def tariff_schedule():
    """Duty on entry to the destination customs territory for UK-origin goods, by where they ship from.

    Preference (UK-EU TCA, UK-AU FTA) needs direct consignment from the UK; goods re-shipped from a third
    country lose proof of origin and pay MFN. The US charges MFN + an additional tariff on UK-origin goods.
    """
    rows = []
    union_country = {"GB": "GB", "EU": "NL", "US": "US", "AU": "AU"}
    scenarios = {
        "Baseline": {"us_add": 0.10, "eu_origin_ok_from_gb": True},
        "US additional 25%": {"us_add": 0.25, "eu_origin_ok_from_gb": True},
        "US tariff removed": {"us_add": 0.0, "eu_origin_ok_from_gb": True},
        "UK-EU preference lapses": {"us_add": 0.10, "eu_origin_ok_from_gb": False},
    }
    for scen, cfg in scenarios.items():
        for dest_union, dest_country in union_country.items():
            for from_union in union_country:
                if from_union == dest_union:
                    continue
                for hs, desc in HS_DESC.items():
                    mfn = MFN[dest_union][hs]
                    periods = [("2024-01-01", "2099-12-31", None)]
                    if dest_union == "US":
                        periods = [("2024-01-01", "2025-04-04", 0.0), (US_ADDITIONAL_FROM, "2099-12-31", None)]
                    for eff_from, eff_to, add_override in periods:
                        if dest_union == "US":
                            add = cfg["us_add"] if add_override is None else add_override
                            add = 0.0 if hs == "4901.99" else add  # informational materials exempt
                            duty, basis = mfn, "MFN + additional tariff on UK origin"
                        elif dest_union == "GB":
                            add, duty, basis = 0.0, 0.0, "Returned goods relief (UK origin)"
                        elif from_union == "GB" and (dest_union == "AU" or cfg["eu_origin_ok_from_gb"]):
                            add, duty, basis = 0.0, 0.0, "Preferential (FTA, direct consignment)"
                        else:
                            add, duty, basis = 0.0, mfn, "MFN (no proof of preferential origin)"
                        rows.append(dict(
                            tariff_id=f"{scen}|{dest_union}|{from_union}|{hs}|{eff_from}", scenario=scen,
                            dest_customs_territory=dest_union, dest_country=dest_country,
                            shipped_from_territory=from_union, origin_country="GB", hs_code=hs, hs_description=desc,
                            duty_rate=round(duty, 4), additional_tariff_rate=round(add, 4),
                            total_duty_rate=round(duty + add, 4), duty_basis=basis,
                            drawback_rate_on_reexport=DRAWBACK[dest_union], import_vat_rate=IMPORT_VAT[dest_union],
                            effective_from=eff_from, effective_to=eff_to))
    return pd.DataFrame(rows)


def stock_transfers(rng, products, cards, tariffs, start, end, per_week):
    dates = pd.date_range(start, end, freq="D")
    n = rng.poisson(per_week / 7 * len(dates))
    lanes = cards[["origin_dc_id", "dest_dc_id", "mode"]].drop_duplicates().reset_index(drop=True)
    # Favour cheap modes, short lanes and rebalancing towards the big DCs
    w = lanes["mode"].map({"Road": 3.0, "Sea": 2.0, "Air": 0.8, "Courier": 0.4}).values
    w *= lanes.dest_dc_id.map({"DC-MEM": 1.4, "DC-NOT": 1.0, "DC-EUR": 1.1, "DC-SYD": 1.2}).values
    lane_i = rng.choice(len(lanes), n, p=w / w.sum())
    prod = products[~products.is_limited_edition].reset_index(drop=True)
    pw = (1 / prod.unit_cost_gbp.clip(lower=1)).values ** 0.3
    sku_i = rng.choice(len(prod), n, p=pw / pw.sum())
    t = pd.DataFrame({
        "ship_date": dates[rng.integers(0, len(dates), n)],
        "origin_dc_id": lanes.origin_dc_id.values[lane_i], "dest_dc_id": lanes.dest_dc_id.values[lane_i],
        "mode": lanes["mode"].values[lane_i], "sku": prod.sku.values[sku_i],
        "case_pack": prod.case_pack.values[sku_i], "weight_kg_unit": prod.weight_kg.values[sku_i],
        "unit_cost_gbp": prod.unit_cost_gbp.values[sku_i], "category": prod.category.values[sku_i],
    }).sort_values("ship_date").reset_index(drop=True)
    cases = np.where(t["mode"].isin(["Air", "Courier"]), rng.integers(1, 6, n), rng.integers(4, 40, n))
    t["units"] = cases * t.case_pack
    t["weight_kg"] = (t.units * t.weight_kg_unit * 1.08).round(2)  # 8% packaging

    c = cards.assign(valid_from=pd.to_datetime(cards.valid_from), valid_to=pd.to_datetime(cards.valid_to))
    t = t.merge(c, on=["origin_dc_id", "dest_dc_id", "mode"])
    t = t[(t.ship_date >= t.valid_from) & (t.ship_date <= t.valid_to)].reset_index(drop=True)
    t["goods_value_gbp"] = t.units * t.unit_cost_gbp
    quoted_freight = np.maximum(t.fixed_cost_per_move_gbp + t.weight_kg * t.cost_per_kg_gbp, t.min_charge_gbp)
    accessorial = rng.lognormal(0, 0.12, len(t)) * np.where(rng.random(len(t)) < 0.06, 1.35, 1.0)
    t["quoted_freight_gbp"] = quoted_freight.round(2)
    t["actual_freight_gbp"] = (quoted_freight * accessorial).round(2)
    t["handling_gbp"] = (t.units * (t.handling_out_per_unit_gbp + t.handling_in_per_unit_gbp)).round(2)
    t["customs_fee_gbp"] = t.customs_fee_per_move_gbp
    t["insurance_gbp"] = (t.goods_value_gbp * t.insurance_pct_of_value).round(2)

    tf = tariffs[tariffs.scenario == "Baseline"].assign(
        effective_from=pd.to_datetime(tariffs.effective_from), effective_to=pd.to_datetime(tariffs.effective_to))
    t["dest_union"] = t.dest_dc_id.map(DC_COUNTRY).map(CUSTOMS_UNION)
    t["from_union"] = t.origin_dc_id.map(DC_COUNTRY).map(CUSTOMS_UNION)
    t["hs_code"] = t.category.map(CATEGORY_HS)
    t = t.merge(tf[["dest_customs_territory", "shipped_from_territory", "hs_code", "total_duty_rate",
                    "effective_from", "effective_to"]],
                left_on=["dest_union", "from_union", "hs_code"],
                right_on=["dest_customs_territory", "shipped_from_territory", "hs_code"], how="left")
    t = t[t.effective_from.isna() | ((t.ship_date >= t.effective_from) & (t.ship_date <= t.effective_to))]
    t = t.reset_index(drop=True)
    t["duty_paid_gbp"] = (t.goods_value_gbp * t.total_duty_rate.fillna(0)).round(2)
    t["actual_transit_days"] = np.maximum(1, np.round(rng.normal(t.transit_days_mean, t.transit_days_sd))).astype(int)
    t["delivered_date"] = (t.ship_date + pd.to_timedelta(t.actual_transit_days, unit="D")).dt.strftime("%Y-%m-%d")
    t["promised_date"] = (t.ship_date + pd.to_timedelta(t.transit_days_mean, unit="D")).dt.strftime("%Y-%m-%d")
    t["reason"] = rng.choice(["Rebalance excess", "Stockout recovery", "Launch allocation top-up", "Promo support"],
                             len(t), p=[0.45, 0.3, 0.15, 0.1])
    t = t.sort_values("ship_date").reset_index(drop=True)
    t["transfer_id"] = [f"TRF-{i:06d}" for i in range(1, len(t) + 1)]
    t["ship_date"] = t.ship_date.dt.strftime("%Y-%m-%d")
    t["_month"] = t.ship_date.str[:7]
    cols = ["transfer_id", "ship_date", "promised_date", "delivered_date", "origin_dc_id", "dest_dc_id", "mode",
            "rate_card_version", "sku", "units", "weight_kg", "quoted_freight_gbp", "actual_freight_gbp",
            "handling_gbp", "customs_fee_gbp", "insurance_gbp", "duty_paid_gbp", "actual_transit_days", "reason",
            "_month"]
    t = t[cols]
    # DQ: duplicate rows (re-sent EDI messages) plus bad records for the silver quarantine
    dup = t.sample(frac=0.01, random_state=1)
    t = dq.inject(rng, t, "stock_transfers", [
        ("non_positive_units", 0.003, dq.set_value("units", 0)),
        ("unknown_mode", 0.003, dq.set_value("mode", "Teleport")),
        ("delivered_before_ship", 0.002, lambda d: d.assign(delivered_date=(
            pd.to_datetime(d.ship_date) - pd.Timedelta(days=1)).dt.strftime("%Y-%m-%d"))),
        ("negative_freight", 0.002, dq.negate("actual_freight_gbp")),
    ], id_col="transfer_id")
    return pd.concat([t, dup]).reset_index(drop=True), len(dup)


def write(df, out, entity, monthly=False, fmt="json"):
    path = os.path.join(out, entity)
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    parts = df.groupby("_month") if monthly else [("all", df)]
    for key, part in parts:
        part = part.drop(columns="_month", errors="ignore")
        f = os.path.join(path, f"{entity}_{key}.{fmt}")
        part.to_csv(f, index=False) if fmt == "csv" else part.to_json(f, orient="records", lines=True)
    return len(df)


def main():
    a = parse_args()
    rng = np.random.default_rng(a.seed)
    products = load_products(a.output)
    cards = rate_cards(rng, a.start_date, a.end_date)
    tariffs = tariff_schedule()
    dq_rng = np.random.default_rng(a.seed + 1000)
    transfers, n_dup = stock_transfers(rng, products, cards, tariffs, a.start_date, a.end_date,
                                               a.transfers_per_week)
    counts = {
        "transfer_lanes": write(dq.inject(dq_rng, cards, "transfer_lanes", [
            ("negative_rate", 0.01, dq.negate("cost_per_kg_gbp")),
            ("same_origin_dest", 0.005, lambda d: d.assign(dest_dc_id=d.origin_dc_id)),
        ]), a.output, "transfer_lanes"),
        "tariff_schedule": write(dq.inject(dq_rng, tariffs, "tariff_schedule", [
            # keyed as a percentage (e.g. 10 instead of 0.10); +5 so 0% rows are also visibly wrong
            ("rate_entered_as_percent", 0.01, lambda d: d.assign(total_duty_rate=d.total_duty_rate * 100 + 5)),
            ("null_hs_code", 0.005, dq.set_value("hs_code", None)),
        ], id_col="tariff_id"), a.output, "tariff_schedule"),
        "stock_transfers": write(transfers, a.output, "stock_transfers", monthly=True, fmt="csv"),
        "hs_classification": write(pd.DataFrame([dict(category=k, hs_code=v, hs_description=HS_DESC[v])
                                                 for k, v in CATEGORY_HS.items()]), a.output, "hs_classification"),
    }
    print(f"Products read: {len(products)}; lanes: {cards.lane_id.nunique()} x {cards.rate_card_version.nunique()} "
          f"rate-card versions; tariff scenarios: {tariffs.scenario.nunique()}")
    print(f"Stock transfers: +{n_dup} duplicates")
    print(f"Row counts: {counts}")
    clean = transfers.drop_duplicates()
    clean = clean[~clean.transfer_id.str.contains("-BAD")]
    total = clean[["actual_freight_gbp", "handling_gbp", "customs_fee_gbp", "insurance_gbp", "duty_paid_gbp"]].sum()
    print("Simulated 2-year transfer spend (GBP):", {k: round(v) for k, v in total.items()})


if __name__ == "__main__":
    main()
