"""Gold: business-ready aggregates that feed the forecast, reorder model, Genie and the app."""

from pyspark import pipelines as dp
from pyspark.sql import Window
from pyspark.sql import functions as F

CATALOG = spark.conf.get("gw.catalog")  # noqa: F821
SILVER = f"{CATALOG}.silver"
GOLD = f"{CATALOG}.gold"
FX_TO_GBP = {"GBP": 1.0, "USD": 0.79, "EUR": 0.85, "AUD": 0.52}


def silver(name):
    return spark.read.table(f"{SILVER}.{name}")  # noqa: F821


def current_products():
    return silver("dim_product").where("__END_AT IS NULL").drop("__START_AT", "__END_AT")


def fx_to_gbp(col):
    expr = F.lit(None).cast("double")
    for cur, rate in FX_TO_GBP.items():
        expr = F.when(F.col(col) == cur, F.lit(rate)).otherwise(expr)
    return expr


@dp.materialized_view(
    name=f"{GOLD}.daily_demand_sku_dc",
    comment="Daily units ordered vs shipped per SKU per DC (by order date). stockout_flag marks days where "
            "demand was not fully filled, i.e. sales were censored by a stockout.",
    table_properties={"quality": "gold"},
)
def daily_demand_sku_dc():
    lines = silver("fct_order_line")
    shipped = silver("fct_shipment").groupBy("order_line_id").agg(F.sum("qty_shipped").alias("qty_shipped"))
    return (lines.join(shipped, "order_line_id", "left")
            .groupBy("order_date", "dc_id", "sku")
            .agg(F.sum("qty_ordered").alias("units_ordered"),
                 F.sum(F.coalesce("qty_shipped", F.lit(0))).alias("units_shipped"),
                 F.count("*").alias("order_lines"),
                 F.sum(F.col("is_preorder").cast("int")).alias("preorder_lines"),
                 F.round(F.sum(F.col("qty_ordered") * F.col("unit_price") * fx_to_gbp("currency")), 2).alias("revenue_gbp"))
            .withColumn("stockout_flag", F.col("units_shipped") < F.col("units_ordered")))


@dp.materialized_view(
    name=f"{GOLD}.inventory_position",
    comment="Latest inventory position per SKU per DC: on hand + open purchase order units.",
)
def inventory_position():
    inv = silver("fct_inventory_daily")
    latest = inv.agg(F.max("snapshot_date").alias("snapshot_date"))
    received = silver("fct_po_receipt").groupBy("po_id").agg(F.sum("qty_received").alias("qty_received"))
    open_po = (silver("fct_purchase_order").join(received, "po_id", "left")
               .withColumn("qty_open", F.greatest(F.lit(0), F.col("qty_ordered") - F.coalesce("qty_received", F.lit(0))))
               .where("qty_open > 0")
               .groupBy("sku", "dc_id")
               .agg(F.sum("qty_open").alias("qty_open_po"), F.min("promised_date").alias("next_po_promised_date")))
    prod = current_products().select("sku", "product_name", "category", "subcategory", "unit_cost_gbp",
                                     "lifecycle_status", "is_limited_edition")
    return (inv.join(latest, "snapshot_date")
            .join(open_po, ["sku", "dc_id"], "left")
            .join(prod, "sku", "left")
            .select("snapshot_date", "dc_id", "sku", "product_name", "category", "subcategory", "lifecycle_status",
                    "is_limited_edition", "qty_on_hand",
                    F.coalesce("qty_open_po", F.lit(0)).alias("qty_open_po"),
                    (F.col("qty_on_hand") + F.coalesce("qty_open_po", F.lit(0))).alias("inventory_position"),
                    "next_po_promised_date",
                    F.round(F.col("qty_on_hand") * F.col("unit_cost_gbp"), 2).alias("on_hand_value_gbp")))


@dp.materialized_view(
    name=f"{GOLD}.supplier_lead_time_stats",
    comment="Actual PO lead time (order date to final receipt) per supplier, DC and category; replenishment POs only.",
)
def supplier_lead_time_stats():
    last_receipt = silver("fct_po_receipt").groupBy("po_id").agg(F.max("receipt_date").alias("final_receipt_date"),
                                                                F.sum("qty_received").alias("qty_received"))
    po = (silver("fct_purchase_order").where("po_type = 'Replenishment'")
          .join(last_receipt, "po_id")
          .where("qty_received >= qty_ordered")
          .join(current_products().select("sku", "category"), "sku")
          .withColumn("lead_time_days", F.datediff("final_receipt_date", "order_date"))
          .withColumn("on_time", F.col("final_receipt_date") <= F.col("promised_date")))
    return (po.groupBy("supplier_id", "dc_id", "category")
            .agg(F.count("*").alias("po_count"),
                 F.round(F.avg("lead_time_days"), 2).alias("lead_time_mean_days"),
                 F.round(F.coalesce(F.stddev("lead_time_days"), F.lit(0.0)), 2).alias("lead_time_sd_days"),
                 F.percentile_approx("lead_time_days", 0.9).alias("lead_time_p90_days"),
                 F.round(F.avg(F.col("on_time").cast("double")), 3).alias("on_time_receipt_rate"))
            .join(silver("dim_supplier").select("supplier_id", "supplier_name", "quoted_lead_time_days"), "supplier_id"))


@dp.materialized_view(
    name=f"{GOLD}.abc_xyz_classification",
    comment="ABC (share of trailing-365-day revenue within the DC: A <= 80%, B <= 95%, C rest) x "
            "XYZ (weekly demand coefficient of variation: X < 0.5, Y < 1.0, Z otherwise) per SKU per DC.",
)
def abc_xyz_classification():
    demand = spark.read.table(f"{GOLD}.daily_demand_sku_dc")  # noqa: F821
    end = demand.agg(F.max("order_date").alias("end_date"))
    recent = demand.crossJoin(end).where(F.col("order_date") > F.date_sub("end_date", 365))
    rev = recent.groupBy("dc_id", "sku").agg(F.sum("revenue_gbp").alias("revenue_365d_gbp"),
                                             F.sum("units_ordered").alias("units_365d"))
    w = Window.partitionBy("dc_id").orderBy(F.desc("revenue_365d_gbp"))
    wt = Window.partitionBy("dc_id")
    rev = (rev.withColumn("cum_share", F.sum("revenue_365d_gbp").over(w.rowsBetween(Window.unboundedPreceding, 0))
                          / F.sum("revenue_365d_gbp").over(wt))
           .withColumn("abc_class", F.when(F.col("cum_share") <= 0.80, "A")
                       .when(F.col("cum_share") <= 0.95, "B").otherwise("C")))
    # Weekly CV over 52 weeks, counting weeks with no orders as zero
    weekly = (recent.groupBy("dc_id", "sku", F.date_trunc("week", "order_date").alias("wk"))
              .agg(F.sum("units_ordered").alias("units")))
    cv = (weekly.groupBy("dc_id", "sku")
          .agg(F.sum("units").alias("s"), F.sum(F.col("units") * F.col("units")).alias("ss"))
          .withColumn("mean_w", F.col("s") / 52)
          .withColumn("sd_w", F.sqrt(F.greatest(F.lit(0.0), F.col("ss") / 52 - F.col("mean_w") * F.col("mean_w"))))
          .withColumn("weekly_cv", F.round(F.col("sd_w") / F.col("mean_w"), 3))
          .withColumn("xyz_class", F.when(F.col("weekly_cv") < 0.5, "X")
                      .when(F.col("weekly_cv") < 1.0, "Y").otherwise("Z"))
          .select("dc_id", "sku", "weekly_cv", "xyz_class"))
    return (rev.join(cv, ["dc_id", "sku"])
            .select("dc_id", "sku", F.round("revenue_365d_gbp", 2).alias("revenue_365d_gbp"), "units_365d",
                    F.round("cum_share", 4).alias("cum_revenue_share"), "abc_class", "weekly_cv", "xyz_class",
                    F.concat("abc_class", "xyz_class").alias("abc_xyz")))


@dp.materialized_view(
    name=f"{GOLD}.kpi_service_daily",
    comment="Daily service KPIs per DC: unit fill rate, OTIF (on-time in-full order lines), "
            "SKUs out of stock and inventory value.",
)
def kpi_service_daily():
    demand = (spark.read.table(f"{GOLD}.daily_demand_sku_dc")  # noqa: F821
              .groupBy("dc_id", F.col("order_date").alias("date"))
              .agg(F.sum("units_ordered").alias("units_ordered"), F.sum("units_shipped").alias("units_shipped"),
                   F.sum("revenue_gbp").alias("revenue_gbp")))
    lines = silver("fct_order_line").select("order_line_id", "dc_id", "order_date", "qty_ordered")
    ship = (silver("fct_shipment").groupBy("order_line_id")
            .agg(F.sum("qty_shipped").alias("qty_shipped"),
                 F.max("actual_delivery_date").alias("delivered"),
                 F.max("promised_delivery_date").alias("promised")))
    otif = (lines.join(ship, "order_line_id", "left")
            .withColumn("otif", (F.coalesce("qty_shipped", F.lit(0)) >= F.col("qty_ordered"))
                        & (F.col("delivered") <= F.col("promised")))
            .groupBy("dc_id", F.col("order_date").alias("date"))
            .agg(F.round(F.avg(F.col("otif").cast("double")), 4).alias("otif_rate")))
    cost = current_products().select("sku", "unit_cost_gbp")
    inv = (silver("fct_inventory_daily").join(cost, "sku", "left")
           .groupBy("dc_id", F.col("snapshot_date").alias("date"))
           .agg(F.sum(F.when(F.col("qty_on_hand") <= 0, 1).otherwise(0)).alias("skus_out_of_stock"),
                F.count("*").alias("skus_stocked"),
                F.round(F.sum(F.col("qty_on_hand") * F.col("unit_cost_gbp")), 2).alias("inventory_value_gbp")))
    return (demand.join(otif, ["dc_id", "date"], "left").join(inv, ["dc_id", "date"], "left")
            .withColumn("fill_rate", F.round(F.col("units_shipped") / F.col("units_ordered"), 4))
            .select("date", "dc_id", "units_ordered", "units_shipped", "fill_rate", "otif_rate",
                    F.round("revenue_gbp", 2).alias("revenue_gbp"), "skus_out_of_stock", "skus_stocked",
                    "inventory_value_gbp"))


@dp.materialized_view(
    name=f"{GOLD}.inventory_burn_daily",
    comment="Daily stock per SKU per DC with units shipped that day and the trailing 4-week weekly burn rate "
            "(units shipped in the last 28 days / 4). Feeds weeks of supply, turns and excess stock metrics.",
)
def inventory_burn_daily():
    shipped = (spark.read.table(f"{GOLD}.daily_demand_sku_dc")  # noqa: F821
               .select("sku", "dc_id", F.col("order_date").alias("snapshot_date"), "units_shipped"))
    cost = current_products().select("sku", "unit_cost_gbp")
    w28 = (Window.partitionBy("sku", "dc_id").orderBy(F.unix_date("snapshot_date")).rangeBetween(-27, 0))
    return (silver("fct_inventory_daily").select("snapshot_date", "dc_id", "sku", "qty_on_hand")
            .join(shipped, ["sku", "dc_id", "snapshot_date"], "left")
            .join(cost, "sku", "left")
            .withColumn("units_shipped", F.coalesce("units_shipped", F.lit(0)))
            .withColumn("burn_rate_weekly", F.round(F.sum("units_shipped").over(w28) / 4, 3))
            .select("snapshot_date", "dc_id", "sku", "qty_on_hand", "units_shipped", "burn_rate_weekly",
                    "unit_cost_gbp",
                    F.round(F.col("qty_on_hand") * F.col("unit_cost_gbp"), 2).alias("on_hand_value_gbp"),
                    F.round(F.col("units_shipped") * F.col("unit_cost_gbp"), 2).alias("cogs_gbp")))


@dp.materialized_view(
    name=f"{GOLD}.stock_move_cost_matrix",
    comment="Cost to move one unit of a SKU between DCs by mode under each tariff scenario, from the current rate "
            "card and tariff schedule. total_cost = fixed_cost_per_move_gbp + units x variable_cost_per_unit_gbp. "
            "Net duty = destination import duty - drawback of duty already paid entering the origin DC (negative = "
            "moving duty-paid stock out of the US recovers more duty than the destination charges). Reference move "
            "sizes: Courier 3, Air 15, Road 60, Sea 150 cases. "
            "Simulated, illustrative rates.",
)
def stock_move_cost_matrix():
    lanes = silver("dim_transfer_lane").where("valid_to >= '2099-01-01'")
    tariff = silver("dim_tariff").where("effective_to >= '2099-01-01'")
    dc = silver("dim_dc").select("dc_id", "country")
    territory = F.when(F.col("country") == "NL", "EU").otherwise(F.col("country"))
    o = dc.select(F.col("dc_id").alias("origin_dc_id"), territory.alias("origin_territory"))
    d = dc.select(F.col("dc_id").alias("dest_dc_id"), territory.alias("dest_territory"))
    prod = (current_products().join(silver("dim_hs_classification").select("category", "hs_code"), "category", "left")
            .select("sku", "hs_code", "unit_cost_gbp", "weight_kg", "case_pack"))
    # Duty on the inbound move into the destination, and the duty paid when stock first entered the origin
    # (shipped from the UK factory), which is partly recoverable as drawback on re-export
    dest_duty = tariff.select("scenario", F.col("dest_customs_territory").alias("dest_territory"),
                              F.col("shipped_from_territory").alias("origin_territory"), "hs_code",
                              F.col("total_duty_rate").alias("dest_duty_rate"), "duty_basis")
    origin_duty = tariff.where("shipped_from_territory = 'GB'").select(
        "scenario", F.col("dest_customs_territory").alias("origin_territory"), "hs_code",
        F.col("total_duty_rate").alias("origin_duty_rate"), "drawback_rate_on_reexport")
    m = (lanes.join(o, "origin_dc_id").join(d, "dest_dc_id").crossJoin(prod)
         .join(dest_duty, ["dest_territory", "origin_territory", "hs_code"], "left")
         .join(origin_duty, ["scenario", "origin_territory", "hs_code"], "left")
         .withColumn("origin_duty_rate", F.coalesce("origin_duty_rate", F.lit(0.0)))
         .withColumn("drawback_rate_on_reexport", F.coalesce("drawback_rate_on_reexport", F.lit(0.0)))
         .withColumn("dest_duty_rate", F.coalesce("dest_duty_rate", F.lit(0.0))))
    unit_value = F.col("unit_cost_gbp")
    m = (m.withColumn("freight_per_unit_gbp", F.col("weight_kg") * 1.08 * F.col("cost_per_kg_gbp"))
         .withColumn("handling_per_unit_gbp", F.col("handling_out_per_unit_gbp") + F.col("handling_in_per_unit_gbp"))
         .withColumn("insurance_per_unit_gbp", unit_value * F.col("insurance_pct_of_value"))
         .withColumn("dest_duty_per_unit_gbp", unit_value * F.col("dest_duty_rate"))
         .withColumn("drawback_per_unit_gbp",
                     unit_value * F.col("origin_duty_rate") * F.col("drawback_rate_on_reexport"))
         .withColumn("net_duty_per_unit_gbp", F.col("dest_duty_per_unit_gbp") - F.col("drawback_per_unit_gbp"))
         .withColumn("variable_cost_per_unit_gbp",
                     F.col("freight_per_unit_gbp") + F.col("handling_per_unit_gbp")
                     + F.col("insurance_per_unit_gbp") + F.col("net_duty_per_unit_gbp"))
         .withColumn("fixed_cost_per_move_total_gbp",
                     F.col("fixed_cost_per_move_gbp") + F.col("customs_fee_per_move_gbp"))
         # Reference move size per mode: courier parcel, air consolidation, road pallet load, sea part-container
         .withColumn("ref_move_cases", F.when(F.col("mode") == "Courier", 3).when(F.col("mode") == "Air", 15)
                     .when(F.col("mode") == "Road", 60).otherwise(150))
         .withColumn("ref_move_units", F.col("case_pack") * F.col("ref_move_cases"))
         .withColumn("cost_per_unit_ref_move_gbp",
                     F.col("variable_cost_per_unit_gbp")
                     + F.col("fixed_cost_per_move_total_gbp") / F.col("ref_move_units")))
    money = ["freight_per_unit_gbp", "handling_per_unit_gbp", "insurance_per_unit_gbp", "dest_duty_per_unit_gbp",
             "drawback_per_unit_gbp", "net_duty_per_unit_gbp", "variable_cost_per_unit_gbp",
             "fixed_cost_per_move_total_gbp", "cost_per_unit_ref_move_gbp"]
    return m.select(
        "scenario", "sku", "origin_dc_id", "dest_dc_id", "origin_territory", "dest_territory", "mode", "lane_id",
        "rate_card_version", "hs_code", "duty_basis", "dest_duty_rate", "origin_duty_rate",
        "drawback_rate_on_reexport", "unit_cost_gbp", "weight_kg", "case_pack", "transit_days_mean",
        "transit_days_sd", "min_charge_gbp", *[F.round(c, 4).alias(c) for c in money], "ref_move_cases",
        "ref_move_units",
        F.round(F.col("cost_per_unit_ref_move_gbp") / unit_value, 4).alias("landed_cost_uplift_pct_ref_move"),
        F.round(F.col("weight_kg") * 1.08 * F.col("co2_kg_per_kg"), 4).alias("co2_kg_per_unit"))
