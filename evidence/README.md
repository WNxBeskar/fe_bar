# Run evidence

Every file here is real output from the `fe-bar` FEVM workspace, captured on 2026-12-18 by
`scripts/capture_evidence.py`, which calls the Jobs API, the SQL Statement API, the Genie API and the Lakebase API.
Tokens are scrubbed and all data is synthetic.

## Read in this order

| # | File | What it proves |
|---|---|---|
| 1 | `01_generate_job_summary.txt`, `01_generate_generate.log` | Synthetic raw data generated into a UC Volume (646,052 order lines with injected DQ issues), then a full **Lakeflow** pipeline refresh succeeded |
| 2 | `sql/dq_expectations_latest_update.csv` | Lakeflow expectations dropped 1,248 null-SKU and 591 negative-qty lines; deduplication removed 6,397 duplicates |
| 3 | `sql/medallion_row_counts.csv`, `sql/uc_table_inventory.csv` | Bronze, silver and gold tables exist in **Unity Catalog** with comments |
| 4 | `sql/uc_lineage_into_gold.csv`, `sql/uc_grants_gold.csv` | UC lineage from bronze raw files to the reorder recommendations; app service principal grants |
| 5 | `02_forecast_train_job_summary.txt`, `02_forecast_train_train_forecast.log` | **ML**: LightGBM forecast trained, backtested (weekly WAPE 0.32, P90 coverage 0.90) and registered as `ml.demand_forecaster@champion` in UC |
| 6 | `02_forecast_train_score_forecast.log`, `02_forecast_train_reorder_calc.log` | 81,000 forecast rows for 900 series; reorder policy output by priority |
| 7 | `03_lakebase_setup_*` | **Lakebase**: Postgres decision table created; app role granted access to the synced table |
| 8 | `04_integrated_daily_run_*` | The integrated daily job: land planner decisions from Lakebase → refresh pipeline → score → reorder → sync to Lakebase (Delta 900 rows = Postgres 900 rows) |
| 9 | `sql/lakebase_serving_counts.csv`, `lakebase_and_app_status.json` | Synced table online in Lakebase; app running with SQL warehouse and Lakebase resources |
| 10 | `genie_answers.json` | **Genie**: 7 natural-language questions with generated SQL and result rows; the KPI questions are answered through the `gold_semantic` metric views |
| 11 | `app_logs.txt`, `sql/planner_decisions.csv` | **App**: planner decisions submitted in the app, written to Lakebase, then landed in `gold.reorder_approvals` |
| 12 | `05_semantic_retrain_run_*` | Full daily job with retrain (model v2), backtest written to `gold.forecast_backtest`, `build_semantic_layer` created the `gold_semantic` metric views and ran smoke queries |
| 13 | `sql/semantic_*.csv` | **Metric views** queried with `MEASURE()`: net sales / gross margin / lost sales / fill / burn by game system and faction (SM, AdMech…), weeks of supply, turns, DIO, excess, stockout probability and expected lost sales, actual vs forecast, supplier scorecard |
| 14 | `sql/reorder_summary_by_priority.csv`, `sql/reorder_top_critical.csv`, `sql/service_kpis_by_dc_last_90d.csv`, `sql/business_baseline_last_365d.csv`, `sql/inventory_cover_latest.csv` | Business outputs and baselines used in the deck |
