"""Bronze: raw files from the landing volume, ingested incrementally with Auto Loader.

Columns stay as strings exactly as delivered; Silver handles typing and quality.
"""

from pyspark import pipelines as dp
from pyspark.sql import functions as F

CATALOG = spark.conf.get("gw.catalog")  # noqa: F821 - `spark` is provided by the pipeline runtime
LANDING = spark.conf.get("gw.landing_path")  # noqa: F821

# entity -> (file format, description)
ENTITIES = {
    "products": ("json", "Product master CDC feed: price and lifecycle changes"),
    "distribution_centers": ("json", "Distribution centre reference data"),
    "suppliers": ("json", "Supplier reference data"),
    "customers": ("json", "Trade accounts, Warhammer stores and webstores"),
    "release_calendar": ("json", "Pre-order and launch dates for new releases"),
    "sales_orders": ("csv", "Customer order lines placed on a distribution centre"),
    "shipments": ("csv", "Shipped order lines with promised and actual delivery dates"),
    "inventory_snapshots": ("csv", "End-of-day on-hand and on-order units per SKU per DC"),
    "purchase_orders": ("json", "Replenishment and launch allocation POs to suppliers"),
    "po_receipts": ("json", "Goods received against purchase orders"),
    "transfer_lanes": ("json", "Inter-DC freight rate cards by lane and mode (simulated), quarterly versions"),
    "tariff_schedule": ("json", "Import duty by destination x HS code x shipped-from territory, with scenarios (simulated)"),
    "hs_classification": ("json", "Product category to HS tariff heading"),
    "stock_transfers": ("csv", "Historical inter-DC stock transfers with actual freight, handling and duty (simulated)"),
}


def define_bronze(entity, fmt, comment):
    @dp.table(name=f"{CATALOG}.bronze.{entity}_raw", comment=comment,
              table_properties={"quality": "bronze"})
    def _raw():
        reader = (spark.readStream.format("cloudFiles")  # noqa: F821
                  .option("cloudFiles.format", fmt)
                  .option("cloudFiles.schemaEvolutionMode", "rescue"))
        if fmt == "csv":
            reader = reader.option("header", "true")
        return (reader.load(f"{LANDING}/{entity}/")
                .withColumn("_source_file", F.col("_metadata.file_path"))
                .withColumn("_ingest_ts", F.current_timestamp()))


for name, (fmt, comment) in ENTITIES.items():
    define_bronze(name, fmt, comment)
