import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from lib.charts import base_layout
from lib.db import CATALOG, DC_NAMES, GOLD, SILVER, cached_query

SEMANTIC = f"{CATALOG}.gold_semantic"
TARGET_COVER_WEEKS = 8

st.title("Stock move planner")
st.caption("What-if: move stock between DCs. Compares every transport mode on the lane with freight, handling, "
           "insurance and tariff impact (destination duty less drawback) under the chosen tariff scenario, against "
           "the lost sales the move avoids. Logistics and tariff rates are simulated and illustrative, not customs "
           "advice.")

products = cached_query(f"""
    SELECT sku, product_name, case_pack, unit_cost_gbp FROM {SILVER}.dim_product
    WHERE __END_AT IS NULL ORDER BY product_name""")
scenarios = cached_query(f"SELECT DISTINCT scenario FROM {GOLD}.stock_move_cost_matrix ORDER BY 1").scenario.tolist()
dc_full = cached_query(f"SELECT dc_id, dc_name FROM {SILVER}.dim_dc").set_index("dc_id").dc_name.to_dict()
prod = products.set_index("sku")

f = st.columns([2.6, 1, 1, 1.4])
sku = f[0].selectbox("SKU - product", products.sku, format_func=lambda s: f"{s} - {prod.product_name[s]}")
origin = f[1].selectbox("From DC", list(DC_NAMES), index=list(DC_NAMES).index("DC-SYD"), format_func=DC_NAMES.get)
dest_opts = [d for d in DC_NAMES if d != origin]
dest = f[2].selectbox("To DC", dest_opts, index=dest_opts.index("DC-NOT") if "DC-NOT" in dest_opts else 0,
                      format_func=DC_NAMES.get)
scenario = f[3].selectbox("Tariff scenario", scenarios,
                          index=scenarios.index("Baseline") if "Baseline" in scenarios else 0)

p = dict(sku=sku, origin=origin, dest=dest, origin_name=dc_full[origin], dest_name=dc_full[dest])
case_pack = int(prod.case_pack[sku])

inv = cached_query(f"""
    SELECT DC, MEASURE(`Avg On Hand Units`) AS on_hand, MEASURE(`Weekly Burn Rate Units`) AS burn,
           MEASURE(`Weeks of Supply`) AS wos
    FROM {SEMANTIC}.inventory_health
    WHERE `Is Latest Snapshot` AND SKU = :sku AND DC IN (:origin_name, :dest_name) GROUP BY ALL""",
    tuple(p.items())).set_index("DC")
risk = cached_query(f"""
    SELECT MEASURE(`Avg Stockout Probability`) AS stockout_prob, MEASURE(`Expected Lost Sales GBP`) AS exp_lost_sales,
           MEASURE(`Forward Weeks of Supply`) AS fwd_wos
    FROM {SEMANTIC}.stockout_risk WHERE SKU = :sku AND DC = :dest_name""", (("sku", sku), ("dest_name", p["dest_name"])))
rec = cached_query(f"""
    SELECT as_of_date, projected_stockout_date FROM {GOLD}.reorder_recommendations
    WHERE sku = :sku AND dc_id = :dest""", (("sku", sku), ("dest", dest)))
asp = cached_query(f"""
    SELECT revenue_365d_gbp / NULLIF(units_365d, 0) AS asp_gbp FROM {GOLD}.abc_xyz_classification
    WHERE sku = :sku AND dc_id = :dest""", (("sku", sku), ("dest", dest)))
matrix = cached_query(f"""
    SELECT scenario, mode, transit_days_mean, freight_per_unit_gbp, handling_per_unit_gbp, insurance_per_unit_gbp,
           dest_duty_per_unit_gbp, drawback_per_unit_gbp, net_duty_per_unit_gbp, fixed_cost_per_move_total_gbp,
           min_charge_gbp, unit_cost_gbp, co2_kg_per_unit, duty_basis
    FROM {GOLD}.stock_move_cost_matrix WHERE sku = :sku AND origin_dc_id = :origin AND dest_dc_id = :dest
    ORDER BY scenario, mode""", (("sku", sku), ("origin", origin), ("dest", dest)))


def stock(dc_id):
    name = dc_full[dc_id]
    if name not in inv.index:
        return 0.0, 0.0, None
    r = inv.loc[name]
    return float(r.on_hand or 0), float(r.burn or 0), (None if pd.isna(r.wos) else float(r.wos))


o_hand, o_burn, o_wos = stock(origin)
d_hand, d_burn, d_wos = stock(dest)
surplus = o_hand - TARGET_COVER_WEEKS * o_burn
shortfall = TARGET_COVER_WEEKS * d_burn - d_hand
suggested = max(0, math.floor(min(surplus, shortfall) / case_pack) * case_pack) if surplus > 0 and shortfall > 0 else 0

stockout_prob = float(risk.stockout_prob.iloc[0]) if len(risk) and pd.notna(risk.stockout_prob.iloc[0]) else None
exp_lost = float(risk.exp_lost_sales.iloc[0]) if len(risk) and pd.notna(risk.exp_lost_sales.iloc[0]) else 0.0
as_of = pd.to_datetime(rec.as_of_date.iloc[0]) if len(rec) else None
stockout_date = pd.to_datetime(rec.projected_stockout_date.iloc[0]) if len(rec) and pd.notna(
    rec.projected_stockout_date.iloc[0]) else None
asp_gbp = float(asp.asp_gbp.iloc[0]) if len(asp) and pd.notna(asp.asp_gbp.iloc[0]) else float(prod.unit_cost_gbp[sku]) * 2

st.subheader("Stock position (latest snapshot)")
c = st.columns(2)
for col, dc_id, hand, burn, wos, label in ((c[0], origin, o_hand, o_burn, o_wos, "From"),
                                           (c[1], dest, d_hand, d_burn, d_wos, "To")):
    with col:
        st.markdown(f"**{label}: {DC_NAMES[dc_id]}**")
        k = st.columns(3)
        k[0].metric("On hand", f"{hand:,.0f}")
        k[1].metric("Weekly burn", f"{burn:,.1f}")
        k[2].metric("Weeks of supply", "–" if wos is None else f"{wos:,.1f}")
k = st.columns(4)
k[0].metric(f"Stockout probability at {DC_NAMES[dest]}", "–" if stockout_prob is None else f"{stockout_prob:.0%}",
            help="Chance lead-time demand exceeds on hand + on order if no further order is placed")
k[1].metric("Expected lost sales (no action)", f"£{exp_lost:,.0f}")
k[2].metric("Projected stockout", "–" if stockout_date is None else f"{stockout_date:%d %b %Y}")
k[3].metric(f"Suggested move (to {TARGET_COVER_WEEKS} wks cover)", f"{suggested:,}",
            help=f"min(origin units above {TARGET_COVER_WEEKS} weeks of cover, destination shortfall to "
                 f"{TARGET_COVER_WEEKS} weeks), rounded down to case pack ({case_pack})")

units = st.number_input("Units to move", min_value=0, value=int(suggested), step=case_pack,
                        help=f"Case pack {case_pack}; origin has {o_hand:,.0f} on hand")
if units > o_hand:
    st.warning(f"{units:,} units exceeds the {o_hand:,.0f} on hand at {DC_NAMES[origin]}.")
if units % case_pack:
    st.warning(f"{units:,} is not a multiple of the case pack ({case_pack}).")


def cost_options(df, n):
    out = df.copy()
    out["freight_gbp"] = n * out.freight_per_unit_gbp
    out["freight_and_fixed_gbp"] = (out.freight_gbp + out.fixed_cost_per_move_total_gbp).clip(lower=out.min_charge_gbp)
    out["handling_gbp"] = n * out.handling_per_unit_gbp
    out["insurance_gbp"] = n * out.insurance_per_unit_gbp
    out["dest_duty_gbp"] = n * out.dest_duty_per_unit_gbp
    out["drawback_gbp"] = n * out.drawback_per_unit_gbp
    out["net_duty_gbp"] = n * out.net_duty_per_unit_gbp
    out["total_cost_gbp"] = out.freight_and_fixed_gbp + out.handling_gbp + out.insurance_gbp + out.net_duty_gbp
    out["cost_per_unit_gbp"] = out.total_cost_gbp / n if n else float("nan")
    out["landed_uplift_pct"] = out.cost_per_unit_gbp / out.unit_cost_gbp
    out["co2_kg"] = n * out.co2_kg_per_unit
    out["arrives"] = (as_of + pd.to_timedelta(out.transit_days_mean, unit="D")) if as_of is not None else pd.NaT
    out["before_stockout"] = (out.arrives <= stockout_date) if stockout_date is not None else True
    return out


def best_option(opts):
    timely = opts[opts.before_stockout]
    return (timely if len(timely) else opts).sort_values("total_cost_gbp").iloc[0] if len(opts) else None


if matrix.empty:
    st.info("No rate card for this SKU on this lane.")
    st.stop()

opts = cost_options(matrix[matrix.scenario == scenario], units)
best = best_option(opts)

st.subheader("Move options")
if stockout_date is not None and not opts.before_stockout.any():
    st.caption(f"No mode arrives before the projected stockout on {stockout_date:%d %b}; the cheapest overall is "
               "highlighted (the move shortens the stockout rather than preventing it).")
show = opts.assign(
    choice=["★ best" if m == best["mode"] else "" for m in opts["mode"]],
    arrives=opts.arrives.dt.date if as_of is not None else None,
)[["choice", "mode", "transit_days_mean", "arrives", "before_stockout", "freight_and_fixed_gbp", "handling_gbp",
   "insurance_gbp", "dest_duty_gbp", "drawback_gbp", "net_duty_gbp", "total_cost_gbp", "cost_per_unit_gbp",
   "landed_uplift_pct", "co2_kg", "duty_basis"]].sort_values("total_cost_gbp")
money = st.column_config.NumberColumn(format="£%.0f")
st.dataframe(
    show.style.apply(lambda r: ["font-weight: 600" if r.choice else "" for _ in r], axis=1),
    hide_index=True, use_container_width=True,
    column_config={
        "choice": "", "mode": "Mode", "transit_days_mean": st.column_config.NumberColumn("Transit days", format="%.0f"),
        "arrives": "Arrives", "before_stockout": "Before stockout",
        "freight_and_fixed_gbp": st.column_config.NumberColumn("Freight + fixed £", format="£%.0f",
                                                               help="Per-kg freight + fixed charge and customs "
                                                                    "fee per move, at least the minimum charge"),
        "handling_gbp": money, "insurance_gbp": money,
        "dest_duty_gbp": st.column_config.NumberColumn("Destination duty £", format="£%.0f"),
        "drawback_gbp": st.column_config.NumberColumn("Drawback £", format="£%.0f",
                                                      help="Duty paid entering the origin, recovered on re-export"),
        "net_duty_gbp": st.column_config.NumberColumn("Net tariff impact £", format="£%.0f"),
        "total_cost_gbp": st.column_config.NumberColumn("Total cost £", format="£%.0f"),
        "cost_per_unit_gbp": st.column_config.NumberColumn("Cost / unit £", format="£%.2f"),
        "landed_uplift_pct": st.column_config.NumberColumn("Uplift vs unit cost", format="percent"),
        "co2_kg": st.column_config.NumberColumn("CO2 kg", format="%.0f"), "duty_basis": "Duty basis",
    })

st.subheader("Decision")
avoided = min(exp_lost, units * asp_gbp)
net = avoided - float(best.total_cost_gbp)
d = st.columns(4)
d[0].metric("Best option", f"{best['mode']} · {best.transit_days_mean:.0f} days")
d[1].metric("Total move cost", f"£{best.total_cost_gbp:,.0f}")
d[2].metric("Lost sales avoided", f"£{avoided:,.0f}",
            help=f"Expected lost sales at {DC_NAMES[dest]}, capped at units moved x ASP (£{asp_gbp:,.2f})")
d[3].metric("Net benefit", f"£{net:,.0f}", delta="move" if net > 0 else "don't move",
            delta_color="normal" if net > 0 else "inverse")

sens = pd.DataFrame([dict(scenario=s, **best_option(cost_options(g, units))[["mode", "total_cost_gbp",
                                                                               "net_duty_gbp"]].to_dict())
                     for s, g in matrix.groupby("scenario")])
fig = go.Figure(go.Bar(
    x=sens.total_cost_gbp, y=sens.scenario, orientation="h",
    marker_color=["#2a78d6" if s == scenario else "#8a8984" for s in sens.scenario],
    text=[f"£{v:,.0f} ({m})" for v, m in zip(sens.total_cost_gbp, sens["mode"])], textposition="outside",
    customdata=sens.net_duty_gbp,
    hovertemplate="%{y}: £%{x:,.0f} total, £%{customdata:,.0f} net tariff<extra></extra>"))
base_layout(fig, f"Tariff sensitivity: best-mode cost for {units:,} units", None, height=260)
fig.update_xaxes(tickprefix="£", tickformat=",.0f", showgrid=True, gridcolor="rgba(128,128,128,0.18)")
fig.update_yaxes(title=None, gridcolor="rgba(0,0,0,0)")
st.plotly_chart(fig, use_container_width=True)
