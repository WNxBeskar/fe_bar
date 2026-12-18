# Operations: deploy, run, evidence, troubleshooting

## Deploy and run (bundle only)

```bash
databricks auth login --host https://<workspace> --profile fe-bar
export DATABRICKS_CONFIG_PROFILE=fe-bar          # target dev sets warehouse_id

databricks bundle validate
databricks bundle deploy
databricks bundle run gw_generate_mock_data      # landing files + full pipeline refresh (about 4 min)
databricks bundle run gw_forecast_and_reorder    # retrain=true by default (about 10 min); --params retrain=false to score only
databricks bundle run gw_lakebase_setup          # USE CATALOG + Lakebase DDL and grants for both apps
databricks bundle run gw_app
databricks bundle run gw_supply_hub
```

**First deploy into an empty workspace:**
1. `bundle deploy` creates everything except the Lakebase synced tables, which fail because `serving.*` doesn't
   exist yet.
2. Run `gw_generate_mock_data` and `gw_forecast_and_reorder`.
3. Run `bundle deploy` again to create the synced tables.
4. Run `gw_lakebase_setup` and both apps.

For another workspace, change `resources/lakebase.yml` → `postgres_databases.gw_ops.role` (the Postgres owner role)
and the `warehouse_id` variable.

**Single task:** `databricks bundle run gw_forecast_and_reorder --only build_serving_tables`.

## Generated artefacts

Regenerate these from code rather than editing them by hand:

| Artefact | Generator |
|---|---|
| `genie/supply_chain.geniespace.json` | `python3 src/genie/create_genie_space.py --write` |
| `dashboards/supply_chain_overview.lvdash.json` | `python3 src/dashboards/build_supply_chain_overview.py` |
| `docs/diagrams/lineage_*.mmd`, the lineage block in `docs/pipelines.md` | `python3 scripts/generate_lineage_docs.py` |
| `notebooks/architecture_and_docs.py` | `python3 scripts/build_docs_notebook.py` |

## Evidence capture

```bash
python3 scripts/capture_evidence.py sql --warehouse-id <wh>
python3 scripts/capture_evidence.py semantic --warehouse-id <wh>
python3 scripts/capture_evidence.py dashboard --warehouse-id <wh>
python3 scripts/capture_evidence.py job-logs --job gw_forecast_and_reorder --prefix 04_integrated_daily_run
python3 scripts/capture_evidence.py genie
python3 scripts/capture_evidence.py status
python3 scripts/hub_smoke_test.py
```

All output is text (`.log`, `.csv`, `.json`) under `evidence/`, indexed in `evidence/README.md`.

## Cost controls (POC)

- Lakebase Autoscaling scales to zero after **5 minutes** idle (0.5–2 CU).
- The daily job schedule is **paused**; run it on demand.
- All jobs, the pipeline and the warehouse are serverless. Apps keep running until stopped:
  `databricks apps stop gw-supply-hub`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| First hub request takes several seconds | Lakebase is waking from zero; the UI shows "waking the database" |
| `deployment lock` on `bundle deploy` | another deploy is running; wait and retry |
| Synced table missing rows | run `bundle run gw_forecast_and_reorder --only build_serving_tables+`; refresh_lakebase fails on any Delta / Postgres mismatch |
| App can't read a table | rerun `gw_lakebase_setup` (Postgres grants and USE CATALOG) and `bundle deploy` (schema grants) |
| `ModuleNotFoundError` in a job | serverless runs the file without `__file__`; the scripts fall back to the working directory for sibling imports |
| CLI JSON parse errors inside the repo | the CLI prints bundle hints when run inside a bundle folder; run account-level commands from another directory |
