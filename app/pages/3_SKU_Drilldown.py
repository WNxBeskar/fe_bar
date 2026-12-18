import pandas as pd
import streamlit as st

from lib.charts import forecast_chart, stock_chart
from lib.db import DC_NAMES, GOLD, SILVER, cached_query

st.title("SKU drilldown")

products = cached_query(f"""
    SELECT sku, product_name, category, subcategory, lifecycle_status
    FROM {SILVER}.dim_product WHERE __END_AT IS NULL ORDER BY category, product_name""")
c = st.columns([1, 1.2, 2.5])
dc = c[0].selectbox("DC", list(DC_NAMES), format_func=DC_NAMES.get)
cat = c[1].selectbox("Category", ["All"] + sorted(products.category.unique()))
pool = products if cat == "All" else products[products.category == cat]
sku = c[2].selectbox("Product", pool.sku, format_func=lambda s: f"{s} · {pool.set_index('sku').product_name[s]}")
p = dict(sku=sku, dc=dc)
params = tuple(p.items())

hist = cached_query(f"""
    SELECT date_trunc('week', order_date) AS week, SUM(units_ordered) AS units, SUM(units_shipped) AS shipped
    FROM {GOLD}.daily_demand_sku_dc WHERE sku = :sku AND dc_id = :dc
      AND order_date > (SELECT max(order_date) FROM {GOLD}.daily_demand_sku_dc) - INTERVAL 364 DAYS
    GROUP BY 1 ORDER BY 1""", params)
fc = cached_query(f"""
    SELECT date_trunc('week', forecast_date) AS week, SUM(forecast_units) AS forecast, SUM(forecast_p90) AS p90
    FROM {GOLD}.demand_forecast WHERE sku = :sku AND dc_id = :dc GROUP BY 1 ORDER BY 1""", params)
inv = cached_query(f"""
    SELECT snapshot_date, qty_on_hand, qty_on_order FROM {SILVER}.fct_inventory_daily
    WHERE sku = :sku AND dc_id = :dc
      AND snapshot_date > (SELECT max(snapshot_date) FROM {SILVER}.fct_inventory_daily) - INTERVAL 182 DAYS
    ORDER BY 1""", params)
rec_df = cached_query(f"SELECT * FROM {GOLD}.reorder_recommendations WHERE sku = :sku AND dc_id = :dc", params)
rec = rec_df.iloc[0].to_dict() if len(rec_df) else None

info = products.set_index("sku").loc[sku]
st.subheader(info.product_name)
st.caption(f"{info.category} · {info.subcategory} · lifecycle: {info.lifecycle_status}")

if rec:
    k = st.columns(6)
    k[0].metric("Priority", rec["priority"])
    k[1].metric("Inventory position", f"{rec['inventory_position']:,}")
    k[2].metric("Reorder point", f"{rec['reorder_point']:,}")
    k[3].metric("Days of supply", "–" if pd.isna(rec["days_of_supply"]) else f"{rec['days_of_supply']:.0f}")
    k[4].metric("Recommended qty", f"{rec['recommended_qty']:,}")
    k[5].metric("Lead time", f"{rec['lead_time_days']:.0f} ± {rec['lead_time_sd_days']:.0f} d")
else:
    st.info("No reorder recommendation for this SKU at this DC (limited edition, last chance, discontinued or not stocked).")

st.plotly_chart(forecast_chart(hist, fc, f"Weekly demand at {DC_NAMES[dc]}: last 52 weeks + 90-day forecast"),
                use_container_width=True)
st.plotly_chart(stock_chart(inv, rec, "Stock vs reorder point (last 26 weeks)"), use_container_width=True)

left, right = st.columns(2)
with left:
    st.markdown("**Price history (SCD Type 2)**")
    st.dataframe(cached_query(f"""
        SELECT __START_AT AS valid_from, __END_AT AS valid_to, gbp_list_price, unit_cost_gbp, lifecycle_status
        FROM {SILVER}.dim_product WHERE sku = :sku ORDER BY __START_AT""", (("sku", sku),)),
        hide_index=True, use_container_width=True)
with right:
    st.markdown("**Supplier lead time into this DC**")
    st.dataframe(cached_query(f"""
        SELECT s.supplier_name, s.category, s.po_count, s.quoted_lead_time_days AS quoted_days,
               s.lead_time_mean_days AS actual_mean_days, s.lead_time_sd_days AS sd_days,
               s.lead_time_p90_days AS p90_days, s.on_time_receipt_rate
        FROM {GOLD}.supplier_lead_time_stats s
        JOIN {SILVER}.dim_product p ON p.supplier_id = s.supplier_id AND p.category = s.category AND p.__END_AT IS NULL
        WHERE p.sku = :sku AND s.dc_id = :dc""", params), hide_index=True, use_container_width=True)

with st.expander("Table view: weekly demand and forecast"):
    st.dataframe(pd.concat([hist.assign(kind="actual"), fc.assign(kind="forecast")]), hide_index=True,
                 use_container_width=True)
