"""Train the global SKU x DC demand forecaster, backtest it, and register it in Unity Catalog."""

import argparse
import os
import sys

import lightgbm as lgb
import mlflow
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from mlflow.tracking import MlflowClient
from pyspark.sql import SparkSession

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:
    HERE = os.getcwd()
sys.path.insert(0, HERE)
import features as fe  # noqa: E402

BACKTEST_DAYS = 56
HORIZON = 90


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--experiment", default="/Shared/gw_supply_chain_demand_forecast")
    return p.parse_args()


def fit(X, y, objective, **kw):
    model = lgb.LGBMRegressor(objective=objective, n_estimators=600, learning_rate=0.05, num_leaves=63,
                              min_child_samples=40, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                              verbose=-1, **kw)
    return model.fit(X, y)


def wape(y, yhat):
    return float(np.abs(y - yhat).sum() / max(y.sum(), 1e-9))


def main():
    args = parse_args()
    spark = SparkSession.builder.getOrCreate()
    mlflow.set_registry_uri("databricks-uc")
    mlflow.set_experiment(args.experiment)
    model_name = f"{args.catalog}.ml.demand_forecaster"
    rng = np.random.default_rng(7)

    daily = fe.load_daily(spark, args.catalog)
    stats = fe.rolling_stats(daily)
    levels = {c: sorted(daily[c].astype(str).unique().tolist()) for c in fe.CAT_COLS}
    end = daily.date.max()
    cutoff = end - pd.Timedelta(days=BACKTEST_DAYS)
    print(f"{len(daily):,} series-days, {daily.groupby(['sku', 'dc_id']).ngroups} series, data ends {end.date()}")

    with mlflow.start_run(run_name="lgbm_global_direct") as run:
        mlflow.log_params(dict(horizon=HORIZON, backtest_days=BACKTEST_DAYS, n_estimators=600, num_leaves=63,
                               learning_rate=0.05, mean_objective="tweedie(1.2)", upper="quantile(0.9)"))

        # --- Backtest: train up to cutoff, forecast the next 8 weeks from the cutoff origin ---
        tr = fe.build_rows(daily, stats, fe.training_targets(daily, rng, HORIZON, cutoff))
        X_tr, y_tr = fe.to_model_frame(tr, levels), tr.units.values
        m_mean = fit(X_tr, y_tr, "tweedie", tweedie_variance_power=1.2)
        m_p90 = fit(X_tr, y_tr, "quantile", alpha=0.9)

        series = daily[daily.date == cutoff][["sku", "dc_id"]]
        te = fe.build_rows(daily, stats, fe.forecast_targets(series, cutoff, BACKTEST_DAYS))
        te = te.merge(daily[["sku", "dc_id", "date", "units"]].rename(columns={"date": "target_date"}),
                      on=["sku", "dc_id", "target_date"])
        X_te = fe.to_model_frame(te, levels)
        te["pred"] = np.clip(m_mean.predict(X_te), 0, None)
        te["p90"] = np.maximum(m_p90.predict(X_te), te.pred)

        weekly = te.assign(wk=te.target_date.dt.to_period("W")).groupby(["sku", "dc_id", "wk"])[["units", "pred"]].sum()
        naive = te.roll_mean_28.values  # baseline: trailing 28-day mean at the origin
        metrics = dict(
            backtest_wape_daily=wape(te.units.values, te.pred.values),
            backtest_wape_weekly=wape(weekly.units.values, weekly.pred.values),
            backtest_wape_naive_daily=wape(te.units.values, naive),
            backtest_bias=float(te.pred.sum() / te.units.sum() - 1),
            backtest_p90_coverage=float((te.units <= te.p90).mean()),
        )
        mlflow.log_metrics(metrics)
        print("Backtest:", {k: round(v, 4) for k, v in metrics.items()})

        # Keep the backtest predictions so actual vs projected can be sliced in gold_semantic.forecast_accuracy
        bt = pd.DataFrame({
            "sku": te.sku.values, "dc_id": te.dc_id.values, "forecast_origin": cutoff.date(),
            "forecast_date": te.target_date.dt.date.values,
            "horizon_days": (te.target_date - cutoff).dt.days.astype(int).values,
            "actual_units": te.units.values, "forecast_units": te.pred.round(3).values,
            "forecast_p90": te.p90.round(3).values, "naive_units": np.round(naive, 3), "run_id": run.info.run_id,
        })
        spark.createDataFrame(bt).write.mode("overwrite").option("overwriteSchema", "true") \
            .saveAsTable(f"{args.catalog}.gold.forecast_backtest")
        spark.sql(f"COMMENT ON TABLE {args.catalog}.gold.forecast_backtest IS "
                  f"'Backtest forecasts vs actual units ordered: {BACKTEST_DAYS}-day horizon from origin {cutoff.date()}'")
        print(f"Wrote {len(bt):,} backtest rows to {args.catalog}.gold.forecast_backtest")

        # --- Refit on all history and register ---
        full = fe.build_rows(daily, stats, fe.training_targets(daily, rng, HORIZON))
        X_full, y_full = fe.to_model_frame(full, levels), full.units.values
        model = fe.DemandForecaster(fit(X_full, y_full, "tweedie", tweedie_variance_power=1.2),
                                    fit(X_full, y_full, "quantile", alpha=0.9), levels)
        sample = full[fe.FEATURES].head(200).copy()
        for c in fe.CAT_COLS:
            sample[c] = sample[c].astype(str)
        info = mlflow.pyfunc.log_model(
            artifact_path="model",
            python_model=model,
            code_paths=[os.path.join(HERE, "features.py")],
            signature=infer_signature(sample, model.predict(None, sample)),
            input_example=sample.head(5),
            pip_requirements=[f"lightgbm=={lgb.__version__}", f"pandas=={pd.__version__}",
                              f"numpy=={np.__version__}", f"mlflow=={mlflow.__version__}"],
            registered_model_name=model_name,
        )
        version = info.registered_model_version
        client = MlflowClient()
        client.set_registered_model_alias(model_name, "champion", version)
        print(f"Registered {model_name} v{version} as @champion (run {run.info.run_id})")


if __name__ == "__main__":
    main()
