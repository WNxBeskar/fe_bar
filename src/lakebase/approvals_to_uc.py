"""Land operational decisions captured in Lakebase into Delta, so Genie, dashboards and the next forecast run see
what planners decided:

  app.reorder_approvals    -> gold.reorder_approvals          (append-only; idempotent MERGE on approval_id)
  hub.inventory_movements  -> gold.hub_inventory_movements    (current state snapshot)
  hub.factory_orders       -> gold.hub_factory_orders         (current state snapshot)
"""

import argparse
import os
import sys

from databricks.sdk import WorkspaceClient
from pyspark.sql import SparkSession

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:  # serverless spark_python_task runs the file without __file__; cwd is the file's folder
    HERE = os.getcwd()
sys.path.insert(0, HERE)
import pg  # noqa: E402

APPROVALS = ("approval_id STRING, recommendation_id STRING, sku STRING, dc_id STRING, as_of_date DATE, "
             "recommended_qty INT, approved_qty INT, decision STRING, planner STRING, comment STRING, "
             "decided_at TIMESTAMP")
SNAPSHOTS = {
    "inventory_movements": "Stock moves between DCs proposed and approved in the supply chain hub",
    "factory_orders": "Factory (purchase) orders proposed and approved in the supply chain hub",
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    a = p.parse_args()
    c = a.catalog
    spark = SparkSession.builder.getOrCreate()
    spark.sql(f"""CREATE TABLE IF NOT EXISTS {c}.gold.reorder_approvals ({APPROVALS})
                  COMMENT 'Planner decisions on reorder recommendations, captured in Lakebase by the app'""")

    w = WorkspaceClient()
    with pg.connect(w) as conn:
        def exists(t):
            return conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is not None

        if exists("app.reorder_approvals"):
            rows = conn.execute("""SELECT approval_id, recommendation_id, sku, dc_id, as_of_date, recommended_qty,
                                          approved_qty, decision, planner, comment, decided_at
                                   FROM app.reorder_approvals""").fetchall()
            print(f"Read {len(rows)} reorder decision(s) from Lakebase")
            if rows:
                spark.createDataFrame(rows, APPROVALS).createOrReplaceTempView("lakebase_approvals")
                m = spark.sql(f"""MERGE INTO {c}.gold.reorder_approvals t USING lakebase_approvals s
                                  ON t.approval_id = s.approval_id WHEN NOT MATCHED THEN INSERT *""").first()
                print(f"  landed {m['num_inserted_rows']} new decision(s)")

        for table, comment in SNAPSHOTS.items():
            if not exists(f"hub.{table}"):
                print(f"hub.{table} not created yet (run gw_lakebase_setup)")
                continue
            cur = conn.execute(f"SELECT * FROM hub.{table}")
            cols = [d.name for d in cur.description]
            rows = [tuple(float(v) if v.__class__.__name__ == "Decimal" else v for v in r) for r in cur.fetchall()]
            print(f"Read {len(rows)} row(s) from hub.{table}")
            if not rows:
                continue
            spark.createDataFrame(rows, cols).write.mode("overwrite").option("overwriteSchema", "true") \
                .saveAsTable(f"{c}.gold.hub_{table}")
            spark.sql(f"COMMENT ON TABLE {c}.gold.hub_{table} IS '{comment} (snapshot from Lakebase hub.{table})'")
            spark.sql(f"SELECT status, COUNT(*) AS n FROM {c}.gold.hub_{table} GROUP BY status ORDER BY status").show()


if __name__ == "__main__":
    main()
