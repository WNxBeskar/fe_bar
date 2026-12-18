"""Build the `serving` schema: plain Delta tables shaped for operational serving, synced into Lakebase
(Postgres schema `lakebase`) for the supply chain hub and the reorder planner app.

Each table has a primary key for the synced table. Rebuilt by the daily job after reorder_calc, then the Lakebase
synced tables are refreshed (snapshot).

  products              current product attributes, HS code, game system / faction
  dcs                   distribution centres with customs territory
  inventory_position    latest on hand, on order and cost per SKU x DC, with ASP and ABC/XYZ
  sku_dc_params         replenishment parameters per SKU x DC (safety stock, reorder point, lead time, service level)
  demand_forecast       90-day daily forecast (mean, P90) per SKU x DC
  open_purchase_orders  open factory orders with promised dates (inbound supply that projections must respect)
  stock_move_costs      move cost per unit by SKU x lane x mode x tariff scenario
  suppliers             suppliers with quoted and actual lead times
  reorder_recommendations  replenishment recommendations (the reorder planner app)
  kpi_weekly            weekly net sales, fill rate and OTIF by DC, last 52 weeks
"""

import argparse

TABLES = {
    "products": ("sku", """
        SELECT p.sku, p.product_name, p.game_system, p.product_type, p.faction_name, p.faction_abbrev,
               p.grand_alliance, p.supplier_id, p.case_pack, p.is_limited_edition, p.lifecycle_status,
               p.launch_date, p.gbp_list_price, p.unit_cost_gbp, d.weight_kg, h.hs_code
        FROM {c}.gold_semantic.dim_product p
        JOIN {c}.silver.dim_product d ON d.sku = p.sku AND d.__END_AT IS NULL
        LEFT JOIN {c}.silver.dim_hs_classification h ON h.category = p.game_system"""),
    "dcs": ("dc_id", """
        SELECT dc_id, dc_name, country, CASE country WHEN 'NL' THEN 'EU' ELSE country END AS customs_territory,
               region, currency FROM {c}.silver.dim_dc"""),
    "inventory_position": ("sku, dc_id", """
        SELECT ip.sku, ip.dc_id, ip.snapshot_date, ip.product_name, ip.category AS game_system, ip.lifecycle_status,
               ip.is_limited_edition, ip.qty_on_hand, ip.qty_open_po, ip.inventory_position, ip.on_hand_value_gbp,
               p.unit_cost_gbp, p.case_pack,
               COALESCE(a.revenue_365d_gbp / NULLIF(a.units_365d, 0), p.gbp_list_price * 0.6) AS asp_gbp,
               COALESCE(a.abc_class, 'C') AS abc_class, COALESCE(a.xyz_class, 'Z') AS xyz_class
        FROM {c}.gold.inventory_position ip
        JOIN {c}.gold_semantic.dim_product p ON p.sku = ip.sku
        LEFT JOIN {c}.gold.abc_xyz_classification a ON a.sku = ip.sku AND a.dc_id = ip.dc_id"""),
    "sku_dc_params": ("sku, dc_id", """
        SELECT sku, dc_id, supplier_id, abc_class, xyz_class, service_level, safety_stock, reorder_point, eoq,
               lead_time_days, lead_time_sd_days, forecast_daily_demand, demand_sd_daily, case_pack, reorder_flag,
               recommended_qty, priority
        FROM {c}.gold.reorder_recommendations"""),
    "demand_forecast": ("sku, dc_id, forecast_date", """
        SELECT sku, dc_id, forecast_origin, forecast_date, horizon_days, forecast_units, forecast_p90
        FROM {c}.gold.demand_forecast"""),
    "open_purchase_orders": ("po_id", """
        WITH rec AS (SELECT po_id, SUM(qty_received) AS qty_received FROM {c}.silver.fct_po_receipt GROUP BY po_id)
        SELECT po.po_id, po.supplier_id, po.dc_id, po.sku, po.po_type, po.qty_ordered,
               COALESCE(r.qty_received, 0) AS qty_received,
               po.qty_ordered - COALESCE(r.qty_received, 0) AS qty_open, po.unit_cost_gbp, po.order_date,
               po.promised_date
        FROM {c}.silver.fct_purchase_order po LEFT JOIN rec r ON r.po_id = po.po_id
        WHERE po.qty_ordered > COALESCE(r.qty_received, 0)"""),
    "stock_move_costs": ("scenario, sku, origin_dc_id, dest_dc_id, mode", """
        SELECT scenario, sku, origin_dc_id, dest_dc_id, mode, hs_code, duty_basis, dest_duty_rate, origin_duty_rate,
               drawback_rate_on_reexport, transit_days_mean, transit_days_sd, min_charge_gbp, freight_per_unit_gbp,
               handling_per_unit_gbp, insurance_per_unit_gbp, dest_duty_per_unit_gbp, drawback_per_unit_gbp,
               net_duty_per_unit_gbp, variable_cost_per_unit_gbp, fixed_cost_per_move_total_gbp, co2_kg_per_unit
        FROM {c}.gold.stock_move_cost_matrix"""),
    "suppliers": ("supplier_id", """
        SELECT s.supplier_id, s.supplier_name, s.country, s.quoted_lead_time_days, s.lead_time_sd_days,
               s.order_cost_gbp, l.actual_lead_time_days, l.on_time_receipt_rate
        FROM {c}.silver.dim_supplier s
        LEFT JOIN (SELECT supplier_id, AVG(lead_time_mean_days) AS actual_lead_time_days,
                          AVG(on_time_receipt_rate) AS on_time_receipt_rate
                   FROM {c}.gold.supplier_lead_time_stats GROUP BY supplier_id) l ON l.supplier_id = s.supplier_id"""),
    "supplier_lead_times": ("supplier_id, dc_id, category", """
        SELECT supplier_id, dc_id, category, po_count, lead_time_mean_days, lead_time_sd_days, lead_time_p90_days,
               on_time_receipt_rate FROM {c}.gold.supplier_lead_time_stats"""),
    "reorder_recommendations": ("recommendation_id", "SELECT * FROM {c}.gold.reorder_recommendations"),
    "kpi_weekly": ("week, dc_id", """
        SELECT DATE_TRUNC('WEEK', date) AS week, dc_id, SUM(units_ordered) AS units_ordered,
               SUM(units_shipped) AS units_shipped, SUM(units_shipped) / SUM(units_ordered) AS fill_rate,
               AVG(otif_rate) AS otif_rate, SUM(revenue_gbp) AS demand_value_gbp
        FROM {c}.gold.kpi_service_daily
        WHERE date > (SELECT DATE_SUB(MAX(date), 364) FROM {c}.gold.kpi_service_daily)
        GROUP BY ALL"""),
}


def main():
    from pyspark.sql import SparkSession

    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    c = p.parse_args().catalog
    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {c}.serving COMMENT 'Delta tables synced into Lakebase for operational serving'")
    for name, (pk, q) in TABLES.items():
        spark.sql(f"""CREATE OR REPLACE TABLE {c}.serving.{name}
                      COMMENT 'Synced to Lakebase lakebase.{name}; primary key ({pk})'
                      AS {q.format(c=c)}""")
        n = spark.table(f"{c}.serving.{name}").count()
        keys = [k.strip() for k in pk.split(",")]
        dup = spark.sql(f"SELECT COUNT(*) AS n FROM (SELECT {pk} FROM {c}.serving.{name} GROUP BY {pk} "
                        f"HAVING COUNT(*) > 1)").first().n
        nulls = spark.sql(f"SELECT COUNT(*) AS n FROM {c}.serving.{name} WHERE "
                          + " OR ".join(f"{k} IS NULL" for k in keys)).first().n
        print(f"serving.{name:<24} {n:>7,} rows  pk ({pk})  duplicate keys: {dup}  null keys: {nulls}")
        if dup or nulls:
            raise ValueError(f"serving.{name}: primary key ({pk}) is not unique / not null")


if __name__ == "__main__":
    main()
