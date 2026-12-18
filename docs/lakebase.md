# Lakebase: operational serving

**Lakebase Autoscaling** project `gw-supply` (Postgres 17), branch `production`, endpoint `primary`, database
`gw_ops`. Defined in `resources/lakebase.yml`.

| Setting | Value | Why |
|---|---|---|
| `autoscaling_limit_min_cu` / `max_cu` | 0.5 / 2 | POC load |
| `suspend_timeout_duration` | **300s** | scale to zero after 5 minutes idle (cost control); the first request after a pause waits a few seconds for wake-up |
| owner role | `roles/clayton-tinsley` | the database owner; change it for another workspace |

## Schemas in `gw_ops`

```mermaid
erDiagram
  LAKEBASE_INVENTORY_POSITION ||--o{ LAKEBASE_DEMAND_FORECAST : "sku, dc_id"
  LAKEBASE_PRODUCTS ||--o{ LAKEBASE_INVENTORY_POSITION : sku
  LAKEBASE_PRODUCTS ||--o{ LAKEBASE_STOCK_MOVE_COSTS : sku
  LAKEBASE_DCS ||--o{ LAKEBASE_INVENTORY_POSITION : dc_id
  LAKEBASE_SUPPLIERS ||--o{ LAKEBASE_OPEN_PURCHASE_ORDERS : supplier_id
  LAKEBASE_PRODUCTS ||--o{ HUB_INVENTORY_MOVEMENTS : sku
  LAKEBASE_PRODUCTS ||--o{ HUB_FACTORY_ORDERS : sku
  HUB_INVENTORY_MOVEMENTS ||--o{ HUB_AUDIT_LOG : "entity_id"
  HUB_FACTORY_ORDERS ||--o{ HUB_AUDIT_LOG : "entity_id"
  HUB_INVENTORY_MOVEMENTS {
    text movement_id PK
    text sku
    text origin_dc_id
    text dest_dc_id
    text mode "Road Sea Air Courier"
    int units
    text status "Proposed Approved InTransit Received Rejected Cancelled"
    text source "Recommender Assistant User"
    date ship_date
    date eta
    numeric est_total_cost_gbp
    numeric lost_sales_avoided_gbp
    numeric lost_sales_created_gbp
    text proposed_by
    text approved_by "never the assistant"
  }
  HUB_FACTORY_ORDERS {
    text order_id PK
    text sku
    text dc_id
    text supplier_id
    int units
    date order_date
    int lead_time_days
    date promised_date
    text status "Proposed Approved Received Rejected Cancelled"
    text approved_by "never the assistant"
  }
  HUB_AUDIT_LOG {
    bigserial audit_id PK
    text entity
    text entity_id
    text action
    text actor
    jsonb before
    jsonb after
  }
```

| Schema | Tables | Written by |
|---|---|---|
| `lakebase` | products, dcs, inventory_position, sku_dc_params, demand_forecast, open_purchase_orders, stock_move_costs, suppliers, supplier_lead_times, reorder_recommendations, kpi_weekly | synced tables (read-only) |
| `hub` | inventory_movements, factory_orders, audit_log | supply chain hub (service principal) |
| `app` | reorder_approvals | reorder planner app (service principal) |

The DDL is in `src/lakebase/setup_lakebase.py`. The CHECK constraints `mv_needs_human_approver` and
`fo_needs_human_approver` reject any `Approved` / `In Transit` / `Received` row without an approver, or whose
approver is the assistant.

## Sync: Delta to Postgres

```mermaid
flowchart LR
  G[(gold / gold_semantic / silver)] --> BS[build_serving_tables<br/>CTAS + PK checks] --> SV[(serving.* Delta)]
  SV -->|postgres_synced_tables<br/>SNAPSHOT pipeline| PG[(gw_ops.lakebase.*)]
  SV -.->|UC online view| UCV[(catalog.lakebase.*)]
  RL[refresh_lakebase task] -->|start_update x11| PIPES[[11 sync pipelines]]
  PIPES --> PG
  RL -->|count Delta vs Postgres| CHECK{equal?}
```

Each synced table is a bundle resource (`synced_table_id: <catalog>.lakebase.<table>`, source
`<catalog>.serving.<table>`, primary key from `src/serving/build_serving_tables.py`, policy `SNAPSHOT`). The daily
job refreshes all of them and fails if any Postgres count differs from Delta
(`evidence/04_integrated_daily_run_refresh_lakebase.log`).

## Write-back: Postgres to Delta

`land_approvals` (`src/lakebase/approvals_to_uc.py`) reads `app.reorder_approvals`, `hub.inventory_movements` and
`hub.factory_orders` with an OAuth credential:
- `gold.reorder_approvals` is MERGEd (append-only).
- `gold.hub_*` are overwritten with the current state.

The Genie space and the dashboard can then query planner decisions.

## Connecting

```mermaid
sequenceDiagram
  participant App as App / job
  participant SDK as databricks-sdk (w.postgres)
  participant EP as Lakebase endpoint
  App->>SDK: get_endpoint(projects/gw-supply/.../endpoints/primary)
  SDK-->>App: hosts.host
  App->>SDK: generate_database_credential(endpoint)
  SDK-->>App: OAuth token (about 1 h)
  App->>EP: psycopg connect(user = SP client id or user email, password = token, sslmode=require)
  Note over EP: endpoint wakes from zero if suspended
```

- **Apps** get `PGHOST`, `PGDATABASE` and `PGUSER` from their `postgres` app resource. The hub's pool
  (`hub/backend/db.py`) mints a fresh token for every new connection, so token expiry never breaks a request.
- **Jobs** use `src/lakebase/pg.py`.
