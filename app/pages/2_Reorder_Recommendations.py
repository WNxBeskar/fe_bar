import uuid

import streamlit as st

from lib.db import DC_NAMES, PRIORITY_ICON
from lib.lakebase import pg_execute, pg_query

st.title("Reorder recommendations")
if msg := st.session_state.pop("flash", None):
    st.success(msg)
st.caption("Safety stock = z·√(LT·σd² + d²·σLT²) · Reorder point = d·LT + SS · Order qty = max(EOQ, order-up-to − position), "
           "rounded up to case pack. Service level by ABC class: A 98% · B 95% · C 90%.")

opts = pg_query("SELECT DISTINCT category FROM lakebase.reorder_recommendations ORDER BY 1")
f = st.columns([1.2, 1.6, 0.8, 1.4, 0.9])
dcs = f[0].multiselect("DC", list(DC_NAMES), default=list(DC_NAMES), format_func=DC_NAMES.get)
cats = f[1].multiselect("Category", opts.category.tolist(), placeholder="All categories")
abc = f[2].multiselect("ABC", ["A", "B", "C"], placeholder="All")
prio = f[3].multiselect("Priority", ["Critical", "High", "Medium", "Low"], default=["Critical", "High", "Medium"])
flagged = f[4].toggle("Reorder flag only", value=True)

# Served from Lakebase: recommendations are synced from gold.reorder_recommendations, decisions are OLTP rows
recs = pg_query("""
    WITH last_decision AS (
      SELECT DISTINCT ON (recommendation_id) * FROM app.reorder_approvals
      ORDER BY recommendation_id, decided_at DESC
    )
    SELECT r.recommendation_id, r.as_of_date, r.priority, r.dc_id, r.sku, r.product_name, r.category, r.abc_xyz,
           r.qty_on_hand, r.qty_open_po, r.inventory_position, r.safety_stock, r.reorder_point,
           r.forecast_daily_demand, r.days_of_supply, r.projected_stockout_date, r.lead_time_days,
           r.recommended_qty, r.case_pack, r.unit_cost_gbp,
           r.recommended_qty * r.unit_cost_gbp AS order_value_gbp,
           coalesce(d.decision, 'Pending') AS status, d.approved_qty AS decided_qty, d.planner AS decided_by
    FROM lakebase.reorder_recommendations r
    LEFT JOIN last_decision d USING (recommendation_id)
    ORDER BY CASE r.priority WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END,
             r.projected_stockout_date NULLS LAST, order_value_gbp DESC""")

view = recs[recs.dc_id.isin(dcs)]
if cats:
    view = view[view.category.isin(cats)]
if abc:
    view = view[view.abc_xyz.str[0].isin(abc)]
if prio:
    view = view[view.priority.isin(prio)]
if flagged:
    view = view[view.recommended_qty > 0]

st.caption(f"Served from Lakebase Postgres in {recs.attrs['latency_ms']:.0f} ms")
m = st.columns(4)
m[0].metric("Lines", f"{len(view):,}")
m[1].metric("Units recommended", f"{int(view.recommended_qty.sum()):,}")
m[2].metric("Order value (cost)", f"£{view.order_value_gbp.sum():,.0f}")
m[3].metric("Awaiting decision", f"{int((view.status == 'Pending').sum()):,}")

edit = view.assign(
    dc=view.dc_id.map(DC_NAMES), priority=view.priority.map(PRIORITY_ICON),
    approved_qty=view.decided_qty.fillna(view.recommended_qty).astype(int),
    decision=view.status, comment="",
)
cols = ["priority", "dc", "sku", "product_name", "abc_xyz", "qty_on_hand", "qty_open_po", "reorder_point",
        "safety_stock", "days_of_supply", "projected_stockout_date", "lead_time_days", "recommended_qty",
        "order_value_gbp", "approved_qty", "decision", "comment", "decided_by"]
edited = st.data_editor(
    edit[cols], hide_index=True, use_container_width=True, height=520,
    disabled=[c for c in cols if c not in ("approved_qty", "decision", "comment")],
    column_config={
        "priority": "Priority", "dc": "DC", "sku": "SKU", "product_name": st.column_config.TextColumn("Product", width="large"),
        "abc_xyz": "Class", "qty_on_hand": "On hand", "qty_open_po": "On order", "reorder_point": "ROP",
        "safety_stock": "Safety stock", "days_of_supply": st.column_config.NumberColumn("Days of supply", format="%.1f"),
        "projected_stockout_date": "Stockout (no inbound)", "lead_time_days": "LT days",
        "recommended_qty": "Rec. qty", "order_value_gbp": st.column_config.NumberColumn("Value £", format="£%.0f"),
        "approved_qty": st.column_config.NumberColumn("Approve qty", min_value=0, step=1),
        "decision": st.column_config.SelectboxColumn("Decision", options=["Pending", "Approved", "Rejected"]),
        "comment": "Comment", "decided_by": "Decided by",
    },
    key="reorder_editor",
)

changed = edited[(edited.decision != edit.decision.values) | (edited.approved_qty != edit.approved_qty.values)
                 | (edited.comment != "")]
changed = changed[changed.decision != "Pending"]
planner = st.context.headers.get("X-Forwarded-Email", "unknown planner")

if st.button(f"Submit {len(changed)} decision(s)", type="primary", disabled=changed.empty):
    src = view.set_index(edit.index)
    for idx, row in changed.iterrows():
        rec = src.loc[idx]
        if row.decision == "Approved" and row.approved_qty % rec.case_pack:
            st.warning(f"{rec.sku} @ {DC_NAMES[rec.dc_id]}: {row.approved_qty} is not a multiple of case pack "
                       f"{rec.case_pack}; saved anyway.")
        pg_execute("""
            INSERT INTO app.reorder_approvals (approval_id, recommendation_id, sku, dc_id, as_of_date,
                                               recommended_qty, approved_qty, decision, planner, comment)
            VALUES (%(approval_id)s, %(recommendation_id)s, %(sku)s, %(dc_id)s, %(as_of_date)s, %(recommended_qty)s,
                    %(approved_qty)s, %(decision)s, %(planner)s, %(comment)s)
            ON CONFLICT (approval_id) DO NOTHING""",
            dict(approval_id=uuid.uuid4().hex, recommendation_id=rec.recommendation_id, sku=rec.sku, dc_id=rec.dc_id,
                 as_of_date=str(rec.as_of_date), recommended_qty=int(rec.recommended_qty),
                 approved_qty=int(row.approved_qty) if row.decision == "Approved" else 0,
                 decision=row.decision, planner=planner, comment=row.comment or None))
    st.session_state["flash"] = f"Saved {len(changed)} decision(s) to Lakebase (app.reorder_approvals)"
    st.rerun()
