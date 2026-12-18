"""Shared feature engineering + MLflow model wrapper for the demand forecaster.

Direct multi-horizon design: each row is (series, origin date, horizon h, target date).
Demand statistics are taken as of the origin, calendar and product-lifecycle features
at the target date, so one model forecasts 1..90 days ahead without recursion.
"""

import mlflow
import numpy as np
import pandas as pd

EDITION_LAUNCH = pd.Timestamp("2025-09-06")
CAT_COLS = ["sku", "dc_id", "category", "subcategory"]
FEATURES = CAT_COLS + [
    "h", "dow", "week_of_year", "month", "day_of_month", "is_black_friday_week", "is_xmas_lull",
    "days_since_launch", "days_since_preorder", "is_preorder_day", "is_launch_week", "is_limited_edition",
    "days_since_edition_launch", "roll_mean_7", "roll_mean_14", "roll_mean_28", "roll_mean_91", "roll_sd_28",
    "roll_max_28", "lag_364", "lag_357",
]


def load_daily(spark, catalog):
    """Zero-filled daily demand per SKU x DC over each series' stocked window."""
    pdf = spark.sql(f"""
        WITH span AS (
          SELECT sku, dc_id, MIN(snapshot_date) AS first_date, MAX(snapshot_date) AS last_date
          FROM {catalog}.silver.fct_inventory_daily GROUP BY sku, dc_id
        ),
        grid AS (
          SELECT sku, dc_id, explode(sequence(first_date, last_date, INTERVAL 1 DAY)) AS date FROM span
        ),
        prod AS (
          SELECT sku, category, subcategory, launch_date, is_limited_edition, lifecycle_status
          FROM {catalog}.silver.dim_product WHERE __END_AT IS NULL
        )
        SELECT g.sku, g.dc_id, g.date, COALESCE(d.units_ordered, 0) AS units,
               p.category, p.subcategory, p.launch_date, p.is_limited_edition, p.lifecycle_status,
               r.preorder_date
        FROM grid g
        LEFT JOIN {catalog}.gold.daily_demand_sku_dc d
          ON d.sku = g.sku AND d.dc_id = g.dc_id AND d.order_date = g.date
        JOIN prod p ON p.sku = g.sku
        LEFT JOIN {catalog}.silver.release_calendar r ON r.sku = g.sku
    """).toPandas()
    for c in ["date", "launch_date", "preorder_date"]:
        pdf[c] = pd.to_datetime(pdf[c])
    pdf["units"] = pdf["units"].astype(float)
    return pdf.sort_values(["sku", "dc_id", "date"]).reset_index(drop=True)


def rolling_stats(daily):
    """Trailing demand statistics at each date (inclusive), per series."""
    g = daily.groupby(["sku", "dc_id"], sort=False).units
    out = daily[["sku", "dc_id", "date"]].copy()
    for w in (7, 14, 28, 91):
        out[f"roll_mean_{w}"] = g.transform(lambda s: s.rolling(w, min_periods=1).mean())
    out["roll_sd_28"] = g.transform(lambda s: s.rolling(28, min_periods=2).std())
    out["roll_max_28"] = g.transform(lambda s: s.rolling(28, min_periods=1).max())
    return out.rename(columns={"date": "origin"})


def calendar_features(df):
    t = df["target_date"]
    df["dow"] = t.dt.dayofweek
    df["week_of_year"] = t.dt.isocalendar().week.astype(int)
    df["month"] = t.dt.month
    df["day_of_month"] = t.dt.day
    # Black Friday = day after the 4th Thursday of November
    nov1 = pd.to_datetime(t.dt.year.astype(str) + "-11-01")
    thanksgiving = nov1 + pd.to_timedelta((3 - nov1.dt.dayofweek) % 7 + 21, unit="D")
    df["is_black_friday_week"] = ((t - thanksgiving).dt.days.between(-2, 4)).astype(int)
    df["is_xmas_lull"] = ((t.dt.month == 12) & t.dt.day.between(24, 26)).astype(int)
    df["days_since_launch"] = (t - df["launch_date"]).dt.days.clip(-30, 2000)
    df["days_since_preorder"] = (t - df["preorder_date"]).dt.days.clip(-30, 400)
    df["is_preorder_day"] = (t == df["preorder_date"]).astype(int)
    df["is_launch_week"] = df["days_since_launch"].between(0, 6).astype(int)
    df["days_since_edition_launch"] = (t - EDITION_LAUNCH).dt.days.clip(-60, 400)
    df["is_limited_edition"] = df["is_limited_edition"].fillna(False).astype(int)
    return df


def build_rows(daily, stats, targets):
    """targets: DataFrame with sku, dc_id, origin, target_date (+ h). Returns feature frame."""
    attrs = daily.drop_duplicates(["sku", "dc_id"])[["sku", "dc_id", "category", "subcategory", "launch_date",
                                                     "preorder_date", "is_limited_edition"]]
    df = targets.merge(attrs, on=["sku", "dc_id"], how="left")
    df["h"] = (df["target_date"] - df["origin"]).dt.days
    df = df.merge(stats, on=["sku", "dc_id", "origin"], how="left")
    hist = daily[["sku", "dc_id", "date", "units"]]
    for lag in (364, 357):  # same weekday last year (and the week after)
        df["_d"] = df["target_date"] - pd.Timedelta(days=lag)
        df = df.merge(hist.rename(columns={"units": f"lag_{lag}", "date": "_d"}), how="left",
                      on=["sku", "dc_id", "_d"]).drop(columns="_d")
    return calendar_features(df)


def training_targets(daily, rng, max_h=90, cutoff=None):
    """One training row per observed (series, date), with a random horizon 1..max_h."""
    t = daily[["sku", "dc_id", "date", "units"]].rename(columns={"date": "target_date"})
    if cutoff is not None:
        t = t[t.target_date <= cutoff]
    t = t.assign(origin=t.target_date - pd.to_timedelta(rng.integers(1, max_h + 1, len(t)), unit="D"))
    first = daily.groupby(["sku", "dc_id"]).date.min().rename("first_date").reset_index()
    t = t.merge(first, on=["sku", "dc_id"])
    return t[t.origin >= t.first_date].drop(columns="first_date")


def forecast_targets(series, origin, horizon):
    """Every series x every day in (origin, origin + horizon]."""
    days = pd.date_range(origin + pd.Timedelta(days=1), periods=horizon, freq="D")
    grid = series[["sku", "dc_id"]].merge(pd.DataFrame({"target_date": days}), how="cross")
    return grid.assign(origin=origin)


def to_model_frame(X, levels):
    X = X[FEATURES].copy()
    for c in CAT_COLS:
        X[c] = pd.Categorical(X[c].astype(str), categories=levels[c])
    return X


class DemandForecaster(mlflow.pyfunc.PythonModel):
    """Tweedie LightGBM for expected daily units + quantile(0.9) LightGBM for the upper band."""

    def __init__(self, mean_model, p90_model, levels):
        self.mean_model = mean_model
        self.p90_model = p90_model
        self.levels = levels

    def predict(self, context, model_input, params=None):
        X = to_model_frame(model_input, self.levels)
        mean = np.clip(self.mean_model.predict(X), 0, None)
        p90 = np.maximum(np.clip(self.p90_model.predict(X), 0, None), mean)
        return pd.DataFrame({"forecast_units": mean, "forecast_p90": p90})
