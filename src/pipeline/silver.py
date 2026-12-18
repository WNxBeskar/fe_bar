"""Silver: typed, deduplicated, conformed entities, with a quarantine for records that fail data quality rules.

Quarantine pattern: every entity is typed into a staged view that evaluates its rules (recorded as Lakeflow
expectations in the event log) and tags each row with `_failed_rules`. Clean rows become `silver.<entity>`;
failing rows land in `quarantine.<entity>` with the rule names, source file and time, so they can be fixed and
replayed instead of silently dropped. Rules include referential integrity against the reference feeds
(unknown SKU, customer, supplier, DC, order line, PO). Deduplication runs after the split, so a bad copy of a
record can never displace the good one.
"""

from pyspark import pipelines as dp
from pyspark.sql import functions as F

CATALOG = spark.conf.get("gw.catalog")  # noqa: F821
BRONZE = f"{CATALOG}.bronze"
SILVER = f"{CATALOG}.silver"
QUARANTINE = f"{CATALOG}.quarantine"


def bronze(entity):
    return spark.read.table(f"{BRONZE}.{entity}_raw")  # noqa: F821


def to_date(col):
    """Accept ISO and dd/MM/yyyy dates (some source extracts use the UK format)."""
    return F.coalesce(F.expr(f"try_to_timestamp({col}, 'yyyy-MM-dd')"),
                      F.expr(f"try_to_timestamp({col}, 'dd/MM/yyyy')")).cast("date")


def to_int(col):
    return F.expr(f"try_cast({col} AS INT)")


def to_double(col):
    return F.expr(f"try_cast({col} AS DOUBLE)")


def to_bool(col):
    return F.expr(f"try_cast({col} AS BOOLEAN)")


def with_failed_rules(df, rules):
    """Add `_failed_rules`: names of rules the row fails (a NULL rule result counts as a failure)."""
    checks = [F.when(~F.coalesce(F.expr(cond), F.lit(False)), F.lit(name)) for name, cond in rules.items()]
    return df.withColumn("_failed_rules", F.filter(F.array(*checks), lambda x: x.isNotNull()))


def known(df, col, entity, ref_col=None, flag=None, clean_view=None):
    """Referential integrity flag: does `col` exist in the reference feed `entity`?

    clean_view: check against another entity's staged view, counting only its rows that passed quarantine
    (e.g. shipments must reference an order line that made it into silver).
    """
    ref_col = ref_col or col
    flag = flag or f"_known_{col}"
    src = (spark.read.table(clean_view).where(F.size("_failed_rules") == 0) if clean_view  # noqa: F821
           else bronze(entity))
    ref = src.where(F.col(ref_col).isNotNull()).select(F.col(ref_col).alias(col)).distinct() \
        .withColumn(flag, F.lit(True))
    return df.join(F.broadcast(ref) if entity != "sales_orders" else ref, col, "left") \
        .withColumn(flag, F.coalesce(flag, F.lit(False)))


def quarantined_table(name, comment, rules, build, dedupe_keys, warn=None, table_properties=None):
    """Staged view (rules as expectations) -> silver.<name> (clean, deduped) + quarantine.<name> (failures)."""
    staged = f"{name}_staged"

    @dp.temporary_view(name=staged, comment=f"Typed {name} with data quality rule results")
    @dp.expect_all(rules)
    def _staged():
        return with_failed_rules(build(), rules)

    def _clean():
        df = (spark.read.table(staged)  # noqa: F821
              .where(F.size("_failed_rules") == 0).drop("_failed_rules")
              .dropDuplicates(dedupe_keys))
        return df.drop(*[c for c in df.columns if c.startswith("_known_")])

    if warn:
        _clean = dp.expect_all(warn)(_clean)
    dp.materialized_view(name=f"{SILVER}.{name}", comment=comment,
                         table_properties={"quality": "silver", **(table_properties or {})})(_clean)

    @dp.materialized_view(name=f"{QUARANTINE}.{name}",
                          comment=f"Quarantined {name} records that failed silver rules; see _failed_rules",
                          table_properties={"quality": "quarantine"})
    def _quarantine():
        df = spark.read.table(staged).where(F.size("_failed_rules") > 0)  # noqa: F821
        return df.drop(*[c for c in df.columns if c.startswith("_known_")]) \
            .withColumn("_quarantined_at", F.current_timestamp())


# --- Product master: SCD Type 2 over the CDC feed ---------------------------
PRODUCT_RULES = {
    "valid_sku": "sku IS NOT NULL",
    "valid_price": "gbp_list_price > 0",
    "cost_below_price": "unit_cost_gbp > 0 AND unit_cost_gbp < gbp_list_price",
}


@dp.temporary_view()
@dp.expect_all(PRODUCT_RULES)
def products_cdc_staged():
    return with_failed_rules(
        spark.readStream.table(f"{BRONZE}.products_raw")  # noqa: F821
        .select("sku", "product_name", "category", "subcategory", "faction", "supplier_id",
                to_int("case_pack").alias("case_pack"), to_double("weight_kg").alias("weight_kg"),
                to_bool("is_limited_edition").alias("is_limited_edition"),
                to_double("gbp_list_price").alias("gbp_list_price"),
                to_double("unit_cost_gbp").alias("unit_cost_gbp"),
                to_date("launch_date").alias("launch_date"), "lifecycle_status",
                F.to_timestamp("updated_at").alias("updated_at"), "_source_file"),
        PRODUCT_RULES)


@dp.temporary_view()
def products_cdc():
    return (spark.readStream.table("products_cdc_staged")  # noqa: F821
            .where(F.size("_failed_rules") == 0).drop("_failed_rules", "_source_file"))


@dp.table(name=f"{QUARANTINE}.dim_product", comment="Quarantined product CDC records; see _failed_rules",
          table_properties={"quality": "quarantine"})
def products_quarantine():
    return (spark.readStream.table("products_cdc_staged")  # noqa: F821
            .where(F.size("_failed_rules") > 0).withColumn("_quarantined_at", F.current_timestamp()))


dp.create_streaming_table(
    name=f"{SILVER}.dim_product",
    comment="Games Workshop product master, SCD Type 2 (price and lifecycle history). "
            "Current rows have __END_AT IS NULL.",
    table_properties={"quality": "silver"},
)

dp.create_auto_cdc_flow(
    target=f"{SILVER}.dim_product",
    source="products_cdc",
    keys=["sku"],
    sequence_by=F.col("updated_at"),
    stored_as_scd_type=2,
)


# --- Reference dimensions ------------------------------------------------
quarantined_table(
    "dim_dc", "Distribution centres",
    {"valid_dc": "dc_id IS NOT NULL", "valid_country": "country IS NOT NULL"},
    lambda: bronze("distribution_centers").select(
        "dc_id", "dc_name", "country", "region", "currency",
        to_double("demand_share").alias("demand_share"),
        to_int("transit_days_from_nottingham").alias("transit_days_from_nottingham"), "_source_file"),
    ["dc_id"])

quarantined_table(
    "dim_supplier", "Suppliers and quoted lead times",
    {"valid_supplier": "supplier_id IS NOT NULL", "positive_lead_time": "quoted_lead_time_days > 0"},
    lambda: bronze("suppliers").select(
        "supplier_id", "supplier_name", "country",
        to_int("quoted_lead_time_days").alias("quoted_lead_time_days"),
        to_int("lead_time_sd_days").alias("lead_time_sd_days"),
        to_double("order_cost_gbp").alias("order_cost_gbp"), "_source_file"),
    ["supplier_id"])

quarantined_table(
    "dim_customer", "Trade customers: Warhammer stores, independent stockists, webstores",
    {"valid_customer": "customer_id IS NOT NULL", "known_home_dc": "_known_home_dc_id"},
    lambda: known(bronze("customers").select(
        "customer_id", "customer_name", "customer_type", "country", "city", "home_dc_id",
        to_date("open_date").alias("open_date"), "_source_file"),
        "home_dc_id", "distribution_centers", ref_col="dc_id"),
    ["customer_id"])

quarantined_table(
    "release_calendar", "Pre-order and launch dates for releases in the data window",
    {"valid_release": "sku IS NOT NULL AND launch_date IS NOT NULL",
     "preorder_before_launch": "preorder_date <= launch_date"},
    lambda: bronze("release_calendar").select(
        "sku", "product_name", to_date("preorder_date").alias("preorder_date"),
        to_date("launch_date").alias("launch_date"), "release_type", "_source_file"),
    ["sku"])


# --- Facts -----------------------------------------------------------------
quarantined_table(
    "fct_order_line", "Deduplicated customer order lines",
    {"valid_sku": "sku IS NOT NULL", "known_sku": "_known_sku", "known_customer": "_known_customer_id",
     "valid_order_date": "order_date IS NOT NULL", "positive_qty": "qty_ordered > 0",
     "positive_price": "unit_price > 0", "valid_currency": "currency IN ('GBP', 'USD', 'EUR', 'AUD')"},
    lambda: known(known(bronze("sales_orders").select(
        "order_id", "order_line_id", to_date("order_date").alias("order_date"), "customer_id",
        "dc_id", "sku", to_int("qty_ordered").alias("qty_ordered"),
        to_double("unit_price").alias("unit_price"), "currency", "channel",
        to_bool("is_preorder").alias("is_preorder"), "_source_file", "_ingest_ts"),
        "sku", "products"), "customer_id", "customers"),
    ["order_line_id"], warn={"plausible_qty": "qty_ordered <= 500"})

quarantined_table(
    "fct_shipment", "Shipped order lines with delivery performance",
    {"valid_line": "order_line_id IS NOT NULL", "known_order_line": "_known_order_line_id",
     "positive_qty": "qty_shipped > 0", "delivered_after_ship": "actual_delivery_date >= ship_date"},
    lambda: known(bronze("shipments").select(
        "shipment_id", "shipment_line_id", "order_id", "order_line_id", "dc_id", "sku",
        to_int("qty_shipped").alias("qty_shipped"), to_date("ship_date").alias("ship_date"),
        to_date("promised_delivery_date").alias("promised_delivery_date"),
        to_date("actual_delivery_date").alias("actual_delivery_date"), "carrier", "_source_file"),
        "order_line_id", "sales_orders", clean_view="fct_order_line_staged"),
    ["shipment_line_id"])

quarantined_table(
    "fct_inventory_daily", "End-of-day stock per SKU per DC",
    {"valid_key": "sku IS NOT NULL AND dc_id IS NOT NULL AND snapshot_date IS NOT NULL",
     "known_sku": "_known_sku", "non_negative_stock": "qty_on_hand >= 0"},
    lambda: known(bronze("inventory_snapshots").select(
        to_date("snapshot_date").alias("snapshot_date"), "dc_id", "sku",
        to_int("qty_on_hand").alias("qty_on_hand"), to_int("qty_on_order").alias("qty_on_order"), "_source_file"),
        "sku", "products"),
    ["snapshot_date", "dc_id", "sku"])

quarantined_table(
    "fct_purchase_order", "Purchase orders to suppliers",
    {"valid_po": "po_id IS NOT NULL", "positive_qty": "qty_ordered > 0", "known_supplier": "_known_supplier_id",
     "promised_after_order": "promised_date >= order_date"},
    lambda: known(bronze("purchase_orders").select(
        "po_id", "supplier_id", "dc_id", "sku", "po_type",
        to_int("qty_ordered").alias("qty_ordered"), to_double("unit_cost_gbp").alias("unit_cost_gbp"),
        to_date("order_date").alias("order_date"), to_date("promised_date").alias("promised_date"), "_source_file"),
        "supplier_id", "suppliers"),
    ["po_id"])

quarantined_table(
    "fct_po_receipt", "Goods receipts against purchase orders",
    {"valid_receipt": "receipt_id IS NOT NULL AND po_id IS NOT NULL", "known_po": "_known_po_id",
     "positive_qty": "qty_received > 0"},
    lambda: known(bronze("po_receipts").select(
        "receipt_id", "po_id", to_date("receipt_date").alias("receipt_date"),
        to_int("qty_received").alias("qty_received"), "_source_file"),
        "po_id", "purchase_orders", clean_view="fct_purchase_order_staged"),
    ["receipt_id"])


# --- Logistics and trade (simulated) ----------------------------------------
quarantined_table(
    "dim_transfer_lane",
    "Inter-DC freight rate cards per lane x mode; one row per quarterly version (valid_from / valid_to). "
    "Simulated, illustrative rates.",
    {"valid_lane": "lane_id IS NOT NULL AND origin_dc_id <> dest_dc_id",
     "valid_rate": "cost_per_kg_gbp > 0 AND transit_days_mean > 0",
     "valid_mode": "mode IN ('Road', 'Sea', 'Air', 'Courier')"},
    lambda: bronze("transfer_lanes").select(
        "lane_id", "rate_card_version", "origin_dc_id", "dest_dc_id", "mode",
        to_double("transit_days_mean").alias("transit_days_mean"),
        to_double("transit_days_sd").alias("transit_days_sd"),
        to_double("cost_per_kg_gbp").alias("cost_per_kg_gbp"),
        to_double("fixed_cost_per_move_gbp").alias("fixed_cost_per_move_gbp"),
        to_double("min_charge_gbp").alias("min_charge_gbp"),
        to_double("handling_out_per_unit_gbp").alias("handling_out_per_unit_gbp"),
        to_double("handling_in_per_unit_gbp").alias("handling_in_per_unit_gbp"),
        to_double("customs_fee_per_move_gbp").alias("customs_fee_per_move_gbp"),
        to_double("insurance_pct_of_value").alias("insurance_pct_of_value"),
        to_double("co2_kg_per_kg").alias("co2_kg_per_kg"),
        to_date("valid_from").alias("valid_from"), to_date("valid_to").alias("valid_to"), "_source_file"),
    ["lane_id", "rate_card_version"])

quarantined_table(
    "dim_tariff",
    "Import duty for UK-origin goods entering a customs territory, by HS heading and the territory goods ship "
    "from, with effective dates and what-if scenarios (Baseline, US additional 25%, US tariff removed, UK-EU "
    "preference lapses). Simulated, illustrative rates; not customs advice.",
    {"valid_tariff": "tariff_id IS NOT NULL AND hs_code IS NOT NULL",
     "valid_rate": "total_duty_rate BETWEEN 0 AND 1",
     "valid_period": "effective_from <= effective_to"},
    lambda: bronze("tariff_schedule").select(
        "tariff_id", "scenario", "dest_customs_territory", "dest_country", "shipped_from_territory",
        "origin_country", "hs_code", "hs_description",
        to_double("duty_rate").alias("duty_rate"),
        to_double("additional_tariff_rate").alias("additional_tariff_rate"),
        to_double("total_duty_rate").alias("total_duty_rate"), "duty_basis",
        to_double("drawback_rate_on_reexport").alias("drawback_rate_on_reexport"),
        to_double("import_vat_rate").alias("import_vat_rate"),
        to_date("effective_from").alias("effective_from"), to_date("effective_to").alias("effective_to"),
        "_source_file"),
    # business key, not the surrogate id: one rate per scenario x lane of trade x HS heading x period
    ["scenario", "dest_customs_territory", "shipped_from_territory", "hs_code", "effective_from"])

quarantined_table(
    "dim_hs_classification", "Product category to HS tariff heading",
    {"valid_hs": "category IS NOT NULL AND hs_code IS NOT NULL"},
    lambda: bronze("hs_classification").select("category", "hs_code", "hs_description", "_source_file"),
    ["category"])

TRANSFER_MONEY = ["quoted_freight_gbp", "actual_freight_gbp", "handling_gbp", "customs_fee_gbp", "insurance_gbp",
                  "duty_paid_gbp"]

quarantined_table(
    "fct_stock_transfer",
    "Historical inter-DC stock transfers with quoted vs actual freight, handling, customs, insurance and duty "
    "paid (simulated)",
    {"valid_transfer": "transfer_id IS NOT NULL AND origin_dc_id <> dest_dc_id",
     "positive_units": "units > 0", "valid_mode": "mode IN ('Road', 'Sea', 'Air', 'Courier')",
     "known_sku": "_known_sku", "delivered_after_ship": "delivered_date >= ship_date",
     "non_negative_costs": " AND ".join(f"COALESCE({c}, 0) >= 0" for c in TRANSFER_MONEY)},
    lambda: known(bronze("stock_transfers").select(
        "transfer_id", to_date("ship_date").alias("ship_date"),
        to_date("promised_date").alias("promised_date"), to_date("delivered_date").alias("delivered_date"),
        "origin_dc_id", "dest_dc_id", "mode", "rate_card_version", "sku",
        to_int("units").alias("units"), to_double("weight_kg").alias("weight_kg"),
        *[to_double(c).alias(c) for c in TRANSFER_MONEY],
        to_int("actual_transit_days").alias("actual_transit_days"), "reason", "_source_file"),
        "sku", "products"),
    ["transfer_id"])
