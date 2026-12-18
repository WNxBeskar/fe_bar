"""Hub service layer: the one place that reads and writes hub state. FastAPI routes (routes_core) and the assistant
(routes_chat / agent) both call these functions in-process. Returns plain JSON-serialisable dicts and lists.

Errors: ValueError -> 400, LookupError -> 404, StateError -> 409.
"""

import math
from datetime import date, datetime, timedelta
from decimal import Decimal

import numpy as np
from psycopg.types.json import Jsonb

from backend import engine
from backend.db import cursor, query

MOVE_FIELDS_EDITABLE = {"units", "mode", "ship_date", "notes", "scenario", "rationale"}
ORDER_FIELDS_EDITABLE = {"units", "lead_time_days", "promised_date", "order_date", "notes", "unit_cost_gbp",
                         "supplier_id", "rationale"}
MOVE_TRANSITIONS = {"In Transit": {"Approved"}, "Received": {"In Transit"}, "Cancelled": {"Approved", "In Transit"}}
ORDER_TRANSITIONS = {"Received": {"Approved"}, "Cancelled": {"Approved"}}
SOURCES = {"Recommender", "Assistant", "User"}


class StateError(Exception):
    """Invalid state transition or a business rule that blocks the action (HTTP 409)."""


# --- helpers -------------------------------------------------------------------
def _clean(v):
    if isinstance(v, Decimal):
        return round(float(v), 2)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        f = float(v)
        return None if math.isnan(f) else round(f, 4)
    if isinstance(v, np.bool_):
        return bool(v)
    return v


def _row(r):
    if r is None:
        return None
    out = {}
    for k, v in dict(r).items():
        v = _clean(v)
        out[k] = round(v, 2) if isinstance(v, float) and k.endswith("_gbp") else v
    return out


def _date(v, name):
    if v is None or isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)")


def _int(v, name):
    try:
        i = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number")
    return i


def _audit(cur, entity, entity_id, action, actor, before, after):
    cur.execute("""INSERT INTO hub.audit_log (entity, entity_id, action, actor, before, after)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (entity, entity_id, action, actor, Jsonb(_row(before)) if before else None,
                 Jsonb(_row(after)) if after else None))


def _source(source):
    if source not in SOURCES:
        raise ValueError(f"source must be one of {sorted(SOURCES)}")
    return source


def _dc_name(dc_id):
    return engine.base().dcs.dc_name.get(dc_id, dc_id)


# --- reference -------------------------------------------------------------------
def meta():
    b = engine.base()
    return {
        "as_of": str(b.as_of), "horizon_days": engine.H,
        "scenarios": sorted(b.costs.index.get_level_values(0).unique().tolist(),
                            key=lambda s: (s != "Baseline", s)),
        "dcs": [{"dc_id": i, "dc_name": r.dc_name, "country": r.country, "customs_territory": r.customs_territory}
                for i, r in b.dcs.sort_index().iterrows()],
        "modes": ["Road", "Sea", "Air", "Courier"],
        "suppliers": [{"supplier_id": i, "supplier_name": r.supplier_name,
                       "quoted_lead_time_days": _clean(r.quoted_lead_time_days),
                       "actual_lead_time_days": _clean(r.actual_lead_time_days)}
                      for i, r in b.suppliers.sort_index().iterrows()],
    }


def search_products(q=None):
    p = engine.base().products.reset_index()
    if q:
        ql = str(q).lower()
        hit = p.sku.str.lower().str.contains(ql, regex=False) | p.product_name.str.lower().str.contains(ql, regex=False)
        for col in ("faction_name", "faction_abbrev", "game_system"):  # e.g. "admech", "SM", "Kill Team"
            if col in p:
                hit |= p[col].fillna("").str.lower().str.contains(ql, regex=False)
        p = p[hit]
    cols = ["sku", "product_name", "game_system", "faction_abbrev", "case_pack", "unit_cost_gbp"]
    return [_row(r) for r in p[cols].head(50).to_dict("records")]


# --- inventory -------------------------------------------------------------------
INV_COLS = ["on_hand", "inbound_committed", "outbound_committed", "projected_on_hand_d28", "projected_on_hand_d90",
            "days_of_cover", "stockout_prob_d14", "stockout_prob_d28", "projected_lost_units_90",
            "projected_lost_sales_gbp_90", "excess_value_gbp", "obsolete_value_gbp", "weeks_of_supply"]


def _inventory_frame(proj=None):
    b, st = engine.base(), engine.state()
    p = proj or st.committed
    df = b.inv[["sku", "dc_id", "product_name", "game_system", "lifecycle_status", "abc_class", "asp_gbp",
                "unit_cost_gbp", "case_pack"]].copy()
    for c in INV_COLS:
        df[c] = p.metrics[c].values
    df["dc_name"] = df.dc_id.map(b.dcs.dc_name)
    df["faction_abbrev"] = df.sku.map(b.products.faction_abbrev)
    df["stockout_date"] = [str(b.date_of(int(d))) if d else None for d in df.days_of_cover]
    df["days_of_cover"] = df.days_of_cover.where(df.days_of_cover > 0, None)
    return df


def inventory_rows(dc=None, q=None, risk=None, scenario="Baseline"):
    df = _inventory_frame()
    if dc:
        df = df[df.dc_id == dc]
    if q:
        ql = str(q).lower()
        df = df[df.sku.str.lower().str.contains(ql, regex=False)
                | df.product_name.str.lower().str.contains(ql, regex=False)]
    if risk == "high":
        df = df[df.stockout_prob_d28 >= 0.5]
    elif risk == "stockout":
        df = df[df.stockout_date.notna()]
    elif risk == "excess":
        df = df[df.excess_value_gbp > 0]
    elif risk:
        raise ValueError("risk must be one of high, stockout, excess")
    df = df.sort_values(["projected_lost_sales_gbp_90", "stockout_prob_d28"], ascending=False)
    return [_row(r) for r in df.to_dict("records")]


def sku_detail(sku):
    b, st = engine.base(), engine.state()
    if sku not in b.products.index:
        raise LookupError(f"Unknown SKU {sku}")
    p = st.committed
    rows = [r for r in inventory_rows(q=None) if r["sku"] == sku]
    idx = [i for i, s in enumerate(b.inv.sku.values) if s == sku]
    projection = []
    for j in idx:
        net_in = p.inflow[j] - p.outflow[j]
        projection.append({"dc_id": b.inv.dc_id.values[j], "days": [
            {"date": str(b.dates[t]), "on_hand": round(float(p.on_hand[j, t]), 1), "inbound": round(float(net_in[t]), 1),
             "demand": round(float(b.demand[j, t]), 2), "lost": round(float(p.lost[j, t]), 2)} for t in range(engine.H)]})
    pos = b.open_pos[b.open_pos.sku == sku]
    try:
        lanes = b.costs.loc[("Baseline", sku)].reset_index()
        lanes = lanes[["origin_dc_id", "dest_dc_id", "mode", "transit_days_mean", "variable_cost_per_unit_gbp",
                       "fixed_cost_per_move_total_gbp", "net_duty_per_unit_gbp", "duty_basis"]]
        lane_rows = [_row(r) for r in lanes.to_dict("records")]
    except KeyError:
        lane_rows = []
    prod = _row(b.products.loc[sku].to_dict())
    prod["sku"] = sku
    return {
        "product": prod, "positions": rows, "projection": projection,
        "open_purchase_orders": [_row(r) for r in pos.to_dict("records")],
        "factory_orders": list_factory_orders(sku=sku), "movements": list_movements(sku=sku), "lanes": lane_rows,
    }


# --- recommendations -------------------------------------------------------------
def recommendations(scenario="Baseline", limit=50):
    limit = _int(limit, "limit")
    return {"scenario": scenario, "movements": engine.recommend_movements(scenario)[:limit],
            "factory_orders": engine.recommend_factory_orders(scenario)[:limit]}


def evaluate_movement(sku, origin_dc_id, dest_dc_id, mode, units, ship_date=None, scenario="Baseline"):
    return engine.evaluate_movement(sku, origin_dc_id, dest_dc_id, mode, _int(units, "units"),
                                    _date(ship_date, "ship_date"), scenario or "Baseline")


# --- movements -------------------------------------------------------------------
def list_movements(status=None, sku=None):
    sql, params = "SELECT * FROM hub.inventory_movements WHERE true", {}
    if status:
        sql += " AND status = %(status)s"
        params["status"] = status
    if sku:
        sql += " AND sku = %(sku)s"
        params["sku"] = sku
    rows = [_row(r) for r in query(sql + " ORDER BY proposed_at DESC", params)]
    names = engine.base().products["product_name"]
    for r in rows:
        r["origin_dc_name"], r["dest_dc_name"] = _dc_name(r["origin_dc_id"]), _dc_name(r["dest_dc_id"])
        r["product_name"] = names.get(r["sku"])
    return rows


def _get_movement(cur, movement_id, lock=True):
    cur.execute("SELECT * FROM hub.inventory_movements WHERE movement_id = %s" + (" FOR UPDATE" if lock else ""),
                (movement_id,))
    r = cur.fetchone()
    if r is None:
        raise LookupError(f"Movement {movement_id} not found")
    return r


def _econ_columns(ev):
    c = ev["cost"]
    return {"ship_date": ev["ship_date"], "eta": ev["eta"], "est_freight_gbp": c["freight"],
            "est_handling_gbp": c["handling"], "est_insurance_gbp": c["insurance"], "est_net_duty_gbp": c["net_duty"],
            "est_fixed_gbp": c["fixed"], "est_total_cost_gbp": c["total"],
            "lost_sales_avoided_gbp": ev["lost_sales_avoided_gbp"],
            "lost_sales_created_gbp": ev["lost_sales_created_gbp"], "net_benefit_gbp": ev["net_benefit_gbp"]}


def create_movement(payload, actor, source):
    _source(source)
    if not actor:
        raise ValueError("An acting user is required")
    for f in ("sku", "origin_dc_id", "dest_dc_id", "mode", "units"):
        if payload.get(f) in (None, ""):
            raise ValueError(f"{f} is required")
    ev = evaluate_movement(payload["sku"], payload["origin_dc_id"], payload["dest_dc_id"], payload["mode"],
                           payload["units"], payload.get("ship_date"), payload.get("scenario") or "Baseline")
    if ev["units"] > ev["origin_available_units"]:
        raise ValueError(f"Only {ev['origin_available_units']:.0f} units available at {ev['origin_dc_id']} on "
                         f"{ev['ship_date']}")
    cols = {"sku": ev["sku"], "origin_dc_id": ev["origin_dc_id"], "dest_dc_id": ev["dest_dc_id"], "mode": ev["mode"],
            "units": ev["units"], "scenario": ev["scenario"], "status": "Proposed", "source": source,
            **_econ_columns(ev), "rationale": payload.get("rationale"), "notes": payload.get("notes"),
            "proposed_by": actor, "updated_by": actor}
    with cursor(commit=True) as cur:
        cur.execute(f"""INSERT INTO hub.inventory_movements ({', '.join(cols)})
                        VALUES ({', '.join('%s' for _ in cols)}) RETURNING *""", list(cols.values()))
        row = cur.fetchone()
        _audit(cur, "movement", row["movement_id"], "create", actor, None, row)
    out = _row(row)
    out["evaluation"] = ev
    return out


def update_movement(movement_id, changes, actor):
    changes = dict(changes or {})
    status = changes.pop("status", None)
    if status in ("Approved", "Rejected", "Proposed"):
        raise ValueError("Use approve / reject; status can only be set to In Transit, Received or Cancelled")
    unknown = set(changes) - MOVE_FIELDS_EDITABLE
    if unknown:
        raise ValueError(f"Cannot edit {sorted(unknown)}")
    with cursor(commit=True) as cur:
        before = _get_movement(cur, movement_id)
        sets = {}
        if changes:
            econ_keys = {"units", "mode", "ship_date", "scenario"}
            if econ_keys & set(changes) and before["status"] != "Proposed":
                raise StateError(f"Only Proposed movements can change units, mode, ship date or scenario "
                                 f"(this one is {before['status']}); notes can be edited at any time")
            if econ_keys & set(changes):
                ev = evaluate_movement(before["sku"], before["origin_dc_id"], before["dest_dc_id"],
                                       changes.get("mode", before["mode"]), changes.get("units", before["units"]),
                                       changes.get("ship_date", before["ship_date"]),
                                       changes.get("scenario", before["scenario"]))
                if ev["units"] > ev["origin_available_units"]:
                    raise ValueError(f"Only {ev['origin_available_units']:.0f} units available at origin")
                sets.update(_econ_columns(ev), units=ev["units"], mode=ev["mode"], scenario=ev["scenario"])
            for k in ("notes", "rationale"):
                if k in changes:
                    sets[k] = changes[k]
        if status:
            allowed = MOVE_TRANSITIONS.get(status)
            if allowed is None:
                raise ValueError(f"Unknown status {status}")
            if before["status"] not in allowed:
                raise StateError(f"Cannot move a {before['status']} movement to {status}")
            sets["status"] = status
        if not sets:
            raise ValueError("Nothing to change")
        sets.update(updated_by=actor, updated_at=datetime.utcnow())
        cur.execute(f"""UPDATE hub.inventory_movements SET {', '.join(f'{k} = %s' for k in sets)}
                        WHERE movement_id = %s RETURNING *""", [*sets.values(), movement_id])
        row = cur.fetchone()
        _audit(cur, "movement", movement_id, f"status:{status}" if status else "edit", actor, before, row)
    return _row(row)


def approve_movement(movement_id, actor):
    with cursor(commit=True) as cur:
        before = _get_movement(cur, movement_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed movements can be approved (this one is {before['status']})")
        # Re-evaluate against the committed state as it is now: earlier approvals may have changed the picture
        ev = evaluate_movement(before["sku"], before["origin_dc_id"], before["dest_dc_id"], before["mode"],
                               before["units"], max(before["ship_date"], engine.base().date_of(1)), before["scenario"])
        if not ev["meets_rule"]:
            raise StateError(f"Blocked: {ev['rule']} (avoided £{ev['lost_sales_avoided_gbp']:,.0f}, created "
                             f"£{ev['lost_sales_created_gbp']:,.0f}, cost £{ev['cost']['total']:,.0f})")
        sets = {**_econ_columns(ev), "status": "Approved", "approved_by": actor, "approved_at": datetime.utcnow(),
                "updated_by": actor, "updated_at": datetime.utcnow()}
        cur.execute(f"""UPDATE hub.inventory_movements SET {', '.join(f'{k} = %s' for k in sets)}
                        WHERE movement_id = %s RETURNING *""", [*sets.values(), movement_id])
        row = cur.fetchone()
        _audit(cur, "movement", movement_id, "approve", actor, before, row)
    out = _row(row)
    out["evaluation"] = ev
    return out


def reject_movement(movement_id, actor, reason=None):
    with cursor(commit=True) as cur:
        before = _get_movement(cur, movement_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed movements can be rejected (this one is {before['status']})")
        notes = before["notes"] if not reason else f"{(before['notes'] or '').strip()} Rejected: {reason}".strip()
        cur.execute("""UPDATE hub.inventory_movements SET status = 'Rejected', notes = %s, updated_by = %s,
                       updated_at = now() WHERE movement_id = %s RETURNING *""", (notes, actor, movement_id))
        row = cur.fetchone()
        _audit(cur, "movement", movement_id, "reject", actor, before, row)
    return _row(row)


def delete_movement(movement_id, actor):
    with cursor(commit=True) as cur:
        before = _get_movement(cur, movement_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed movements can be deleted (this one is {before['status']})")
        cur.execute("DELETE FROM hub.inventory_movements WHERE movement_id = %s", (movement_id,))
        _audit(cur, "movement", movement_id, "delete", actor, before, None)
    return {"deleted": movement_id}


# --- factory orders --------------------------------------------------------------
def list_factory_orders(status=None, sku=None):
    sql, params = "SELECT * FROM hub.factory_orders WHERE true", {}
    if status:
        sql += " AND status = %(status)s"
        params["status"] = status
    if sku:
        sql += " AND sku = %(sku)s"
        params["sku"] = sku
    b = engine.base()
    rows = [_row(r) for r in query(sql + " ORDER BY proposed_at DESC", params)]
    names = b.products["product_name"]
    for r in rows:
        r["dc_name"] = _dc_name(r["dc_id"])
        r["product_name"] = names.get(r["sku"])
        sup = r["supplier_id"]
        r["supplier_name"] = b.suppliers.supplier_name.get(sup, sup)
    return rows


def _order_defaults(b, sku, dc_id):
    if sku not in b.products.index:
        raise ValueError(f"Unknown SKU {sku}")
    if dc_id not in b.dcs.index:
        raise ValueError(f"Unknown DC {dc_id}")
    prod = b.products.loc[sku]
    supplier, lead = prod.supplier_id, None
    if (sku, dc_id) in b.params.index:
        par = b.params.loc[(sku, dc_id)]
        supplier = par.supplier_id or supplier
        lead = par.lead_time_days
    if lead is None or (isinstance(lead, float) and math.isnan(lead)):
        sup = b.suppliers.loc[supplier] if supplier in b.suppliers.index else None
        lead = (sup.actual_lead_time_days if sup is not None and sup.actual_lead_time_days == sup.actual_lead_time_days
                else sup.quoted_lead_time_days if sup is not None else 30)
    return supplier, int(math.ceil(float(lead))), float(prod.unit_cost_gbp)


def _get_order(cur, order_id, lock=True):
    cur.execute("SELECT * FROM hub.factory_orders WHERE order_id = %s" + (" FOR UPDATE" if lock else ""), (order_id,))
    r = cur.fetchone()
    if r is None:
        raise LookupError(f"Factory order {order_id} not found")
    return r


def create_factory_order(payload, actor, source):
    _source(source)
    if not actor:
        raise ValueError("An acting user is required")
    b = engine.base()
    sku, dc = payload.get("sku"), payload.get("dc_id")
    if not sku or not dc:
        raise ValueError("sku and dc_id are required")
    units = _int(payload.get("units"), "units")
    if units <= 0:
        raise ValueError("units must be positive")
    supplier, lead, unit_cost = _order_defaults(b, sku, dc)
    supplier = payload.get("supplier_id") or supplier
    if supplier not in b.suppliers.index:
        raise ValueError(f"Unknown supplier {supplier}")
    lead = _int(payload.get("lead_time_days") or lead, "lead_time_days")
    if lead <= 0:
        raise ValueError("lead_time_days must be positive")
    order_date = _date(payload.get("order_date"), "order_date") or b.date_of(1)
    promised = order_date + timedelta(days=lead)
    cols = {"sku": sku, "dc_id": dc, "supplier_id": supplier, "units": units,
            "unit_cost_gbp": float(payload.get("unit_cost_gbp") or unit_cost), "order_date": order_date,
            "lead_time_days": lead, "promised_date": promised, "status": "Proposed", "source": source,
            "rationale": payload.get("rationale"), "notes": payload.get("notes"), "proposed_by": actor,
            "updated_by": actor}
    with cursor(commit=True) as cur:
        cur.execute(f"""INSERT INTO hub.factory_orders ({', '.join(cols)})
                        VALUES ({', '.join('%s' for _ in cols)}) RETURNING *""", list(cols.values()))
        row = cur.fetchone()
        _audit(cur, "factory_order", row["order_id"], "create", actor, None, row)
    out = _row(row)
    out["impact"] = engine.evaluate_factory_order(sku, dc, units, promised)
    return out


def update_factory_order(order_id, changes, actor):
    changes = dict(changes or {})
    status = changes.pop("status", None)
    if status in ("Approved", "Rejected", "Proposed"):
        raise ValueError("Use approve / reject; status can only be set to Received or Cancelled")
    unknown = set(changes) - ORDER_FIELDS_EDITABLE
    if unknown:
        raise ValueError(f"Cannot edit {sorted(unknown)}")
    b = engine.base()
    with cursor(commit=True) as cur:
        before = _get_order(cur, order_id)
        sets = {}
        if changes:
            if before["status"] not in ("Proposed", "Approved"):
                raise StateError(f"Only Proposed or Approved orders can be edited (this one is {before['status']})")
            if "units" in changes:
                sets["units"] = _int(changes["units"], "units")
                if sets["units"] <= 0:
                    raise ValueError("units must be positive")
            if "supplier_id" in changes:
                if changes["supplier_id"] not in b.suppliers.index:
                    raise ValueError(f"Unknown supplier {changes['supplier_id']}")
                sets["supplier_id"] = changes["supplier_id"]
            if "unit_cost_gbp" in changes:
                sets["unit_cost_gbp"] = float(changes["unit_cost_gbp"])
            order_date = _date(changes.get("order_date"), "order_date") or before["order_date"]
            if "promised_date" in changes:
                promised = _date(changes["promised_date"], "promised_date")
                lead = (promised - order_date).days
            else:
                lead = _int(changes.get("lead_time_days", before["lead_time_days"]), "lead_time_days")
                promised = order_date + timedelta(days=lead)
            if lead <= 0:
                raise ValueError("promised date must be after the order date")
            sets.update(order_date=order_date, lead_time_days=lead, promised_date=promised)
            for k in ("notes", "rationale"):
                if k in changes:
                    sets[k] = changes[k]
        if status:
            allowed = ORDER_TRANSITIONS.get(status)
            if allowed is None:
                raise ValueError(f"Unknown status {status}")
            if before["status"] not in allowed:
                raise StateError(f"Cannot move a {before['status']} order to {status}")
            sets["status"] = status
        if not sets:
            raise ValueError("Nothing to change")
        sets.update(updated_by=actor, updated_at=datetime.utcnow())
        cur.execute(f"""UPDATE hub.factory_orders SET {', '.join(f'{k} = %s' for k in sets)}
                        WHERE order_id = %s RETURNING *""", [*sets.values(), order_id])
        row = cur.fetchone()
        _audit(cur, "factory_order", order_id, f"status:{status}" if status else "edit", actor, before, row)
    return _row(row)


def approve_factory_order(order_id, actor):
    with cursor(commit=True) as cur:
        before = _get_order(cur, order_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed orders can be approved (this one is {before['status']})")
        cur.execute("""UPDATE hub.factory_orders SET status = 'Approved', approved_by = %s, approved_at = now(),
                       updated_by = %s, updated_at = now() WHERE order_id = %s RETURNING *""",
                    (actor, actor, order_id))
        row = cur.fetchone()
        _audit(cur, "factory_order", order_id, "approve", actor, before, row)
    return _row(row)


def reject_factory_order(order_id, actor, reason=None):
    with cursor(commit=True) as cur:
        before = _get_order(cur, order_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed orders can be rejected (this one is {before['status']})")
        notes = before["notes"] if not reason else f"{(before['notes'] or '').strip()} Rejected: {reason}".strip()
        cur.execute("""UPDATE hub.factory_orders SET status = 'Rejected', notes = %s, updated_by = %s,
                       updated_at = now() WHERE order_id = %s RETURNING *""", (notes, actor, order_id))
        row = cur.fetchone()
        _audit(cur, "factory_order", order_id, "reject", actor, before, row)
    return _row(row)


def delete_factory_order(order_id, actor):
    with cursor(commit=True) as cur:
        before = _get_order(cur, order_id)
        if before["status"] != "Proposed":
            raise StateError(f"Only Proposed orders can be deleted (this one is {before['status']})")
        cur.execute("DELETE FROM hub.factory_orders WHERE order_id = %s", (order_id,))
        _audit(cur, "factory_order", order_id, "delete", actor, before, None)
    return {"deleted": order_id}


# --- executive summary -------------------------------------------------------------
def executive(scenario="Baseline"):
    b, st = engine.base(), engine.state()
    p, pp = st.committed, st.with_proposals
    cost, asp = b.inv.unit_cost_gbp.values, b.inv.asp_gbp.values
    m = p.metrics
    inbound_units = float(p.inflow.sum() - _internal_inbound(b, st))
    inbound_value = float(((p.inflow.sum(axis=1)) * cost).sum() - _internal_inbound(b, st, value=True))
    kpi = b.kpi_weekly.sort_values("week")
    last4 = kpi[kpi.week >= kpi.week.max() - timedelta(weeks=3)]
    pending = list_movements(status="Proposed") + list_factory_orders(status="Proposed")
    inv = _inventory_frame()
    dcs = b.inv.dc_id.values

    pos = []
    for t in range(engine.H):
        units, value = p.on_hand[:, t], p.on_hand[:, t] * cost
        for dc in sorted(set(dcs)):
            mask = dcs == dc
            pos.append({"date": str(b.dates[t]), "dc_id": dc, "on_hand_units": round(float(units[mask].sum()), 0),
                        "on_hand_value_gbp": round(float(value[mask].sum()), 2)})
    lost_gbp = p.lost * asp[:, None]
    weeks = {}
    for t, d in enumerate(b.dates):
        wk = d - timedelta(days=d.weekday())
        for dc in sorted(set(dcs)):
            weeks.setdefault((wk, dc), 0.0)
            weeks[(wk, dc)] += float(lost_gbp[dcs == dc, t].sum())
    risk = []
    for dc in sorted(set(dcs)):
        mask = dcs == dc
        risk.append({"dc_id": dc, "dc_name": _dc_name(dc),
                     "lines_high_risk_d28": int((m.stockout_prob_d28.values[mask] >= 0.5).sum()),
                     "projected_lost_sales_gbp_90": round(float(m.projected_lost_sales_gbp_90.values[mask].sum()), 2),
                     "excess_value_gbp": round(float(m.excess_value_gbp.values[mask].sum()), 2),
                     "obsolete_value_gbp": round(float(m.obsolete_value_gbp.values[mask].sum()), 2),
                     "inventory_value_gbp": round(float((m.on_hand.values[mask] * cost[mask]).sum()), 2)})
    return {
        "as_of": str(b.as_of), "scenario": scenario,
        "kpis": {
            "inventory_value_gbp": round(float((m.on_hand.values * cost).sum()), 2),
            "inventory_units": int(m.on_hand.sum()),
            "inbound_committed_units": int(round(inbound_units)),
            "inbound_committed_value_gbp": round(inbound_value, 2),
            "projected_lost_sales_gbp_90": round(float(m.projected_lost_sales_gbp_90.sum()), 2),
            "projected_lost_sales_gbp_90_with_proposals":
                round(float(pp.metrics.projected_lost_sales_gbp_90.sum()), 2),
            "lines_high_risk_d28": int((m.stockout_prob_d28 >= 0.5).sum()),
            "excess_value_gbp": round(float(m.excess_value_gbp.sum()), 2),
            "obsolete_value_gbp": round(float(m.obsolete_value_gbp.sum()), 2),
            "pending_approvals": len(pending),
            "fill_rate_last_4w": round(float(last4.units_shipped.sum() / max(last4.units_ordered.sum(), 1)), 4),
            "otif_last_4w": round(float(last4.otif_rate.mean()), 4),
        },
        "fill_rate_weekly": [_row(r) for r in kpi[["week", "dc_id", "fill_rate", "otif_rate"]].to_dict("records")],
        "projected_position_by_dc": pos,
        "projected_lost_sales_weekly": [{"week": str(k[0]), "dc_id": k[1], "lost_sales_gbp": round(v, 2)}
                                        for k, v in sorted(weeks.items())],
        "risk_by_dc": risk,
        "top_risks": [_row(r) for r in inv.sort_values("projected_lost_sales_gbp_90", ascending=False)
                      .head(15).to_dict("records")],
        "top_recommendations": engine.recommend_movements(scenario)[:5],
        "pending": pending,
    }


def _internal_inbound(b, st, value=False):
    """Inbound from approved stock moves (internal transfers are not new supply)."""
    if not len(st.moves):
        return 0.0
    mv = st.moves[st.moves.status.isin(engine.COMMITTED_MOVE)]
    total = 0.0
    for r in mv.itertuples():
        j = b.key.get((r.sku, r.dest_dc_id))
        if j is not None and 1 <= max(1, b.day(r.eta)) <= engine.H:
            total += r.units * (b.inv.unit_cost_gbp.values[j] if value else 1)
    return total


def audit(entity=None, entity_id=None):
    sql, params = "SELECT * FROM hub.audit_log WHERE true", {}
    if entity:
        sql += " AND entity = %(entity)s"
        params["entity"] = entity
    if entity_id:
        sql += " AND entity_id = %(entity_id)s"
        params["entity_id"] = entity_id
    return [_row(r) for r in query(sql + " ORDER BY at DESC LIMIT 500", params)]
