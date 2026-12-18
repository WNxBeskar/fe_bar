"""Refresh the Lakebase synced tables after the serving tables are rebuilt, then check Postgres matches Delta.

Triggers every synced table's snapshot pipeline in parallel, waits for all of them, and compares row counts
between serving.<table> (Delta) and gw_ops.lakebase.<table> (Postgres).
"""

import argparse
import os
import sys
import time

from databricks.sdk import WorkspaceClient
from pyspark.sql import SparkSession

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:  # serverless spark_python_task runs the file without __file__; cwd is the file's folder
    HERE = os.getcwd()
sys.path.insert(0, HERE)
import pg  # noqa: E402

TERMINAL = {"COMPLETED", "FAILED", "CANCELED"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--tables", nargs="+", required=True)
    p.add_argument("--timeout-min", type=int, default=30)
    a = p.parse_args()

    w = WorkspaceClient()
    updates = {}
    for t in a.tables:
        pid = w.postgres.get_synced_table(name=f"synced_tables/{a.catalog}.lakebase.{t}").status.pipeline_id
        updates[t] = (pid, w.pipelines.start_update(pid).update_id)
        print(f"started {t:<24} pipeline {pid}")

    deadline, states = time.time() + a.timeout_min * 60, {}
    while len(states) < len(updates):
        for t, (pid, uid) in updates.items():
            if t not in states:
                st = w.pipelines.get_update(pid, uid).update.state.value
                if st in TERMINAL:
                    states[t] = st
        if time.time() > deadline:
            raise TimeoutError(f"sync still running for {sorted(set(updates) - set(states))}")
        time.sleep(10)

    spark = SparkSession.builder.getOrCreate()
    failed = [t for t, s in states.items() if s != "COMPLETED"]
    with pg.connect(w) as conn:
        for t in a.tables:
            delta = spark.table(f"{a.catalog}.serving.{t}").count()
            served = conn.execute(f"SELECT count(*) FROM lakebase.{t}").fetchone()[0]
            ok = states[t] == "COMPLETED" and delta == served
            print(f"{t:<24} {states[t]:<10} Delta {delta:>7,}  Postgres {served:>7,}  {'OK' if ok else 'MISMATCH'}")
            if not ok and t not in failed:
                failed.append(t)
    if failed:
        raise RuntimeError(f"Lakebase sync failed or mismatched: {failed}")


if __name__ == "__main__":
    main()
