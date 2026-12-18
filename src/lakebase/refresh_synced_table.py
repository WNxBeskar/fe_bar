"""Refresh the Lakebase synced table after reorder_calc rebuilds gold.reorder_recommendations.

Triggers the synced table's managed pipeline, waits for it, then reads the served table back from Postgres
to confirm the operational copy matches the Delta source.
"""

import argparse
import time
import uuid

import psycopg
from databricks.sdk import WorkspaceClient
from pyspark.sql import SparkSession

TERMINAL = {"COMPLETED", "FAILED", "CANCELED"}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--synced-table", required=True, help="catalog.schema.table of the synced table")
    p.add_argument("--instance", default="gw-lakebase")
    p.add_argument("--database", default="gw_ops")
    p.add_argument("--timeout-min", type=int, default=30)
    a = p.parse_args()

    w = WorkspaceClient()
    pipeline_id = w.database.get_synced_database_table(a.synced_table).data_synchronization_status.pipeline_id
    update_id = w.pipelines.start_update(pipeline_id).update_id
    print(f"Started sync pipeline {pipeline_id} update {update_id}")

    deadline = time.time() + a.timeout_min * 60
    while (state := w.pipelines.get_update(pipeline_id, update_id).update.state.value) not in TERMINAL:
        if time.time() > deadline:
            raise TimeoutError(f"Sync still {state} after {a.timeout_min} min")
        time.sleep(15)
    if state != "COMPLETED":
        raise RuntimeError(f"Sync update {update_id} finished {state}")
    status = w.database.get_synced_database_table(a.synced_table).data_synchronization_status
    print(f"Sync {state}; synced table state {status.detailed_state.value}")

    catalog, schema, table = a.synced_table.split(".")
    source = SparkSession.builder.getOrCreate().sql(f"SELECT COUNT(*) AS n FROM {catalog}.gold.{table}").first().n
    host = w.database.get_database_instance(a.instance).read_write_dns
    token = w.database.generate_database_credential(request_id=uuid.uuid4().hex, instance_names=[a.instance]).token
    with psycopg.connect(host=host, dbname=a.database, user=w.current_user.me().user_name, password=token,
                         sslmode="require") as conn:
        served = conn.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0]
        rows = conn.execute(f"""SELECT priority, count(*), sum(recommended_qty)
                                FROM {schema}.{table} GROUP BY 1 ORDER BY 1""").fetchall()
    print(f"Delta source rows: {source:,} | Lakebase {schema}.{table} rows: {served:,} | match: {source == served}")
    for priority, lines, units in rows:
        print(f"  {priority:<9} lines={lines:>5} units={units:>8}")
    if source != served:
        raise RuntimeError("Lakebase row count does not match the Delta source")


if __name__ == "__main__":
    main()
