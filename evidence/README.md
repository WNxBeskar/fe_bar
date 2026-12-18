# Run evidence

Every file here is real output from the `fe-bar` FEVM workspace, captured on 2026-12-18 by
`scripts/capture_evidence.py`, which calls the Jobs API, the SQL Statement API, the Genie API and the Lakebase API.
Tokens are scrubbed and all data is synthetic.

**Build session (Claude Code) ID:** `ae3f25aa-bd84-4934-a915-fdc842ec9c06`; transcript in `transcript/`.

## Read in this order

| # | File | What it proves |
|---|---|---|
| 1 | `01_generate_job_summary.txt`, `01_generate_generate.log`, `01_generate_generate_logistics.log` | Synthetic raw data generated into a UC Volume, including simulated lane rate cards, tariff schedule and stock transfers. Every feed has 0.1–3% injected bad records, logged per defect type. A full **Lakeflow** pipeline refresh then succeeded |
| 2 | `sql/dq_quarantine_by_rule.csv`, `sql/dq_expectations_latest_update.csv` | **Quarantine**: failing rows routed to the `quarantine` schema by rule (unknown SKU, customer, supplier, order line or PO; non-positive qty; zero price; bad currency; delivery before ship; duty keyed as a percentage; negative freight; unknown mode), reconciled against the injected counts. Expectation pass/fail metrics come from the pipeline event log |
| 3 | `sql/medallion_row_counts.csv`, `sql/uc_table_inventory.csv` | Bronze, silver and gold tables exist in **Unity Catalog** with comments |
| 4 | `sql/uc_lineage_into_gold.csv`, `sql/uc_grants_gold.csv` | UC lineage from bronze raw files to the reorder recommendations; app service principal grants |
| 5 | `02_forecast_train_job_summary.txt`, `02_forecast_train_train_forecast.log` | **ML**: LightGBM forecast trained, backtested (weekly WAPE 0.32, P90 coverage 0.90) and registered as `ml.demand_forecaster@champion` in UC |
| 6 | `02_forecast_train_score_forecast.log`, `02_forecast_train_reorder_calc.log` | 81,000 forecast rows for 900 series; reorder policy output by priority |
| 7 | `03_lakebase_setup_*` | **Lakebase**: first setup run on the original provisioned instance. Superseded by Lakebase Autoscaling (rows 8–9) |
| 8 | `04_integrated_daily_run_*` | The integrated daily job: land decisions from Lakebase → refresh pipeline → score → reorder → metric views → serving tables → refresh all **11 Lakebase synced tables**, with every Postgres row count equal to its Delta source (`04_integrated_daily_run_refresh_lakebase.log`) |
| 9 | `lakebase_and_app_status.json`, `sql/lakebase_serving_counts.csv` | **Lakebase Autoscaling** project `gw-supply` (Postgres 17, 0.5–2 CU, `suspend_timeout_duration` 300s = scale to zero after 5 minutes), all 11 synced tables online, both apps running |
| 10 | `genie_answers.json` | **Genie**: 7 natural-language questions with generated SQL and result rows; the KPI questions are answered through the `gold_semantic` metric views |
| 11 | `app_logs.txt`, `sql/planner_decisions.csv` | **App**: planner decisions submitted in the app, written to Lakebase, then landed in `gold.reorder_approvals` |
| 12 | `05_semantic_retrain_run_*` | Full daily job with retrain (model v2), backtest written to `gold.forecast_backtest`, `build_semantic_layer` created the `gold_semantic` metric views and ran smoke queries |
| 13 | `sql/semantic_*.csv` | **Metric views** queried with `MEASURE()`: net sales / gross margin / lost sales / fill / burn by game system and faction (SM, AdMech…), weeks of supply, turns, DIO, excess, stockout probability and expected lost sales, actual vs forecast, supplier scorecard |
| 14 | `sql/semantic_move_cost_by_lane_mode_baseline.csv`, `sql/semantic_tariff_scenarios_into_memphis.csv`, `sql/semantic_logistics_spend_by_lane.csv`, `sql/semantic_speculative_move_admech_sydney_to_nottingham.csv` | **Stock moves and tariffs**: cost per unit by lane and mode, the effect of tariff scenarios on duty into Memphis, historical transfer spend vs quote, and a speculative rebalancing query |
| 15 | `sql/reorder_summary_by_priority.csv`, `sql/reorder_top_critical.csv`, `sql/service_kpis_by_dc_last_90d.csv`, `sql/business_baseline_last_365d.csv`, `sql/inventory_cover_latest.csv` | Business outputs and baselines used in the deck |
| 16 | `hub/lifecycle_test.log`, `hub/recommendations_sample.json`, `hub/executive_kpis.json` | **Supply chain hub** end to end against live Lakebase: a top recommendation that meets the rule (created < avoided, cost + created < avoided) is proposed; the assistant refuses to approve it; a human approves; projections at both DCs and the recommendations recalculate; a factory order is placed, approved and has its lead time edited (projected lost sales respond each time); a move that breaks the rule is blocked with a 409; cleanup returns the KPIs to baseline, and the audit trail is shown |
| 17 | `07_docs_notebook_job_summary.txt` | The documentation notebook's live checks ran successfully on serverless: UC lineage, quarantine by rule, serving Delta vs Lakebase counts, a metric view query, and the model `@champion` alias |
| 18 | `transcript/` | **Build transcript**: the full Claude Code session that produced this repo, plus the 5 parallel subagents it launched, as readable text logs (`transcript/README.md`). Secrets scrubbed, hidden reasoning and images removed. Generated by `scripts/export_transcript.py` |
