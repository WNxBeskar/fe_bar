# Governance and security

## Unity Catalog layout (`fe_bar_tinsley_catalog`)

```mermaid
flowchart LR
  vol[(bronze.raw_landing<br/>Volume)] --> bronze --> silver --> gold
  bronze --> quarantine
  gold --> gold_semantic
  silver --> gold_semantic
  gold --> serving --> lakebase
  gold --> ml
  style quarantine stroke:#d03b3b
```

| Schema | Contents | Who reads it |
|---|---|---|
| bronze | raw `<entity>_raw` streaming tables, the landing Volume | pipeline |
| silver | typed and conformed dims and facts, `dim_product` SCD2 | apps (SELECT), Genie |
| quarantine | rows that failed silver rules, with `_failed_rules` | data stewards only (no app grant) |
| gold | aggregates, forecasts, recommendations, landed decisions | apps (SELECT), Genie, dashboard |
| gold_semantic | metric views and conformed dims | apps (SELECT), Genie, dashboard |
| serving | Delta sources of the Lakebase synced tables | sync pipelines |
| lakebase | UC online views of the Postgres synced tables | (federated) |
| ml | `demand_forecaster` model (`@champion` alias) | jobs |

## Grants, all declared in the bundle

| Grant | Declared in |
|---|---|
| `USE SCHEMA`, `SELECT` on silver, gold and gold_semantic for **both app service principals** | `databricks.yml` (`grants` on each schema, principals resolved from `${resources.apps.<app>.service_principal_client_id}`) |
| `USE CATALOG` for both app service principals | `gw_lakebase_setup` task `uc_catalog_grants` (the catalog pre-exists outside the bundle) |
| Genie `CAN_RUN`, serving endpoint `CAN_QUERY`, SQL warehouse `CAN_USE` | app resources in `resources/app.yml` and `resources/hub_app.yml` |
| Postgres: SELECT on `lakebase.*`; read/write on `app.*` (reorder planner) or `hub.*` (hub) | `src/lakebase/setup_lakebase.py` (per-app grant lists) |

## Data quality

The quarantine pattern is described in [pipelines.md](pipelines.md). Bad rows are never silently dropped; they stay
queryable in `quarantine.<entity>` with the rules they failed, the source file and the time they were quarantined.

## Human approval controls

| Layer | Control |
|---|---|
| UI | approve and reject always open a confirmation modal showing the economics; a move that fails the rule can't be approved |
| API | `auth.require_human`: needs the platform's `X-Forwarded-Email` and rejects any actor containing "assistant" |
| Service | approval re-evaluates the move against the current committed state, and returns 409 if the lost-sales rule now fails |
| Assistant | no approve or reject tool; proposals are written as `source = 'Assistant'`, `proposed_by = 'assistant (for <user>)'` |
| Database | CHECK constraints require a non-assistant approver for any Approved / In Transit / Received row |
| Audit | every create, update, approve, reject and delete writes `hub.audit_log` with before and after JSON, in the same transaction |

## Data and secrets

- **Synthetic data only.** Games Workshop is an illustrative brand; there is no customer data.
- **Logistics and tariff rates are simulated** and illustrative. They are not customs advice.
- **No secrets in the repo.** Apps and jobs use OAuth (service principal or job identity), and Lakebase uses
  short-lived OAuth credentials. `scripts/capture_evidence.py` scrubs tokens from logs.
