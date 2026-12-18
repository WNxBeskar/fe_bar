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
MOVEMENT_COLS = ("movement_id STRING, sku STRING, origin_dc_id STRING, dest_dc_id STRING, mode STRING, units INT, "
                 "scenario STRING, status STRING, source STRING, ship_date DATE, eta DATE, est_freight_gbp DOUBLE, "
                 "est_handling_gbp DOUBLE, est_insurance_gbp DOUBLE, est_net_duty_gbp DOUBLE, est_fixed_gbp DOUBLE, "
                 "est_total_cost_gbp DOUBLE, lost_sales_avoided_gbp DOUBLE, lost_sales_created_gbp DOUBLE, "
                 "net_benefit_gbp DOUBLE, rationale STRING, notes STRING, proposed_by STRING, proposed_at TIMESTAMP, "
                 "approved_by STRING, approved_at TIMESTAMP, updated_by STRING, updated_at TIMESTAMP")
ORDER_COLS = ("order_id STRING, sku STRING, dc_id STRING, supplier_id STRING, units INT, unit_cost_gbp DOUBLE, "
              "order_date DATE, lead_time_days INT, promised_date DATE, status STRING, source STRING, rationale STRING, "
              "notes STRING, proposed_by STRING, proposed_at TIMESTAMP, approved_by STRING, approved_at TIMESTAMP, "
              "updated_by STRING, updated_at TIMESTAMP")
SNAPSHOTS = {  # hub table -> (Delta schema, comment)
    "inventory_movements": (MOVEMENT_COLS, "Stock moves between DCs proposed and approved in the supply chain hub"),
    "factory_orders": (ORDER_COLS, "Factory (purchase) orders proposed and approved in the supply chain hub"),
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

        for table, (schema, comment) in SNAPSHOTS.items():
            target = f"{c}.gold.hub_{table}"
            # always exists (possibly empty) so Genie and dashboards can reference it
            spark.sql(f"CREATE TABLE IF NOT EXISTS {target} ({schema}) "
                      f"COMMENT '{comment} (snapshot from Lakebase hub.{table})'")
            if not exists(f"hub.{table}"):
                print(f"hub.{table} not created yet (run gw_lakebase_setup)")
                continue
            names = [f.split()[0] for f in schema.split(", ")]
            rows = conn.execute(f"SELECT {', '.join(names)} FROM hub.{table}").fetchall()
            rows = [tuple(float(v) if v.__class__.__name__ == "Decimal" else v for v in r) for r in rows]
            spark.createDataFrame(rows, schema).write.mode("overwrite").saveAsTable(target)
            print(f"Landed {len(rows)} row(s) from hub.{table} into {target}")
            spark.sql(f"SELECT status, COUNT(*) AS n FROM {target} GROUP BY status ORDER BY status").show()

if __name__ == "__main__":
    main()
