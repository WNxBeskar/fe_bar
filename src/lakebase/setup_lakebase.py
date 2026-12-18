"""One-time Lakebase setup after `bundle deploy`: create the planner decision table and grant the app's
service principal access to it and to the synced recommendations table.

Runs as the gw_lakebase_setup serverless job (`databricks bundle run gw_lakebase_setup`), or locally with
`pip install "psycopg[binary]>=3.2" databricks-sdk` and `--profile <name>`.
"""

import argparse
import uuid

import psycopg
from databricks.sdk import WorkspaceClient

DDL = """
CREATE SCHEMA IF NOT EXISTS app;
CREATE TABLE IF NOT EXISTS app.reorder_approvals (
  approval_id       text PRIMARY KEY,
  recommendation_id text NOT NULL,
  sku               text NOT NULL,
  dc_id             text NOT NULL,
  as_of_date        date NOT NULL,
  recommended_qty   integer NOT NULL,
  approved_qty      integer NOT NULL,
  decision          text NOT NULL CHECK (decision IN ('Approved', 'Rejected')),
  planner           text NOT NULL,
  comment           text,
  decided_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS reorder_approvals_rec_idx ON app.reorder_approvals (recommendation_id, decided_at DESC);
COMMENT ON TABLE app.reorder_approvals IS 'Planner decisions written by the reorder planner app (OLTP system of record)';
"""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", help="CLI profile when running locally; omit inside a job")
    p.add_argument("--instance", default="gw-lakebase")
    p.add_argument("--database", default="gw_ops")
    p.add_argument("--app", default="gw-reorder-planner")
    a = p.parse_args()

    w = WorkspaceClient(profile=a.profile)
    inst = w.database.get_database_instance(a.instance)
    token = w.database.generate_database_credential(request_id=uuid.uuid4().hex, instance_names=[a.instance]).token
    sp = w.apps.get(a.app).service_principal_client_id
    print(f"Instance {a.instance} ({inst.state.value}) host {inst.read_write_dns}; app role {sp}")

    with psycopg.connect(host=inst.read_write_dns, dbname=a.database, user=w.current_user.me().user_name,
                         password=token, sslmode="require", autocommit=True) as conn:
        conn.execute(DDL)
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (sp,)).fetchone():
            # Normally created by the app's `database` resource; create it here if the app hasn't been deployed yet
            conn.execute("CREATE EXTENSION IF NOT EXISTS databricks_auth")
            conn.execute("SELECT databricks_create_role(%s, 'SERVICE_PRINCIPAL')", (sp,))
            print(f"  [OK] created Postgres role for {sp}")
        for stmt in [
            f'GRANT USAGE ON SCHEMA app, planner TO "{sp}"',
            f'GRANT SELECT, INSERT ON app.reorder_approvals TO "{sp}"',
            f'GRANT SELECT ON ALL TABLES IN SCHEMA planner TO "{sp}"',
            f'ALTER DEFAULT PRIVILEGES IN SCHEMA planner GRANT SELECT ON TABLES TO "{sp}"',
        ]:
            conn.execute(stmt)
            print(f"  [OK] {stmt}")
        for schema, table in [("planner", "reorder_recommendations"), ("app", "reorder_approvals")]:
            n = conn.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0]
            print(f"  {schema}.{table}: {n:,} rows")


if __name__ == "__main__":
    main()
