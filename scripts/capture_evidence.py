"""Capture readable run evidence into evidence/: SQL results (CSV), job task logs, Genie answers, Lakebase and
app status (JSON). Standard library only; uses the Databricks CLI.

  python3 scripts/capture_evidence.py sql      --warehouse-id <id>
  python3 scripts/capture_evidence.py semantic --warehouse-id <id>
  python3 scripts/capture_evidence.py dashboard --warehouse-id <id>
  python3 scripts/capture_evidence.py job-logs --job gw_forecast_and_reorder --prefix 02_forecast
  python3 scripts/capture_evidence.py genie    [--space-id <id>]
  python3 scripts/capture_evidence.py status
"""

import argparse
import csv
import json
import re
import subprocess
import time
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent.parent / "evidence"
TOKEN_RE = re.compile(r"(dapi[0-9a-f]{20,}|eyJ[\w-]{20,}\.[\w-]+\.[\w-]+)")  # scrub PATs / JWTs from logs
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

GENIE_QUESTIONS = [
    "Which A-class SKUs in Memphis are projected to stock out in the next 14 days?",
    "Total recommended order value by priority",
    "What was the fill rate by DC over the last 90 days?",
    "Which supplier has the worst on-time receipt rate into Sydney?",
    "Gross margin % by game system over the last 12 months",
    "Weeks of supply and weekly burn rate for AdMech by DC",
    "What are the expected lost sales from stockout risk by DC?",
    "How does the US 25% tariff scenario change the cost of moving 40k stock into Memphis?",
]


def cli(profile, *args, body=None, raw=False):
    cmd = ["databricks", *args, "--profile", profile]
    if body is not None:
        cmd += ["--json", json.dumps(body)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode:
        raise RuntimeError(f"{' '.join(args[:3])} failed: {res.stderr.strip()[:500]}")
    return res.stdout if raw else (json.loads(res.stdout) if res.stdout.strip() else {})


def write(name, text):
    path = EVIDENCE / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TOKEN_RE.sub("<redacted>", ANSI_RE.sub("", text)))
    print(f"  wrote {path.relative_to(EVIDENCE.parent)}")


def run_sql(profile, warehouse_id, statement):
    r = cli(profile, "api", "post", "/api/2.0/sql/statements",
            body={"warehouse_id": warehouse_id, "statement": statement, "wait_timeout": "50s",
                  "disposition": "INLINE", "format": "JSON_ARRAY", "row_limit": 200})
    while r["status"]["state"] in ("PENDING", "RUNNING"):
        time.sleep(3)
        r = cli(profile, "api", "get", f"/api/2.0/sql/statements/{r['statement_id']}")
    if r["status"]["state"] != "SUCCEEDED":
        raise RuntimeError(r["status"].get("error", {}).get("message", r["status"]["state"]))
    cols = [c["name"] for c in r.get("manifest", {}).get("schema", {}).get("columns", [])]
    return cols, r.get("result", {}).get("data_array", []) or []


def to_csv(cols, rows):
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    w.writerows(rows)
    return buf.getvalue()


def bundle_ids(profile):
    s = cli(profile, "bundle", "summary", "-o", "json")["resources"]
    return {k: v["id"] for group in s.values() for k, v in group.items() if isinstance(v, dict) and "id" in v}


QUARANTINE_TABLES = {  # quarantine table -> bronze source
    "dim_product": "products", "dim_customer": "customers", "fct_order_line": "sales_orders",
    "fct_shipment": "shipments", "fct_inventory_daily": "inventory_snapshots", "fct_purchase_order": "purchase_orders",
    "fct_po_receipt": "po_receipts", "dim_transfer_lane": "transfer_lanes", "dim_tariff": "tariff_schedule",
    "fct_stock_transfer": "stock_transfers",
}


def sql_queries(c, pipeline_id):
    return {
        "uc_table_inventory": f"""
            SELECT table_schema, table_name, table_type, comment
            FROM {c}.information_schema.tables
            WHERE table_schema IN ('bronze', 'silver', 'gold') ORDER BY 1, 2""",
        "dq_expectations_latest_update": f"""
            WITH ev AS (SELECT * FROM event_log('{pipeline_id}')),
            latest AS (SELECT origin.update_id FROM ev WHERE event_type = 'create_update'
                       ORDER BY timestamp DESC LIMIT 1),
            exp AS (
              SELECT explode(from_json(details:flow_progress:data_quality:expectations,
                     'array<struct<name:string,dataset:string,passed_records:bigint,failed_records:bigint>>')) e
              FROM ev WHERE event_type = 'flow_progress' AND origin.update_id = (SELECT update_id FROM latest)
                AND details:flow_progress:data_quality:expectations IS NOT NULL)
            SELECT e.dataset, e.name AS expectation, SUM(e.passed_records) AS passed, SUM(e.failed_records) AS failed
            FROM exp GROUP BY 1, 2 ORDER BY failed DESC, 1, 2""",
        "dq_quarantine_by_rule": " UNION ALL ".join(
            f"""SELECT '{t}' AS entity, rule, COUNT(*) AS quarantined_rows,
                       (SELECT COUNT(*) FROM {c}.bronze.{b}_raw) AS bronze_rows,
                       ROUND(COUNT(*) / (SELECT COUNT(*) FROM {c}.bronze.{b}_raw), 5) AS share_of_bronze
                FROM {c}.quarantine.{t} LATERAL VIEW explode(_failed_rules) r AS rule GROUP BY rule"""
            for t, b in QUARANTINE_TABLES.items()) + " ORDER BY entity, quarantined_rows DESC",
        "medallion_row_counts": " UNION ALL ".join(
            f"SELECT '{t}' AS table_name, COUNT(*) AS row_count FROM {c}.{t}" for t in [
                "bronze.sales_orders_raw", "silver.fct_order_line", "silver.fct_shipment", "silver.fct_inventory_daily",
                "silver.fct_purchase_order", "silver.dim_product", "gold.daily_demand_sku_dc",
                "gold.inventory_position", "gold.demand_forecast", "gold.reorder_recommendations"]),
        "reorder_summary_by_priority": f"""
            SELECT priority, COUNT(*) AS lines, SUM(recommended_qty) AS units,
                   ROUND(SUM(recommended_qty * unit_cost_gbp)) AS order_value_gbp
            FROM {c}.gold.reorder_recommendations WHERE reorder_flag GROUP BY 1
            ORDER BY CASE priority WHEN 'Critical' THEN 1 WHEN 'High' THEN 2 WHEN 'Medium' THEN 3 ELSE 4 END""",
        "reorder_top_critical": f"""
            SELECT dc_id, sku, product_name, abc_xyz, qty_on_hand, inventory_position, reorder_point, safety_stock,
                   forecast_daily_demand, days_of_supply, projected_stockout_date, lead_time_days, recommended_qty,
                   ROUND(recommended_qty * unit_cost_gbp) AS order_value_gbp
            FROM {c}.gold.reorder_recommendations WHERE priority = 'Critical'
            ORDER BY projected_stockout_date, order_value_gbp DESC LIMIT 20""",
        # Baselines for the business case (deck): lost sales from unfilled demand and stock cover
        "business_baseline_last_365d": f"""
            WITH k AS (SELECT * FROM {c}.gold.kpi_service_daily
                       WHERE date > (SELECT DATE_SUB(MAX(date), 365) FROM {c}.gold.kpi_service_daily))
            SELECT dc_id, SUM(units_ordered) AS units_ordered, SUM(units_shipped) AS units_shipped,
                   ROUND(SUM(units_shipped) / SUM(units_ordered), 4) AS unit_fill_rate,
                   ROUND(SUM(revenue_gbp)) AS revenue_gbp,
                   ROUND((SUM(units_ordered) - SUM(units_shipped)) * SUM(revenue_gbp) / SUM(units_shipped)) AS unfilled_demand_gbp,
                   ROUND(SUM(skus_out_of_stock) / SUM(skus_stocked), 4) AS stockout_sku_day_share
            FROM k GROUP BY ROLLUP(dc_id) ORDER BY dc_id NULLS LAST""",
        "inventory_cover_latest": f"""
            SELECT CASE WHEN days_of_supply IS NULL THEN 'no forecast demand'
                        WHEN days_of_supply < 14 THEN '<14 days' WHEN days_of_supply < 60 THEN '14-60 days'
                        WHEN days_of_supply < 120 THEN '60-120 days' ELSE '120+ days (excess)' END AS cover_band,
                   COUNT(*) AS sku_dc_lines, SUM(qty_on_hand) AS units_on_hand,
                   ROUND(SUM(qty_on_hand * unit_cost_gbp)) AS on_hand_value_gbp_at_cost
            FROM {c}.gold.reorder_recommendations GROUP BY 1 ORDER BY MIN(COALESCE(days_of_supply, 1e9))""",
        "uc_grants_gold": f"SHOW GRANTS ON SCHEMA {c}.gold",
        "uc_lineage_into_gold": f"""
            SELECT DISTINCT source_table_full_name, target_table_full_name, entity_type
            FROM system.access.table_lineage
            WHERE target_table_catalog = '{c}' AND target_table_schema IN ('silver', 'gold')
              AND source_table_full_name IS NOT NULL ORDER BY 2, 1""",
        "lakebase_serving_counts": f"""
            SELECT 'gold.reorder_recommendations (Delta)' AS object, COUNT(*) AS rows FROM {c}.gold.reorder_recommendations
            UNION ALL SELECT 'planner.reorder_recommendations (Lakebase synced table, via UC)', COUNT(*)
              FROM {c}.planner.reorder_recommendations
            UNION ALL SELECT 'gold.reorder_approvals (Delta, landed by job)', COUNT(*) FROM {c}.gold.reorder_approvals""",
        "planner_decisions": f"""
            SELECT decision, planner, COUNT(*) AS lines, SUM(approved_qty) AS approved_units, MAX(decided_at) AS last_decision
            FROM {c}.gold.reorder_approvals GROUP BY 1, 2 ORDER BY 1""",
    }


def cmd_sql(a):
    ids = bundle_ids(a.profile)
    queries = sql_queries(a.catalog, ids["gw_medallion"])
    # KPI table columns come from the pipeline; average every *_rate column per DC
    cols, _ = run_sql(a.profile, a.warehouse_id, f"SELECT * FROM {a.catalog}.gold.kpi_service_daily LIMIT 0")
    date_col = next(c for c in cols if "date" in c)
    queries["service_kpis_by_dc_last_90d"] = f"""
        SELECT dc_id, {', '.join(f'ROUND(AVG({c}), 4) AS avg_{c}' for c in cols if c.endswith('_rate'))}
        FROM {a.catalog}.gold.kpi_service_daily
        WHERE {date_col} > (SELECT DATE_SUB(MAX({date_col}), 90) FROM {a.catalog}.gold.kpi_service_daily)
        GROUP BY dc_id ORDER BY dc_id"""
    for name, q in queries.items():
        if a.only and name not in a.only:
            continue
        try:
            cols, rows = run_sql(a.profile, a.warehouse_id, q)
            write(f"sql/{name}.csv", to_csv(cols, rows))
        except RuntimeError as e:
            print(f"  [skip] {name}: {e}")


def cmd_semantic(a):
    import sys
    sys.path.insert(0, str(EVIDENCE.parent / "src" / "semantic"))
    from build_metric_views import SMOKE_TESTS
    for name, q in SMOKE_TESTS.items():
        cols, rows = run_sql(a.profile, a.warehouse_id, q.format(c=a.catalog))
        write(f"sql/semantic_{name}.csv", to_csv(cols, rows))


def cmd_dashboard(a):
    import sys
    sys.path.insert(0, str(EVIDENCE.parent / "src" / "dashboards"))
    from build_supply_chain_overview import datasets
    for name, (_, q) in datasets(a.catalog).items():
        cols, rows = run_sql(a.profile, a.warehouse_id, q)
        write(f"dashboard/{name}.csv", to_csv(cols, rows))


def cmd_job_logs(a):
    job_id = bundle_ids(a.profile)[a.job]
    run_id = a.run_id or cli(a.profile, "jobs", "list-runs", "--job-id", str(job_id), "--limit", "1",
                             "-o", "json")[0]["run_id"]
    run = cli(a.profile, "jobs", "get-run", str(run_id), "-o", "json")
    lines = [f"job: {run['run_name']}  run_id: {run_id}  state: {run['state'].get('result_state')}",
             f"start: {time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(run['start_time'] / 1000))} UTC"]
    for t in sorted(run["tasks"], key=lambda t: t.get("start_time", 0)):
        st = t["state"]
        secs = (t.get("execution_duration") or 0) / 1000
        lines.append(f"  task {t['task_key']:<24} {st.get('result_state', st.get('life_cycle_state')):<10} {secs:7.0f}s")
    write(f"{a.prefix}_job_summary.txt", "\n".join(lines) + "\n")
    for t in run["tasks"]:
        if "pipeline_task" in t or "condition_task" in t:
            continue
        out = cli(a.profile, "jobs", "get-run-output", str(t["run_id"]), "-o", "json")
        text = (out.get("logs") or "") + ("\nERROR: " + out["error"] if out.get("error") else "")
        if text.strip():
            write(f"{a.prefix}_{t['task_key']}.log", text)


def bundle_genie_space_id(profile):
    s = cli(profile, "bundle", "summary", "-o", "json")["resources"]
    return s["genie_spaces"]["supply_chain"]["id"]


def cmd_genie(a):
    a.space_id = a.space_id or bundle_genie_space_id(a.profile)
    results = []
    for q in GENIE_QUESTIONS:
        r = cli(a.profile, "api", "post", f"/api/2.0/genie/spaces/{a.space_id}/start-conversation",
                body={"content": q})
        conv, msg = r["conversation_id"], r["message_id"]
        path = f"/api/2.0/genie/spaces/{a.space_id}/conversations/{conv}/messages/{msg}"
        for _ in range(60):
            m = cli(a.profile, "api", "get", path)
            if m["status"] in ("COMPLETED", "FAILED", "CANCELLED"):
                break
            time.sleep(5)
        entry = {"question": q, "status": m["status"]}
        for att in m.get("attachments") or []:
            if "text" in att:
                entry["answer_text"] = att["text"]["content"]
            if "query" in att:
                entry["generated_sql"] = att["query"]["query"]
                entry["sql_description"] = att["query"].get("description")
                res = cli(a.profile, "api", "get", f"{path}/attachments/{att['attachment_id']}/query-result")
                sr = res.get("statement_response", {})
                cols = [c["name"] for c in sr.get("manifest", {}).get("schema", {}).get("columns", [])]
                entry["result_columns"] = cols
                entry["result_rows"] = (sr.get("result", {}).get("data_array") or [])[:15]
        results.append(entry)
        print(f"  [{m['status']}] {q}")
    write("genie_answers.json", json.dumps(results, indent=2))


SYNCED_TABLES = ["products", "dcs", "inventory_position", "sku_dc_params", "demand_forecast", "open_purchase_orders",
                 "stock_move_costs", "suppliers", "supplier_lead_times", "reorder_recommendations", "kpi_weekly"]


def cmd_status(a):
    out = {}
    proj = cli(a.profile, "postgres", "get-project", "projects/gw-supply", "-o", "json")
    ep = cli(a.profile, "postgres", "get-endpoint", "projects/gw-supply/branches/production/endpoints/primary",
             "-o", "json")["status"]
    out["lakebase_project"] = {"name": proj["name"], "pg_version": proj["status"].get("pg_version"),
                               "default_endpoint_settings": proj["status"].get("default_endpoint_settings"),
                               "endpoint": {k: ep.get(k) for k in ("current_state", "autoscaling_limit_min_cu",
                                                                   "autoscaling_limit_max_cu", "endpoint_type")}}
    out["synced_tables"] = []
    for t in SYNCED_TABLES:
        st = cli(a.profile, "postgres", "get-synced-table", f"synced_tables/{a.catalog}.lakebase.{t}", "-o", "json")
        stat = st.get("status", {})
        out["synced_tables"].append({"synced_table": st["synced_table_id"], "state": stat.get("detailed_state"),
                                     "last_sync_end": stat.get("last_sync", {}).get("sync_end_time")})
    out["apps"] = []
    for name in ("gw-reorder-planner", "gw-supply-hub"):
        app = cli(a.profile, "apps", "get", name, "-o", "json")
        out["apps"].append({"name": app["name"], "url": app.get("url"), "app_status": app.get("app_status"),
                            "compute_status": app.get("compute_status"),
                            "resources": [r["name"] for r in app.get("resources", [])]})
    write("lakebase_and_app_status.json", json.dumps(out, indent=2, default=str))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["sql", "semantic", "dashboard", "job-logs", "genie", "status"])
    p.add_argument("--profile", default="fe-bar")
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--warehouse-id")
    p.add_argument("--job")
    p.add_argument("--run-id")
    p.add_argument("--prefix", default="run")
    p.add_argument("--space-id", help="Genie space; defaults to the bundle-managed genie_spaces.supply_chain")
    p.add_argument("--only", nargs="*")
    a = p.parse_args()
    {"sql": cmd_sql, "semantic": cmd_semantic, "dashboard": cmd_dashboard, "job-logs": cmd_job_logs, "genie": cmd_genie,
     "status": cmd_status}[a.step](a)


if __name__ == "__main__":
    main()
