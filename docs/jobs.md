# Jobs and task DAGs

All jobs are bundle resources in `resources/*.job.yml` and `resources/lakebase.yml`. Python tasks run on
**serverless** environments (version 3) with their dependencies pinned in the job's `environments` block.

## `gw_forecast_and_reorder`: the daily run

`resources/forecast.job.yml`. The schedule is 05:00 Europe/London, **paused** for the POC. The `retrain` parameter
(default `"true"`) selects weekly retraining or daily scoring with the existing `@champion` model.

```mermaid
flowchart LR
  LA[land_approvals<br/>Lakebase app.* / hub.* to gold]:::lb
  RM[refresh_medallion<br/>pipeline update]:::pipe
  SR{should_retrain<br/>retrain != false}
  TF[train_forecast<br/>LightGBM mean + P90<br/>backtest, register @champion]:::ml
  SF[score_forecast<br/>90-day forecast]:::ml
  RC[reorder_calc<br/>SS / ROP / EOQ]:::ml
  SL[build_semantic_layer<br/>gold_semantic metric views]:::uc
  BS[build_serving_tables<br/>serving.* + PK checks]:::uc
  RL[refresh_lakebase<br/>11 synced tables, Delta = Postgres]:::lb
  RM --> SR
  SR -- true --> TF --> SF
  SR -- false --> SF
  SF --> RC --> SL --> BS --> RL
  classDef pipe stroke:#b08d57,stroke-width:2px
  classDef ml stroke:#eb6834,stroke-width:2px
  classDef uc stroke:#2a78d6,stroke-width:2px
  classDef lb stroke:#1baf7a,stroke-width:2px
```

`score_forecast` runs if **at least one** of its parents succeeds (`run_if: AT_LEAST_ONE_SUCCESS`), so it runs
whether or not training was skipped. `land_approvals` has no upstream task and runs in parallel.

| Task | Code | Writes |
|---|---|---|
| land_approvals | `src/lakebase/approvals_to_uc.py` | `gold.reorder_approvals` (MERGE), `gold.hub_inventory_movements`, `gold.hub_factory_orders` |
| refresh_medallion | pipeline `gw_medallion` | bronze, silver, quarantine, gold MVs |
| train_forecast | `src/ml/train_forecast.py` | MLflow run, `ml.demand_forecaster@champion`, `gold.forecast_backtest` |
| score_forecast | `src/ml/score_forecast.py` | `gold.demand_forecast` |
| reorder_calc | `src/ml/reorder_calc.py` | `gold.reorder_recommendations` |
| build_semantic_layer | `src/semantic/build_metric_views.py` | `gold_semantic.*` views and metric views, plus smoke queries |
| build_serving_tables | `src/serving/build_serving_tables.py` | `serving.*` (fails if a primary key is duplicated or null) |
| refresh_lakebase | `src/lakebase/refresh_synced_tables.py` | triggers the 11 synced-table pipelines, then compares Postgres with Delta |

## `gw_generate_mock_data`: full rebuild from scratch

```mermaid
flowchart LR
  G[generate<br/>generate_mock_data.py<br/>--clean]:::gen --> L[generate_logistics<br/>generate_logistics_data.py]:::gen --> P[run_medallion_pipeline<br/>full refresh]:::pipe
  classDef gen stroke:#8a9199,stroke-width:2px
  classDef pipe stroke:#b08d57,stroke-width:2px
```

## `gw_generate_logistics_data`: add or refresh the logistics feeds only

```mermaid
flowchart LR
  L[generate_logistics] --> R[refresh_medallion<br/>incremental]
```

## `gw_lakebase_setup`: app access setup

```mermaid
flowchart LR
  U[uc_catalog_grants<br/>USE CATALOG for both app SPs]
  S[setup<br/>Lakebase app.* / hub.* DDL<br/>per-app Postgres grants]
```

The two tasks are independent and run in parallel. Run this job after the first deploy, and again whenever an app's
service principal changes. Schema-level UC grants are declared on the bundle's schemas, so `bundle deploy`
applies them.

## `gw_docs_live_checks`: documentation notebook

Runs `notebooks/architecture_and_docs.py`, which is built from these docs by `scripts/build_docs_notebook.py`. It
checks UC lineage, quarantine counts by rule, serving Delta vs Lakebase row counts, a metric view query and the
model's `@champion` alias.

## Lakebase synced-table pipelines

The bundle creates each `postgres_synced_tables.lb_<table>` resource with its own managed snapshot pipeline.
`refresh_lakebase` starts all 11 in parallel and waits for them. See [lakebase.md](lakebase.md).

## Run order

```mermaid
sequenceDiagram
  autonumber
  participant Dev as Developer
  participant DAB as databricks bundle
  participant WS as Workspace
  Dev->>DAB: bundle deploy
  DAB->>WS: schemas + grants, pipeline, jobs, Lakebase project/db/synced tables, Genie, dashboard, apps
  Dev->>DAB: bundle run gw_generate_mock_data
  WS-->>WS: landing files, then full pipeline refresh
  Dev->>DAB: bundle run gw_forecast_and_reorder
  WS-->>WS: train, score, reorder, metric views, serving, Lakebase sync
  Dev->>DAB: bundle run gw_lakebase_setup
  WS-->>WS: USE CATALOG, Lakebase DDL and app grants
  Dev->>DAB: bundle run gw_app / gw_supply_hub
```

On a first deploy into an empty workspace, the synced tables fail until `serving.*` exists. Run the jobs, then
`bundle deploy` again (see [operations.md](operations.md)).
