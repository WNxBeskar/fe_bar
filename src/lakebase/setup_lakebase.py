"""Lakebase setup (the gw_lakebase_setup job runs this after `bundle deploy`): create the operational tables the apps
write, and grant each app's service principal what it needs.

  app.reorder_approvals      reorder planner decisions (gw-reorder-planner)
  hub.inventory_movements    proposed / approved stock moves between DCs (gw-supply-hub)
  hub.factory_orders         proposed / approved factory (purchase) orders (gw-supply-hub)
  hub.audit_log              every create / update / approval, with before and after values

Human-in-the-loop is enforced in the database as well as the app: an Approved / In Transit / Received row needs an
approver, and the approver can never be the assistant.

Locally: `pip install "psycopg[binary]>=3.2" databricks-sdk` and pass `--profile <name>`.
"""

import argparse
import os
import sys

from databricks.sdk import WorkspaceClient

try:
    HERE = os.path.dirname(os.path.abspath(__file__))
except NameError:  # serverless spark_python_task runs the file without __file__; cwd is the file's folder
    HERE = os.getcwd()
sys.path.insert(0, HERE)
import pg  # noqa: E402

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

CREATE SCHEMA IF NOT EXISTS hub;
CREATE TABLE IF NOT EXISTS hub.inventory_movements (
  movement_id            text PRIMARY KEY DEFAULT ('MV-' || substr(md5(random()::text), 1, 10)),
  sku                    text NOT NULL,
  origin_dc_id           text NOT NULL,
  dest_dc_id             text NOT NULL CHECK (dest_dc_id <> origin_dc_id),
  mode                   text NOT NULL CHECK (mode IN ('Road', 'Sea', 'Air', 'Courier')),
  units                  integer NOT NULL CHECK (units > 0),
  scenario               text NOT NULL DEFAULT 'Baseline',
  status                 text NOT NULL DEFAULT 'Proposed'
                         CHECK (status IN ('Proposed', 'Approved', 'In Transit', 'Received', 'Rejected', 'Cancelled')),
  source                 text NOT NULL CHECK (source IN ('Recommender', 'Assistant', 'User')),
  ship_date              date NOT NULL,
  eta                    date NOT NULL CHECK (eta >= ship_date),
  est_freight_gbp        numeric(12, 2),
  est_handling_gbp       numeric(12, 2),
  est_insurance_gbp      numeric(12, 2),
  est_net_duty_gbp       numeric(12, 2),
  est_fixed_gbp          numeric(12, 2),
  est_total_cost_gbp     numeric(12, 2),
  lost_sales_avoided_gbp numeric(12, 2),
  lost_sales_created_gbp numeric(12, 2),
  net_benefit_gbp        numeric(12, 2),
  rationale              text,
  notes                  text,
  proposed_by            text NOT NULL,
  proposed_at            timestamptz NOT NULL DEFAULT now(),
  approved_by            text,
  approved_at            timestamptz,
  updated_by             text,
  updated_at             timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT mv_needs_human_approver CHECK (
    status NOT IN ('Approved', 'In Transit', 'Received')
    OR (approved_by IS NOT NULL AND approved_at IS NOT NULL AND approved_by NOT ILIKE '%assistant%'))
);
CREATE INDEX IF NOT EXISTS inventory_movements_sku_idx ON hub.inventory_movements (sku, status);

CREATE TABLE IF NOT EXISTS hub.factory_orders (
  order_id        text PRIMARY KEY DEFAULT ('FO-' || substr(md5(random()::text), 1, 10)),
  sku             text NOT NULL,
  dc_id           text NOT NULL,
  supplier_id     text NOT NULL,
  units           integer NOT NULL CHECK (units > 0),
  unit_cost_gbp   numeric(12, 2),
  order_date      date NOT NULL,
  lead_time_days  integer NOT NULL CHECK (lead_time_days > 0),
  promised_date   date NOT NULL CHECK (promised_date >= order_date),
  status          text NOT NULL DEFAULT 'Proposed'
                  CHECK (status IN ('Proposed', 'Approved', 'Received', 'Rejected', 'Cancelled')),
  source          text NOT NULL CHECK (source IN ('Recommender', 'Assistant', 'User')),
  rationale       text,
  notes           text,
  proposed_by     text NOT NULL,
  proposed_at     timestamptz NOT NULL DEFAULT now(),
  approved_by     text,
  approved_at     timestamptz,
  updated_by      text,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT fo_needs_human_approver CHECK (
    status NOT IN ('Approved', 'Received')
    OR (approved_by IS NOT NULL AND approved_at IS NOT NULL AND approved_by NOT ILIKE '%assistant%'))
);
CREATE INDEX IF NOT EXISTS factory_orders_sku_idx ON hub.factory_orders (sku, status);

CREATE TABLE IF NOT EXISTS hub.audit_log (
  audit_id   bigserial PRIMARY KEY,
  entity     text NOT NULL,
  entity_id  text NOT NULL,
  action     text NOT NULL,
  actor      text NOT NULL,
  at         timestamptz NOT NULL DEFAULT now(),
  before     jsonb,
  after      jsonb
);
CREATE INDEX IF NOT EXISTS audit_log_entity_idx ON hub.audit_log (entity, entity_id, at DESC);
"""

# app name -> privileges per schema
APP_GRANTS = {
    "gw-reorder-planner": [
        "GRANT USAGE ON SCHEMA app, lakebase TO {r}",
        "GRANT SELECT, INSERT ON app.reorder_approvals TO {r}",
        "GRANT SELECT ON ALL TABLES IN SCHEMA lakebase TO {r}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA lakebase GRANT SELECT ON TABLES TO {r}",
    ],
    "gw-supply-hub": [
        "GRANT USAGE ON SCHEMA hub, lakebase TO {r}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA hub TO {r}",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA hub TO {r}",
        "GRANT SELECT ON ALL TABLES IN SCHEMA lakebase TO {r}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA lakebase GRANT SELECT ON TABLES TO {r}",
    ],
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", help="CLI profile when running locally; omit inside a job")
    p.add_argument("--endpoint", default=pg.ENDPOINT)
    p.add_argument("--database", default=pg.DATABASE)
    p.add_argument("--apps", nargs="*", default=list(APP_GRANTS))
    a = p.parse_args()

    w = WorkspaceClient(profile=a.profile)
    with pg.connect(w, a.endpoint, a.database, autocommit=True) as conn:
        conn.execute(DDL)
        print("Created / verified schemas app, hub and their tables")
        for app_name in a.apps:
            try:
                sp = w.apps.get(app_name).service_principal_client_id
            except Exception as e:  # app not deployed yet
                print(f"  [skip] {app_name}: {e}")
                continue
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (sp,)).fetchone():
                print(f"  [skip] {app_name}: Postgres role {sp} not created yet (deploy the app's postgres resource)")
                continue
            for stmt in APP_GRANTS[app_name]:
                conn.execute(stmt.format(r=f'"{sp}"'))
                print(f"  [OK] {app_name}: {stmt.format(r=sp)}")
        for schema, table in [("lakebase", "inventory_position"), ("lakebase", "stock_move_costs"),
                              ("app", "reorder_approvals"), ("hub", "inventory_movements"), ("hub", "factory_orders")]:
            n = conn.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0]
            print(f"  {schema}.{table}: {n:,} rows")


if __name__ == "__main__":
    main()
