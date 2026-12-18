import streamlit as st

from lib.charts import lines_by_dc
from lib.db import DC_NAMES, GOLD, cached_query, with_dc_name

st.title("Network overview")

RANGES = {"Last 13 weeks": 91, "Last 26 weeks": 182, "Last 52 weeks": 364, "All (2 years)": 731}
c1, c2 = st.columns([1, 2])
period = c1.selectbox("Period", list(RANGES), index=1)
dcs = c2.multiselect("Distribution centres", list(DC_NAMES), default=list(DC_NAMES), format_func=DC_NAMES.get)
days = RANGES[period]
if not dcs:
    st.info("Select at least one distribution centre.")
    st.stop()
dc_list = ", ".join(f"'{d}'" for d in dcs)  # values come from the fixed DC_NAMES whitelist

weekly = with_dc_name(cached_query(f"""
    SELECT date_trunc('week', date) AS week, dc_id,
           SUM(units_ordered) AS units_ordered, SUM(units_shipped) AS units_shipped,
           SUM(units_shipped) / SUM(units_ordered) AS fill_rate,
           AVG(otif_rate) AS otif_rate, SUM(revenue_gbp) AS revenue_gbp
    FROM {GOLD}.kpi_service_daily
    WHERE date > (SELECT max(date) FROM {GOLD}.kpi_service_daily) - INTERVAL {days} DAYS
      AND dc_id IN ({dc_list})
    GROUP BY ALL ORDER BY week"""))

latest = cached_query(f"""
    SELECT SUM(skus_out_of_stock) AS oos, SUM(skus_stocked) AS stocked, SUM(inventory_value_gbp) AS inv_value,
           max(date) AS as_of
    FROM {GOLD}.kpi_service_daily
    WHERE date = (SELECT max(date) FROM {GOLD}.kpi_service_daily) AND dc_id IN ({dc_list})""").iloc[0]

recs = cached_query(f"""
    SELECT priority, COUNT(*) AS n, SUM(recommended_qty * unit_cost_gbp) AS value
    FROM {GOLD}.reorder_recommendations WHERE reorder_flag AND dc_id IN ({dc_list}) GROUP BY priority""")

tot_o, tot_s = weekly.units_ordered.sum(), weekly.units_shipped.sum()
k = st.columns(5)
k[0].metric("Unit fill rate", f"{tot_s / tot_o:.1%}" if tot_o else "–")
k[1].metric("OTIF (avg daily)", f"{weekly.otif_rate.mean():.1%}" if len(weekly) else "–")
k[2].metric("Revenue (trade + direct)", f"£{weekly.revenue_gbp.sum() / 1e6:,.2f}m")
k[3].metric("SKU-DCs out of stock", f"{int(latest.oos):,}", help=f"of {int(latest.stocked):,} stocked, as of {latest.as_of}")
k[4].metric("Inventory value (cost)", f"£{latest.inv_value / 1e6:,.2f}m")

crit = recs.set_index("priority").reindex(["Critical", "High", "Medium"]).fillna(0)
st.caption(f"Data as of {latest.as_of}. Open reorder recommendations: "
           f"🔴 Critical {int(crit.n['Critical'])} · 🟠 High {int(crit.n['High'])} · 🟡 Medium {int(crit.n['Medium'])} "
           f"— total £{crit.value.sum():,.0f} at cost")

left, right = st.columns(2)
with left:
    st.plotly_chart(lines_by_dc(weekly, "week", "fill_rate", "Weekly unit fill rate", "Fill rate", ".0%", ".1%"),
                    use_container_width=True)
with right:
    st.plotly_chart(lines_by_dc(weekly, "week", "units_ordered", "Weekly units ordered", "Units"),
                    use_container_width=True)

st.plotly_chart(lines_by_dc(weekly, "week", "otif_rate", "Weekly OTIF (on time, in full)", "OTIF", ".0%", ".1%"),
                use_container_width=True)

with st.expander("Table view"):
    st.dataframe(weekly.drop(columns="dc_id"), use_container_width=True, hide_index=True,
                 column_config={"fill_rate": st.column_config.NumberColumn(format="percent"),
                                "otif_rate": st.column_config.NumberColumn(format="percent"),
                                "revenue_gbp": st.column_config.NumberColumn("Revenue £", format="£%.0f")})
