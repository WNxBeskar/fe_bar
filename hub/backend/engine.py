"""Planning engine: 90-day inventory projection per SKU x DC, stockout risk, E&O, and the stock-move / factory-order
recommender (see API.md, "Planning model").

Base data (lakebase.* synced tables) is cached for 10 minutes. Hub state (hub.inventory_movements / factory_orders)
is read on every call, and projections are cached on (row count, max(updated_at)) of the hub tables, so any write
triggers a recalculation.
"""

import math
import threading
import time
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd

from backend.db import query

H = 90
BASE_TTL_S = 600
Z_SIGMA = 1.2816  # P90 = mean + 1.2816 sigma
EXCESS_WEEKS = 17
OBSOLETE_STATUSES = ("Last Chance to Buy", "Discontinued")
COMMITTED_MOVE = ("Approved", "In Transit", "Received")
COMMITTED_ORDER = ("Approved", "Received")
MAX_QTY_STEPS = 40
_erf = np.vectorize(math.erf)


def frame(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for col in df.columns:
        if df[col].dtype == object and df[col].map(lambda v: isinstance(v, Decimal)).any():
            df[col] = df[col].map(lambda v: float(v) if isinstance(v, Decimal) else v)
    return df


@dataclass
class Base:
    loaded_at: float
    as_of: date
    dates: list
    inv: pd.DataFrame          # one row per SKU x DC series, index 0..N-1
    key: dict                  # (sku, dc_id) -> series index
    demand: np.ndarray         # (N, H) mean daily demand
    var: np.ndarray            # (N, H) daily demand variance
    po_in: np.ndarray          # (N, H) open factory PO arrivals
    open_pos: pd.DataFrame
    products: pd.DataFrame     # indexed by sku
    dcs: pd.DataFrame          # indexed by dc_id
    costs: pd.DataFrame        # indexed by (scenario, sku, origin_dc_id, dest_dc_id, mode)
    params: pd.DataFrame       # indexed by (sku, dc_id)
    suppliers: pd.DataFrame    # indexed by supplier_id
    kpi_weekly: pd.DataFrame

    @property
    def n(self):
        return len(self.inv)

    def day(self, d) -> int:
        """1-based day number of a date relative to the as-of date."""
        return (d - self.as_of).days

    def date_of(self, day: int) -> date:
        return self.as_of + timedelta(days=int(day))


_base: Base | None = None
_base_lock = threading.Lock()


def base(force=False) -> Base:
    global _base
    with _base_lock:
        if force or _base is None or time.time() - _base.loaded_at > BASE_TTL_S:
            _base = _load_base()
        return _base


def _load_base() -> Base:
    inv = frame(query("""SELECT sku, dc_id, snapshot_date, product_name, game_system, lifecycle_status,
                                is_limited_edition, qty_on_hand, qty_open_po, unit_cost_gbp, case_pack, asp_gbp,
                                abc_class, xyz_class
                         FROM lakebase.inventory_position ORDER BY sku, dc_id"""))
    as_of = max(inv.snapshot_date)
    inv = inv.reset_index(drop=True)
    key = {(s, d): i for i, (s, d) in enumerate(zip(inv.sku, inv.dc_id))}
    n = len(inv)

    fc = frame(query("SELECT sku, dc_id, forecast_date, forecast_units, forecast_p90 FROM lakebase.demand_forecast"))
    demand, var = np.zeros((n, H)), np.zeros((n, H))
    i = np.array([key.get(k, -1) for k in zip(fc.sku, fc.dc_id)])
    t = np.array([(d - as_of).days - 1 for d in fc.forecast_date])
    ok = (i >= 0) & (t >= 0) & (t < H)
    demand[i[ok], t[ok]] = fc.forecast_units.values[ok]
    sigma = np.maximum(fc.forecast_p90.values - fc.forecast_units.values, 0) / Z_SIGMA
    var[i[ok], t[ok]] = sigma[ok] ** 2

    open_pos = frame(query("""SELECT po_id, supplier_id, dc_id, sku, po_type, qty_open, unit_cost_gbp, order_date,
                                     promised_date FROM lakebase.open_purchase_orders"""))
    po_in = np.zeros((n, H))
    for r in open_pos.itertuples():
        j = key.get((r.sku, r.dc_id))
        if j is None:
            continue
        d = (r.promised_date - as_of).days
        d = 7 if d < 1 else d  # overdue POs: assume they land within a week
        if d <= H:
            po_in[j, d - 1] += r.qty_open

    products = frame(query("SELECT * FROM lakebase.products")).set_index("sku")
    dcs = frame(query("SELECT * FROM lakebase.dcs")).set_index("dc_id")
    costs = frame(query("""SELECT scenario, sku, origin_dc_id, dest_dc_id, mode, duty_basis, transit_days_mean,
                                  min_charge_gbp, freight_per_unit_gbp, handling_per_unit_gbp, insurance_per_unit_gbp,
                                  dest_duty_per_unit_gbp, drawback_per_unit_gbp, net_duty_per_unit_gbp,
                                  variable_cost_per_unit_gbp, fixed_cost_per_move_total_gbp, co2_kg_per_unit
                           FROM lakebase.stock_move_costs"""))
    costs = costs.set_index(["scenario", "sku", "origin_dc_id", "dest_dc_id", "mode"]).sort_index()
    params = frame(query("""SELECT sku, dc_id, supplier_id, safety_stock, reorder_point, eoq, lead_time_days,
                                   recommended_qty, case_pack, priority FROM lakebase.sku_dc_params"""))
    params = params.set_index(["sku", "dc_id"])
    suppliers = frame(query("SELECT * FROM lakebase.suppliers")).set_index("supplier_id")
    kpi = frame(query("SELECT week, dc_id, units_ordered, units_shipped, fill_rate, otif_rate FROM lakebase.kpi_weekly"))
    return Base(time.time(), as_of, [as_of + timedelta(days=d) for d in range(1, H + 1)], inv, key, demand, var,
                po_in, open_pos, products, dcs, costs, params, suppliers, kpi)


# --- Hub state and projections ----------------------------------------------
def hub_key():
    r = query("""SELECT (SELECT count(*) FROM hub.inventory_movements) AS m,
                        (SELECT max(updated_at) FROM hub.inventory_movements) AS mu,
                        (SELECT count(*) FROM hub.factory_orders) AS o,
                        (SELECT max(updated_at) FROM hub.factory_orders) AS ou""")[0]
    return (r["m"], str(r["mu"]), r["o"], str(r["ou"]))


def hub_rows():
    moves = frame(query("SELECT * FROM hub.inventory_movements ORDER BY proposed_at"))
    orders = frame(query("SELECT * FROM hub.factory_orders ORDER BY proposed_at"))
    return moves, orders


def flows(b: Base, moves: pd.DataFrame, orders: pd.DataFrame, move_statuses, order_statuses, exclude_move=None):
    """Inbound / outbound unit arrays (N, H) from open POs plus the hub rows in the given statuses."""
    inflow, outflow = b.po_in.copy(), np.zeros((b.n, H))
    if len(moves):
        for r in moves[moves.status.isin(move_statuses)].itertuples():
            if r.movement_id == exclude_move:
                continue
            o, d = b.key.get((r.sku, r.origin_dc_id)), b.key.get((r.sku, r.dest_dc_id))
            ts, te = max(1, b.day(r.ship_date)), max(1, b.day(r.eta))
            if o is not None and ts <= H:
                outflow[o, ts - 1] += r.units
            if d is not None and te <= H:
                inflow[d, te - 1] += r.units
    if len(orders):
        for r in orders[orders.status.isin(order_statuses)].itertuples():
            j = b.key.get((r.sku, r.dc_id))
            dd = max(1, b.day(r.promised_date))
            if j is not None and dd <= H:
                inflow[j, dd - 1] += r.units
    return inflow, outflow


def simulate(on0, inflow, outflow, demand):
    """Vectorised daily stock simulation. Returns (on_hand (K, H), lost (K, H), shortfall (K, H))."""
    k = len(on0)
    oh = on0.astype(float).copy()
    on_hand, lost, short = np.empty((k, H)), np.empty((k, H)), np.zeros((k, H))
    for t in range(H):
        avail = oh + inflow[:, t] - outflow[:, t]
        short[:, t] = np.maximum(-avail, 0)  # outbound move larger than stock available that day
        avail = np.maximum(avail, 0)
        sold = np.minimum(avail, demand[:, t])
        lost[:, t] = demand[:, t] - sold
        oh = avail - sold
        on_hand[:, t] = oh
    return on_hand, lost, short


def lost_units_batch(on0, inflow, outflow, demand_row):
    """Total lost units for K variants of one series (inflow/outflow (K, H), demand_row (H,))."""
    oh = np.asarray(on0, dtype=float).copy()
    lost = np.zeros(len(oh))
    for t in range(H):
        avail = np.maximum(oh + inflow[:, t] - outflow[:, t], 0)
        sold = np.minimum(avail, demand_row[t])
        lost += demand_row[t] - sold
        oh = avail - sold
    return lost


@dataclass
class Projection:
    inflow: np.ndarray
    outflow: np.ndarray
    on_hand: np.ndarray
    lost: np.ndarray
    metrics: pd.DataFrame


def project(b: Base, inflow, outflow) -> Projection:
    on0 = b.inv.qty_on_hand.values.astype(float)
    on_hand, lost, _ = simulate(on0, inflow, outflow, b.demand)
    net = np.cumsum(inflow - outflow, axis=1)
    cum_d, cum_v = np.cumsum(b.demand, axis=1), np.cumsum(b.var, axis=1)

    def p_stockout(h):
        supply, mean, sd = on0 + net[:, h - 1], cum_d[:, h - 1], np.sqrt(cum_v[:, h - 1])
        with np.errstate(divide="ignore", invalid="ignore"):
            z = (supply - mean) / sd
            p = 0.5 * (1 - _erf(z / math.sqrt(2)))
        return np.where(sd > 0, p, (mean > supply).astype(float))

    hit = (on_hand <= 1e-9) & (b.demand > 0)
    first = np.where(hit.any(axis=1), hit.argmax(axis=1) + 1, 0)
    daily_mean = b.demand.mean(axis=1)
    cost, asp = b.inv.unit_cost_gbp.values, b.inv.asp_gbp.values
    excess_units = np.maximum(on_hand[:, -1] - EXCESS_WEEKS * 7 * daily_mean, 0)
    obsolete = b.inv.lifecycle_status.isin(OBSOLETE_STATUSES).values
    lost_units = lost.sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        wos = np.where(daily_mean > 0, on0 / (daily_mean * 7), np.nan)
    m = pd.DataFrame({
        "on_hand": on0, "inbound_committed": inflow.sum(axis=1), "outbound_committed": outflow.sum(axis=1),
        "projected_on_hand_d28": on_hand[:, 27], "projected_on_hand_d90": on_hand[:, -1],
        "days_of_cover": first, "stockout_prob_d14": p_stockout(14), "stockout_prob_d28": p_stockout(28),
        "stockout_prob_d90": p_stockout(90), "projected_lost_units_90": lost_units,
        "projected_lost_sales_gbp_90": lost_units * asp, "excess_units": excess_units,
        "excess_value_gbp": excess_units * cost, "obsolete_value_gbp": np.where(obsolete, on0 * cost, 0.0),
        "weeks_of_supply": wos, "daily_demand": daily_mean,
    })
    return Projection(inflow, outflow, on_hand, lost, m)


@dataclass
class State:
    key: tuple
    moves: pd.DataFrame
    orders: pd.DataFrame
    committed: Projection
    with_proposals: Projection


_state: State | None = None
_state_lock = threading.Lock()
_recs: dict = {}


def state() -> State:
    """Current projections; recomputed whenever the hub tables change (or base data reloads)."""
    global _state
    b = base()
    k = hub_key() + (b.loaded_at,)
    with _state_lock:
        if _state is None or _state.key != k:
            moves, orders = hub_rows()
            committed = project(b, *flows(b, moves, orders, COMMITTED_MOVE, COMMITTED_ORDER))
            proposals = project(b, *flows(b, moves, orders, COMMITTED_MOVE + ("Proposed",),
                                          COMMITTED_ORDER + ("Proposed",)))
            _state = State(k, moves, orders, committed, proposals)
            _recs.clear()
        return _state


# --- Movement economics -------------------------------------------------------
def cost_row(b: Base, scenario, sku, origin, dest, mode):
    try:
        return b.costs.loc[(scenario, sku, origin, dest, mode)]
    except KeyError:
        raise ValueError(f"No {mode} lane cost for {sku} {origin} -> {dest} in scenario '{scenario}'")


def move_cost(c, units):
    units = np.asarray(units, dtype=float)
    freight_var = units * c.freight_per_unit_gbp
    freight_total = np.maximum(c.min_charge_gbp, c.fixed_cost_per_move_total_gbp + freight_var)
    handling, insurance = units * c.handling_per_unit_gbp, units * c.insurance_per_unit_gbp
    net_duty = units * c.net_duty_per_unit_gbp
    return {"freight": freight_var, "fixed": freight_total - freight_var, "handling": handling,
            "insurance": insurance, "net_duty": net_duty, "total": freight_total + handling + insurance + net_duty}


def available_at(b: Base, p: Projection, j: int, ship_day: int) -> float:
    """Units physically available at series j on ship_day before that day's sales."""
    prev = b.inv.qty_on_hand.values[j] if ship_day <= 1 else p.on_hand[j, ship_day - 2]
    return float(prev + p.inflow[j, ship_day - 1] - p.outflow[j, ship_day - 1])


def evaluate_options(b: Base, p: Projection, sku, origin, dest, modes, units, ship_day, scenario):
    """Economics for K quantities x M modes of one move. Returns a list of dicts (one per mode) of arrays."""
    o, d = b.key.get((sku, origin)), b.key.get((sku, dest))
    if o is None or d is None:
        raise ValueError(f"{sku} is not stocked at {origin if o is None else dest}")
    units = np.asarray(units, dtype=float)
    k, ts = len(units), ship_day
    asp_o, asp_d = b.inv.asp_gbp.values[o], b.inv.asp_gbp.values[d]
    base_lost_o, base_lost_d = p.lost[o].sum() * asp_o, p.lost[d].sum() * asp_d

    out_o = np.repeat(p.outflow[o][None, :], k, axis=0)
    out_o[:, ts - 1] += units
    lost_o = lost_units_batch(np.full(k, b.inv.qty_on_hand.values[o]), np.repeat(p.inflow[o][None, :], k, axis=0),
                              out_o, b.demand[o]) * asp_o
    created = np.maximum(lost_o - base_lost_o, 0)
    results = []
    for mode in modes:
        c = cost_row(b, scenario, sku, origin, dest, mode)
        transit = int(math.ceil(c.transit_days_mean))
        te = ts + transit
        in_d = np.repeat(p.inflow[d][None, :], k, axis=0)
        if te <= H:
            in_d[:, te - 1] += units
        lost_d = lost_units_batch(np.full(k, b.inv.qty_on_hand.values[d]), in_d,
                                  np.repeat(p.outflow[d][None, :], k, axis=0), b.demand[d]) * asp_d
        avoided = np.maximum(base_lost_d - lost_d, 0)
        cost = move_cost(c, units)
        results.append({"mode": mode, "transit_days": transit, "eta_day": te, "avoided": avoided, "created": created,
                        "cost": cost, "duty_basis": c.duty_basis, "co2": units * c.co2_kg_per_unit})
    return results


def rule_ok(avoided, created, total_cost):
    return (created < avoided) & (total_cost + created < avoided)


def evaluate_movement(sku, origin, dest, mode, units, ship_date=None, scenario="Baseline", exclude_move=None):
    b = base()
    st = state()
    p = st.committed
    if exclude_move is not None:  # re-evaluating a committed move: take it out of the baseline first
        p = project(b, *flows(b, st.moves, st.orders, COMMITTED_MOVE, COMMITTED_ORDER, exclude_move=exclude_move))
    if origin == dest:
        raise ValueError("Origin and destination must differ")
    units = int(units)
    if units <= 0:
        raise ValueError("Units must be positive")
    ship_date = ship_date or b.date_of(1)
    ship_day = b.day(ship_date)
    if not 1 <= ship_day <= H:
        raise ValueError(f"Ship date must be between {b.date_of(1)} and {b.date_of(H)}")
    o = b.key.get((sku, origin))
    if o is None:
        raise ValueError(f"{sku} is not stocked at {origin}")
    avail = available_at(b, p, o, ship_day)
    r = evaluate_options(b, p, sku, origin, dest, [mode], [units], ship_day, scenario)[0]
    cost = {k: round(float(v[0]), 2) for k, v in r["cost"].items()}
    avoided, created = float(r["avoided"][0]), float(r["created"][0])
    ok = bool(rule_ok(avoided, created, cost["total"])) and units <= avail
    d = b.key[(sku, dest)]
    return {
        "sku": sku, "product_name": b.inv.product_name.values[o], "origin_dc_id": origin, "dest_dc_id": dest,
        "mode": mode, "units": units, "scenario": scenario, "ship_date": str(ship_date),
        "eta": str(b.date_of(r["eta_day"])), "transit_days": r["transit_days"], "cost": cost,
        "lost_sales_avoided_gbp": round(avoided, 2), "lost_sales_created_gbp": round(created, 2),
        "net_benefit_gbp": round(avoided - created - cost["total"], 2), "meets_rule": ok,
        "origin_available_units": round(avail, 1), "duty_basis": r["duty_basis"],
        "co2_kg": round(float(r["co2"][0]), 1), "dest_stockout_date": stockout_date(b, p, d),
        "rule": ("ok" if ok else
                 "units exceed stock available at origin on the ship date" if units > avail else
                 "lost sales created at origin must be below lost sales avoided, and cost + created below avoided"),
    }


def stockout_date(b: Base, p: Projection, j: int):
    doc = int(p.metrics.days_of_cover.values[j])
    return str(b.date_of(doc)) if doc else None


def qty_grid(case_pack, max_units, target_units):
    cp = max(int(case_pack or 1), 1)
    steps = int(max_units // cp)
    if steps < 1:
        return np.array([])
    ks = np.arange(1, steps + 1)
    if steps > MAX_QTY_STEPS:
        ks = np.unique(np.concatenate([np.linspace(1, steps, MAX_QTY_STEPS).round().astype(int),
                                       [min(steps, max(1, int(math.ceil(target_units / cp))))]]))
    return ks * cp


def recommend_movements(scenario="Baseline"):
    b, st = base(), state()
    cache_key = ("moves", scenario, st.key)
    if cache_key in _recs:
        return _recs[cache_key]
    p = st.committed
    proposed = set()
    if len(st.moves):
        pm = st.moves[st.moves.status == "Proposed"]
        proposed = set(zip(pm.sku, pm.origin_dc_id, pm.dest_dc_id))
    lost_units = p.metrics.projected_lost_units_90.values
    on0 = b.inv.qty_on_hand.values
    by_sku = b.inv.groupby("sku").indices
    try:
        scen_costs = b.costs.loc[scenario]
    except KeyError:
        raise ValueError(f"Unknown scenario '{scenario}'")
    recs = []
    for d in np.where(lost_units > 0.5)[0]:
        sku, dest = b.inv.sku.values[d], b.inv.dc_id.values[d]
        best = None
        for o in by_sku[sku]:
            origin = b.inv.dc_id.values[o]
            if o == d or (sku, origin, dest) in proposed:
                continue
            avail = available_at(b, p, o, 1)
            grid = qty_grid(b.inv.case_pack.values[o], avail, lost_units[d])
            if not len(grid):
                continue
            try:
                modes = list(scen_costs.loc[(sku, origin, dest)].index)
            except KeyError:
                continue
            for r in evaluate_options(b, p, sku, origin, dest, modes, grid, 1, scenario):
                total = r["cost"]["total"]
                ok = rule_ok(r["avoided"], r["created"], total)
                if not ok.any():
                    continue
                net = np.where(ok, r["avoided"] - r["created"] - total, -np.inf)
                i = int(net.argmax())
                if best is None or net[i] > best["net"]:
                    best = {"net": float(net[i]), "o": o, "origin": origin, "r": r, "i": i, "units": int(grid[i])}
        if best is None:
            continue
        r, i = best["r"], best["i"]
        cost = {k: round(float(v[i]), 2) for k, v in r["cost"].items()}
        avoided, created = float(r["avoided"][i]), float(r["created"][i])
        dn, on = b.dcs.dc_name.get(dest, dest), b.dcs.dc_name.get(best["origin"], best["origin"])
        so = stockout_date(b, p, d)
        recs.append({
            "sku": sku, "product_name": b.inv.product_name.values[d], "origin_dc_id": best["origin"],
            "dest_dc_id": dest, "mode": r["mode"], "units": best["units"], "scenario": scenario,
            "ship_date": str(b.date_of(1)), "eta": str(b.date_of(r["eta_day"])), "transit_days": r["transit_days"],
            "cost": cost, "lost_sales_avoided_gbp": round(avoided, 2), "lost_sales_created_gbp": round(created, 2),
            "net_benefit_gbp": round(best["net"], 2), "dest_stockout_date": so, "duty_basis": r["duty_basis"],
            "rationale": (f"{dn} is projected to lose £{p.metrics.projected_lost_sales_gbp_90.values[d]:,.0f} "
                          f"({lost_units[d]:,.0f} units) over 90 days" + (f", out of stock from {so}" if so else "")
                          + f". Moving {best['units']} units from {on} by {r['mode']} arrives "
                          f"{b.date_of(r['eta_day'])}, avoids £{avoided:,.0f} of lost sales, creates £{created:,.0f} "
                          f"at {on} and costs £{cost['total']:,.0f} (net duty £{cost['net_duty']:,.0f})."),
        })
    recs.sort(key=lambda x: -x["net_benefit_gbp"])
    _recs[cache_key] = recs
    return recs


def recommend_factory_orders(scenario="Baseline"):
    b, st = base(), state()
    cache_key = ("orders", scenario, st.key)
    if cache_key in _recs:
        return _recs[cache_key]
    p = st.committed
    moves = {(r["sku"], r["dest_dc_id"]): r for r in recommend_movements(scenario)}
    proposed = set()
    if len(st.orders):
        po = st.orders[st.orders.status == "Proposed"]
        proposed = set(zip(po.sku, po.dc_id))
    lost_units = p.metrics.projected_lost_units_90.values
    out = []
    for j in np.where(lost_units > 0.5)[0]:
        sku, dc = b.inv.sku.values[j], b.inv.dc_id.values[j]
        if (sku, dc) in proposed or (sku, dc) not in b.params.index:
            continue
        if b.inv.lifecycle_status.values[j] in OBSOLETE_STATUSES or b.inv.is_limited_edition.values[j]:
            continue
        par = b.params.loc[(sku, dc)]
        asp = b.inv.asp_gbp.values[j]
        inflow, outflow = p.inflow[j].copy(), p.outflow[j].copy()
        mv = moves.get((sku, dc))
        if mv:  # assume the best move happens; order for what is still short
            te = b.day(date.fromisoformat(mv["eta"]))
            if te <= H:
                inflow[te - 1] += mv["units"]
        remaining = lost_units_batch([b.inv.qty_on_hand.values[j]], inflow[None, :], outflow[None, :],
                                     b.demand[j])[0]
        if remaining < 0.5:
            continue
        cp = max(int(par.case_pack or b.inv.case_pack.values[j] or 1), 1)
        units = int(math.ceil(max(float(par.recommended_qty or 0), remaining) / cp) * cp)
        lt = int(math.ceil(par.lead_time_days or 30))
        eta_day = 1 + lt
        inflow2 = inflow.copy()
        if eta_day <= H:
            inflow2[eta_day - 1] += units
        after = lost_units_batch([b.inv.qty_on_hand.values[j]], inflow2[None, :], outflow[None, :], b.demand[j])[0]
        so = stockout_date(b, p, j)
        eta = b.date_of(eta_day)
        unit_cost = float(b.inv.unit_cost_gbp.values[j])
        out.append({
            "sku": sku, "product_name": b.inv.product_name.values[j], "dc_id": dc, "supplier_id": par.supplier_id,
            "units": units, "lead_time_days": lt, "order_date": str(b.date_of(1)), "eta": str(eta),
            "arrives_after_stockout": bool(so and eta > date.fromisoformat(so)),
            "lost_sales_avoided_gbp": round(float((remaining - after) * asp), 2),
            "remaining_lost_sales_gbp": round(float(after * asp), 2),
            "order_value_gbp": round(units * unit_cost, 2), "dest_stockout_date": so,
            "rationale": (f"{remaining:,.0f} units of demand still short at {b.dcs.dc_name.get(dc, dc)} over 90 days"
                          + (" after the recommended stock move" if mv else "")
                          + f". Ordering {units} (case pack {cp}) with a {lt}-day lead time lands {eta}"
                          + (", after the projected stockout" if so and eta > date.fromisoformat(so) else "") + "."),
        })
    out.sort(key=lambda x: -x["lost_sales_avoided_gbp"])
    _recs[cache_key] = out
    return out


def evaluate_factory_order(sku, dc_id, units, promised_date):
    """Lost sales an order avoids against the committed projection (excluding nothing else)."""
    b, st = base(), state()
    p = st.committed
    j = b.key.get((sku, dc_id))
    if j is None:
        return None
    d = b.day(promised_date)
    inflow = p.inflow[j].copy()
    if 1 <= d <= H:
        inflow[d - 1] += units
    before = p.lost[j].sum()
    after = lost_units_batch([b.inv.qty_on_hand.values[j]], inflow[None, :], p.outflow[j][None, :], b.demand[j])[0]
    return {"lost_sales_avoided_gbp": round(float((before - after) * b.inv.asp_gbp.values[j]), 2),
            "arrives_in_horizon": bool(1 <= d <= H), "dest_stockout_date": stockout_date(b, p, j)}
