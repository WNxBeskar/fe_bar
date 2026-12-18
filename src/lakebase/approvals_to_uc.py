"""Land planner decisions captured in Lakebase (app.reorder_approvals) into Delta gold.reorder_approvals,
so Genie, dashboards and the next forecast run see what planners approved or rejected.

Reads Postgres with a short-lived OAuth credential; idempotent MERGE on approval_id.
"""

import argparse
import uuid

import psycopg
from databricks.sdk import WorkspaceClient
from pyspark.sql import SparkSession

SCHEMA = ("approval_id STRING, recommendation_id STRING, sku STRING, dc_id STRING, as_of_date DATE, "
          "recommended_qty INT, approved_qty INT, decision STRING, planner STRING, comment STRING, decided_at TIMESTAMP")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--instance", default="gw-lakebase")
    p.add_argument("--database", default="gw_ops")
    a = p.parse_args()
    c = a.catalog
    spark = SparkSession.builder.getOrCreate()

    spark.sql(f"""CREATE TABLE IF NOT EXISTS {c}.gold.reorder_approvals ({SCHEMA})
                  COMMENT 'Planner decisions on reorder recommendations, captured in Lakebase by the app and landed here by the forecast job'""")

    w = WorkspaceClient()
    host = w.database.get_database_instance(a.instance).read_write_dns
    token = w.database.generate_database_credential(request_id=uuid.uuid4().hex, instance_names=[a.instance]).token
    with psycopg.connect(host=host, dbname=a.database, user=w.current_user.me().user_name, password=token,
                         sslmode="require") as conn:
        if not conn.execute("SELECT to_regclass('app.reorder_approvals')").fetchone()[0]:
            print("app.reorder_approvals not created yet (run gw_lakebase_setup); nothing to land")
            return
        rows = conn.execute("""SELECT approval_id, recommendation_id, sku, dc_id, as_of_date, recommended_qty,
                                      approved_qty, decision, planner, comment, decided_at
                               FROM app.reorder_approvals""").fetchall()
    print(f"Read {len(rows)} decision(s) from Lakebase app.reorder_approvals")
    if not rows:
        return

    spark.createDataFrame(rows, SCHEMA).createOrReplaceTempView("lakebase_approvals")
    m = spark.sql(f"""
    MERGE INTO {c}.gold.reorder_approvals t USING lakebase_approvals s ON t.approval_id = s.approval_id
    WHEN NOT MATCHED THEN INSERT *
    """).first()
    print(f"Landed {m['num_inserted_rows']} new decision(s) into {c}.gold.reorder_approvals")
    spark.sql(f"""SELECT decision, COUNT(*) AS lines, SUM(approved_qty) AS approved_units
                  FROM {c}.gold.reorder_approvals GROUP BY decision ORDER BY decision""").show()


if __name__ == "__main__":
    main()
