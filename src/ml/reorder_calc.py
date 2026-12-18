"""Safety stock / reorder point / EOQ per SKU x DC -> gold.reorder_recommendations.

  z      service-level factor by ABC class (A 98%, B 95%, C 90%)
  d      expected daily demand over the lead time (from gold.demand_forecast)
  sd_d   daily demand std dev over the trailing 91 days
  LT     mean / std dev of actual supplier lead time (gold.supplier_lead_time_stats)

  SS  = z * sqrt(LT * sd_d^2 + d^2 * sd_LT^2)
  ROP = d * LT + SS
  EOQ = sqrt(2 * D_annual * order_cost / (holding_rate * unit_cost))
"""

import argparse

from pyspark.sql import SparkSession

HOLDING_RATE = 0.25  # annual holding cost as a share of unit cost
REVIEW_DAYS = 7      # weekly replenishment run


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    c = p.parse_args().catalog
    spark = SparkSession.builder.getOrCreate()

    spark.sql(f"""
    CREATE OR REPLACE TABLE {c}.gold.reorder_recommendations
    COMMENT 'Reorder recommendations per SKU x DC: safety stock, reorder point, EOQ and recommended order quantity. Excludes limited editions and Last Chance / Discontinued / Sold Out lines.'
    AS
    WITH prod AS (
      SELECT sku, supplier_id, case_pack, unit_cost_gbp, is_limited_edition
      FROM {c}.silver.dim_product WHERE __END_AT IS NULL
    ),
    lt_cat AS (
      SELECT supplier_id, dc_id, category, lead_time_mean_days AS lt_mean, lead_time_sd_days AS lt_sd
      FROM {c}.gold.supplier_lead_time_stats WHERE po_count >= 5
    ),
    lt_sup AS (
      SELECT supplier_id, dc_id, AVG(lead_time_mean_days) AS lt_mean, AVG(lead_time_sd_days) AS lt_sd
      FROM {c}.gold.supplier_lead_time_stats GROUP BY supplier_id, dc_id
    ),
    hist AS (
      SELECT sku, dc_id,
             SQRT(GREATEST(0, SUM(units_ordered * units_ordered) / 91 - POW(SUM(units_ordered) / 91, 2))) AS sd_daily
      FROM {c}.gold.daily_demand_sku_dc
      WHERE order_date > (SELECT DATE_SUB(MAX(order_date), 91) FROM {c}.gold.daily_demand_sku_dc)
      GROUP BY sku, dc_id
    ),
    base AS (
      SELECT ip.snapshot_date, ip.sku, ip.dc_id, ip.product_name, ip.category, ip.subcategory,
             ip.qty_on_hand, ip.qty_open_po, ip.inventory_position, ip.next_po_promised_date,
             p.supplier_id, p.case_pack, p.unit_cost_gbp, s.order_cost_gbp,
             COALESCE(a.abc_class, 'C') AS abc_class, COALESCE(a.xyz_class, 'Z') AS xyz_class,
             COALESCE(lc.lt_mean, ls.lt_mean, s.quoted_lead_time_days + d.transit_days_from_nottingham) AS lt_mean,
             COALESCE(lc.lt_sd, ls.lt_sd, s.lead_time_sd_days) AS lt_sd,
             COALESCE(h.sd_daily, 0) AS sd_daily
      FROM {c}.gold.inventory_position ip
      JOIN prod p USING (sku)
      JOIN {c}.silver.dim_supplier s ON s.supplier_id = p.supplier_id
      JOIN {c}.silver.dim_dc d ON d.dc_id = ip.dc_id
      LEFT JOIN {c}.gold.abc_xyz_classification a ON a.sku = ip.sku AND a.dc_id = ip.dc_id
      LEFT JOIN lt_cat lc ON lc.supplier_id = p.supplier_id AND lc.dc_id = ip.dc_id AND lc.category = ip.category
      LEFT JOIN lt_sup ls ON ls.supplier_id = p.supplier_id AND ls.dc_id = ip.dc_id
      LEFT JOIN hist h ON h.sku = ip.sku AND h.dc_id = ip.dc_id
      WHERE NOT p.is_limited_edition
        AND ip.lifecycle_status NOT IN ('Last Chance to Buy', 'Discontinued', 'Sold Out')
    ),
    fc AS (
      SELECT f.sku, f.dc_id, f.forecast_date, f.horizon_days, f.forecast_units,
             SUM(f.forecast_units) OVER (PARTITION BY f.sku, f.dc_id ORDER BY f.forecast_date) AS cum_units
      FROM {c}.gold.demand_forecast f
    ),
    fc_agg AS (
      SELECT b.sku, b.dc_id,
             AVG(CASE WHEN fc.horizon_days <= CEIL(b.lt_mean) THEN fc.forecast_units END) AS d_lt,
             AVG(fc.forecast_units) AS d_90,
             MIN(CASE WHEN fc.cum_units > b.qty_on_hand THEN fc.forecast_date END) AS projected_stockout_date
      FROM base b JOIN fc ON fc.sku = b.sku AND fc.dc_id = b.dc_id
      GROUP BY b.sku, b.dc_id
    ),
    calc AS (
      SELECT b.*, fa.d_lt, fa.d_90, fa.projected_stockout_date,
             CASE b.abc_class WHEN 'A' THEN 0.98 WHEN 'B' THEN 0.95 ELSE 0.90 END AS service_level,
             CASE b.abc_class WHEN 'A' THEN 2.054 WHEN 'B' THEN 1.645 ELSE 1.282 END AS z
      FROM base b JOIN fc_agg fa ON fa.sku = b.sku AND fa.dc_id = b.dc_id
    ),
    policy AS (
      SELECT *,
             z * SQRT(lt_mean * sd_daily * sd_daily + d_lt * d_lt * lt_sd * lt_sd) AS safety_stock,
             SQRT(2 * d_90 * 365 * order_cost_gbp / NULLIF({HOLDING_RATE} * unit_cost_gbp, 0)) AS eoq
      FROM calc
    ),
    rec AS (
      SELECT *,
             d_lt * lt_mean + safety_stock AS reorder_point,
             (inventory_position <= d_lt * lt_mean + safety_stock) AND d_lt > 0 AS reorder_flag
      FROM policy
    )
    SELECT
      CONCAT(sku, '|', dc_id, '|', CAST(snapshot_date AS STRING)) AS recommendation_id,
      snapshot_date AS as_of_date, sku, dc_id, product_name, category, subcategory, supplier_id,
      abc_class, xyz_class, CONCAT(abc_class, xyz_class) AS abc_xyz, service_level,
      qty_on_hand, qty_open_po, inventory_position, next_po_promised_date,
      ROUND(d_lt, 3) AS forecast_daily_demand, ROUND(sd_daily, 3) AS demand_sd_daily,
      ROUND(lt_mean, 1) AS lead_time_days, ROUND(lt_sd, 1) AS lead_time_sd_days,
      CAST(CEIL(safety_stock) AS INT) AS safety_stock,
      CAST(CEIL(reorder_point) AS INT) AS reorder_point,
      CAST(CEIL(eoq / case_pack) * case_pack AS INT) AS eoq,
      case_pack, reorder_flag,
      CASE WHEN reorder_flag THEN CAST(CEIL(GREATEST(eoq, reorder_point + d_90 * {REVIEW_DAYS} - inventory_position)
                                           / case_pack) * case_pack AS INT)
           ELSE 0 END AS recommended_qty,
      ROUND(inventory_position / NULLIF(d_90, 0), 1) AS days_of_supply,
      projected_stockout_date,
      DATE_ADD(snapshot_date, CAST(ROUND(lt_mean) AS INT)) AS expected_arrival_if_ordered,
      CASE
        WHEN reorder_flag AND projected_stockout_date <= DATE_ADD(snapshot_date, CAST(ROUND(lt_mean) AS INT))
             AND abc_class = 'A' THEN 'Critical'
        WHEN reorder_flag AND projected_stockout_date <= DATE_ADD(snapshot_date, CAST(ROUND(lt_mean) AS INT)) THEN 'High'
        WHEN reorder_flag THEN 'Medium'
        ELSE 'Low'
      END AS priority,
      unit_cost_gbp,
      current_timestamp() AS calculated_at
    FROM rec
    """)

    summary = spark.sql(f"""
      SELECT priority, COUNT(*) AS lines, SUM(recommended_qty) AS units,
             ROUND(SUM(recommended_qty * unit_cost_gbp)) AS value_gbp
      FROM {c}.gold.reorder_recommendations GROUP BY priority ORDER BY priority""")
    summary.show()


if __name__ == "__main__":
    main()
