"""Workspace setup steps the bundle doesn't own. Standard library only; uses the Databricks CLI.

  python3 scripts/workspace_setup.py catalog --profile fe-bar
  python3 scripts/workspace_setup.py grants  --profile fe-bar --warehouse-id <id> [--genie-space-id <id>]
"""

import argparse
import json
import subprocess
import time

APP_NAME = "gw-reorder-planner"


def cli(profile, *args, body=None):
    cmd = ["databricks", *args, "--profile", profile, "-o", "json"] if args[0] != "api" else \
          ["databricks", *args, "--profile", profile]
    if body is not None:
        cmd += ["--json", json.dumps(body)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode:
        raise RuntimeError(f"{' '.join(cmd[:4])}... failed: {res.stderr.strip()}")
    return json.loads(res.stdout) if res.stdout.strip() else {}


def run_sql(profile, warehouse_id, statement):
    r = cli(profile, "api", "post", "/api/2.0/sql/statements",
            body={"warehouse_id": warehouse_id, "statement": statement, "wait_timeout": "30s"})
    while r.get("status", {}).get("state") in ("PENDING", "RUNNING"):
        time.sleep(2)
        r = cli(profile, "api", "get", f"/api/2.0/sql/statements/{r['statement_id']}")
    state = r.get("status", {}).get("state")
    print(f"  [{state}] {statement}")
    if state != "SUCCEEDED":
        print(f"    {r.get('status', {}).get('error', {}).get('message')}")


def create_catalog(a):
    try:
        cli(a.profile, "catalogs", "create", a.catalog, "--comment", "Games Workshop supply chain reorder demo")
        print(f"Created catalog {a.catalog}")
    except RuntimeError as e:
        if "already exists" in str(e).lower():
            print(f"Catalog {a.catalog} already exists")
        else:
            raise


def grant_app(a):
    app = cli(a.profile, "apps", "get", APP_NAME)
    sp = app["service_principal_client_id"]
    print(f"App service principal: {sp}")
    c = a.catalog
    for stmt in [
        f"GRANT USE CATALOG ON CATALOG {c} TO `{sp}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.gold TO `{sp}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.silver TO `{sp}`",
        f"GRANT USE SCHEMA, SELECT ON SCHEMA {c}.gold_semantic TO `{sp}`",
    ]:
        run_sql(a.profile, a.warehouse_id, stmt)
    if a.genie_space_id:
        cli(a.profile, "api", "patch", f"/api/2.0/permissions/genie/{a.genie_space_id}",
            body={"access_control_list": [{"service_principal_name": sp, "permission_level": "CAN_RUN"}]})
        print(f"  Granted CAN_RUN on Genie space {a.genie_space_id}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["catalog", "grants"])
    p.add_argument("--profile", default="fe-bar")
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--warehouse-id")
    p.add_argument("--genie-space-id")
    a = p.parse_args()
    if a.step == "catalog":
        create_catalog(a)
    else:
        if not a.warehouse_id:
            p.error("--warehouse-id is required for grants")
        grant_app(a)


if __name__ == "__main__":
    main()
