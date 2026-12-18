"""Inject realistic bad records (0.1-3% of rows per entity) so the silver quarantine has something to catch.

Bad rows are appended as extra records, the way rejected EDI messages or broken extracts arrive alongside good
data, so the real business data is unchanged. Each defect has a rate and a mutation; entities with an id column
get a distinct id (`<id>-BAD<n>`) so a bad copy can never displace the real record during deduplication.
"""

import numpy as np
import pandas as pd

UNKNOWN_SKU = "GW-000-000"


def inject(rng, df, entity, defects, id_col=None):
    """defects: list of (name, rate, fn(frame) -> frame) with 0.001 <= rate <= 0.03."""
    extras, report = [], {}
    for k, (name, rate, fn) in enumerate(defects):
        assert 0.001 <= rate <= 0.03, f"{entity}.{name}: rate {rate} outside 0.1-3%"
        n = max(1, int(round(len(df) * rate))) if len(df) >= 100 else 1
        bad = fn(df.sample(n=min(n, len(df)), random_state=int(rng.integers(1e9))).copy())
        if id_col:
            bad[id_col] = [f"{v}-BAD{k}{i:05d}" for i, v in enumerate(bad[id_col].astype(str))]
        extras.append(bad)
        report[name] = len(bad)
    out = pd.concat([df, *extras], ignore_index=True)
    total = sum(report.values())
    print(f"  {entity} DQ: {report} -> {total} bad rows ({total / max(len(df), 1):.2%} of {len(df)})")
    return out


def shift_days(col, days):
    def fn(d):
        d[col] = (pd.to_datetime(d[col]) + pd.Timedelta(days=days)).dt.strftime("%Y-%m-%d")
        return d
    return fn


def set_value(col, value):
    def fn(d):
        d[col] = value
        return d
    return fn


def scale(col, factor):
    def fn(d):
        d[col] = d[col] * factor
        return d
    return fn


def negate(col):
    def fn(d):
        d[col] = -np.abs(d[col])
        return d
    return fn
