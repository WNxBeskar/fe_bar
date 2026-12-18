"""Forecast the next 90 days per active SKU x DC with the @champion model -> gold.demand_forecast."""

import argparse
import os
import sys

import mlflow
import pandas as pd
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession
from pyspark.sql import functions as F

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = os.getcwd()
sys.path.insert(0, HERE)
import features as fe  # noqa: E402

HORIZON = 90
INACTIVE = ("Discontinued", "Sold Out")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    args = p.parse_args()
    spark = SparkSession.builder.getOrCreate()
    mlflow.set_registry_uri("databricks-uc")
    model_name = f"{args.catalog}.ml.demand_forecaster"
    version = MlflowClient().get_model_version_by_alias(model_name, "champion").version
    model = mlflow.pyfunc.load_model(f"models:/{model_name}@champion")

    daily = fe.load_daily(spark, args.catalog)
    stats = fe.rolling_stats(daily)
    origin = daily.date.max()
    series = daily[(daily.date == origin) & (~daily.lifecycle_status.isin(INACTIVE))][["sku", "dc_id"]]
    rows = fe.build_rows(daily, stats, fe.forecast_targets(series, origin, HORIZON))
    X = rows[fe.FEATURES].copy()
    for c in fe.CAT_COLS:
        X[c] = X[c].astype(str)
    pred = model.predict(X)

    out = pd.DataFrame({
        "sku": rows.sku.values, "dc_id": rows.dc_id.values,
        "forecast_origin": rows.origin.dt.date.values, "forecast_date": rows.target_date.dt.date.values,
        "horizon_days": rows.h.astype(int).values,
        "forecast_units": pred.forecast_units.round(3).values, "forecast_p90": pred.forecast_p90.round(3).values,
    })
    sdf = (spark.createDataFrame(out)
           .withColumn("model_version", F.lit(str(version)))
           .withColumn("scored_at", F.current_timestamp()))
    target = f"{args.catalog}.gold.demand_forecast"
    sdf.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(target)
    spark.sql(f"COMMENT ON TABLE {target} IS 'Daily demand forecast (expected units and P90) for the next "
              f"{HORIZON} days per active SKU x DC, from {model_name}@champion'")
    print(f"Wrote {len(out):,} forecast rows for {len(series)} series from origin {origin.date()} (model v{version})")


if __name__ == "__main__":
    main()
