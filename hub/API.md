# Supply chain hub: architecture and API contract

`gw-supply-hub` is a Databricks App: a FastAPI backend serves a single-page UI (`hub/static/`, no build step:
Alpine.js and ECharts vendored in `hub/static/vendor/`). All operational state is in **Lakebase Autoscaling**
(`projects/gw-supply`, database `gw_ops`). The endpoint scales to zero after 5 minutes idle, so the first request
after a pause takes a few seconds while it wakes.

| Postgres schema | Contents | Access (app service principal) |
|---|---|---|
| `lakebase.*` | synced from `serving.*` Delta tables: `products`, `dcs`, `inventory_position`, `sku_dc_params`, `demand_forecast`, `open_purchase_orders`, `stock_move_costs`, `suppliers`, `supplier_lead_times`, `reorder_recommendations`, `kpi_weekly` | SELECT |
| `hub.*` | `inventory_movements`, `factory_orders`, `audit_log` (DDL in `src/lakebase/setup_lakebase.py`) | SELECT / INSERT / UPDATE / DELETE |

The app reads and writes as its **service principal** (OAuth token from `w.postgres.generate_database_credential`).
The **acting user** comes from the `X-Forwarded-Email` header that Databricks Apps adds and is recorded in
`proposed_by` / `approved_by` / `updated_by` and `hub.audit_log`.

## Planning model (`hub/backend/engine.py`)

- **As-of date**: `max(snapshot_date)` in `lakebase.inventory_position` (the data's "today"). Horizon: 90 days, `d = 1..90`.
- **Demand**: `lakebase.demand_forecast` daily mean (`forecast_units`) and P90 (`forecast_p90`).
  Daily sigma = `(p90 - mean) / 1.2816`.
- **Committed supply**, counted in every projection:
  - open factory POs (`lakebase.open_purchase_orders.qty_open`), arriving on `promised_date`. Overdue POs arrive on as-of + 7.
  - `hub.factory_orders` with status `Approved`, arriving on `promised_date`.
  - `hub.inventory_movements` with status `Approved` or `In Transit`: `-units` at the origin on `ship_date`, `+units` at the destination on `eta`.
  - `Received` movements and orders are already in stock in the source systems after the next sync. Until then they count like `Approved`.
- **Simulation**, per SKU × DC per day: `avail = on_hand + inbound`, `sold = min(avail, demand)`,
  `lost = demand - sold`, `on_hand = avail - sold`. Lost sales £ = lost units × `asp_gbp` (`lakebase.inventory_position`).
- **Stockout risk at horizon h** (14, 28 and 90 days): `P(cum demand > on_hand0 + cum inbound)`, with the normal approximation
  `sigma_cum = sqrt(sum sigma_d^2)`. **Days of cover**: the first day projected on hand reaches 0.
- **E&O**:
  - excess = projected on hand at day 90 above 17 weeks of forward demand, valued at `unit_cost_gbp`
  - obsolete = on hand of `Last Chance to Buy` / `Discontinued` lines, valued at cost
- **Movement recommender**: for each SKU with projected lost sales at a DC, try every other DC as donor, every mode on
  the lane (`lakebase.stock_move_costs`, scenario selectable, default `Baseline`) and quantities in case-pack steps up to
  the donor's on hand. For each option:
  - ship date = as-of + 1, and `eta = ship + ceil(transit_days_mean)`
  - re-simulate donor and destination
  - `avoided` = destination lost sales £ before minus after
  - `created` = donor lost sales £ after minus before
  - `cost` = `max(min_charge_gbp, fixed_cost_per_move_total_gbp + units × freight)` + `units × (handling + insurance + net duty)`

  **Rule: recommend only if `created < avoided` and `cost + created < avoided`.** Pick the option with the largest
  `net_benefit = avoided - created - cost`. Skip SKU × lane pairs that already have a `Proposed` movement.
  Recompute after every write, so approvals change the next recommendation.
- **Factory order suggestions**: where projected lost sales remain after the best move (or no move qualifies), suggest
  `max(recommended_qty, shortfall)` rounded to case pack from `lakebase.sku_dc_params`. The order arrives at
  `as-of + lead_time_days` and shows the lost sales it avoids; if it lands after the projected stockout, it is flagged.

## REST API (JSON; prefix `/api`)

| Method & path | Purpose |
|---|---|
| `GET /api/me` | `{email, display_name}` of the acting user |
| `GET /api/meta` | `{as_of, horizon_days, scenarios[], dcs[{dc_id,dc_name}], modes[], suppliers[]}` |
| `GET /api/products?q=` | SKU search: `[{sku, product_name, game_system, faction_abbrev, case_pack, unit_cost_gbp}]` (max 50) |
| `GET /api/executive?scenario=` | executive summary (shape below) |
| `GET /api/inventory?dc=&q=&risk=` | per SKU × DC rows: `on_hand, inbound_committed, projected_on_hand_d28, projected_on_hand_d90, days_of_cover, stockout_prob_d14, stockout_prob_d28, projected_lost_units_90, projected_lost_sales_gbp_90, excess_value_gbp, weeks_of_supply, abc_class, lifecycle_status, asp_gbp, unit_cost_gbp` |
| `GET /api/inventory/{sku}` | detail: positions at all DCs, daily projection per DC `[{dc_id, days:[{date, on_hand, inbound, demand, lost}]}]`, open POs, hub orders and movements for the SKU, lane costs from each DC |
| `GET /api/recommendations?scenario=&limit=` | `{movements:[{sku, product_name, origin_dc_id, dest_dc_id, mode, units, ship_date, eta, cost:{freight, handling, insurance, net_duty, fixed, total}, lost_sales_avoided_gbp, lost_sales_created_gbp, net_benefit_gbp, dest_stockout_date, rationale}], factory_orders:[{sku, dc_id, supplier_id, units, lead_time_days, eta, arrives_after_stockout, lost_sales_avoided_gbp, order_value_gbp, rationale}]}` |
| `POST /api/movements/evaluate` | body `{sku, origin_dc_id, dest_dc_id, mode, units, ship_date?, scenario?}` returns the same economics as a recommendation (no write) |
| `GET /api/movements?status=` | list `hub.inventory_movements` |
| `POST /api/movements` | create `Proposed`; body as evaluate plus `{source: "User"\|"Recommender", notes?}`. The server computes costs and benefit |
| `PATCH /api/movements/{id}` | edit units / mode / ship date / scenario while `Proposed` (recomputes economics); `notes` at any status; or set status `In Transit` / `Received` / `Cancelled` (Approved -> In Transit -> Received; Approved or In Transit -> Cancelled) |
| `POST /api/movements/{id}/approve` and `/reject` | human only (below) |
| `DELETE /api/movements/{id}` | only while `Proposed` |
| `GET /api/factory-orders?status=` | list `hub.factory_orders` |
| `POST /api/factory-orders` | body `{sku, dc_id, supplier_id?, units, lead_time_days?, order_date?, notes?, source}`. Supplier, lead time and unit cost default from `lakebase.sku_dc_params` / `products`; `promised_date = order_date + lead_time_days` |
| `PATCH /api/factory-orders/{id}` | edit units / lead time / promised date / order date / supplier / notes while `Proposed` or `Approved` (audited; approved edits move the projection); status `Received` / `Cancelled` (from Approved) |
| `POST /api/factory-orders/{id}/approve` and `/reject`; `DELETE /api/factory-orders/{id}` | as movements |
| `GET /api/audit?entity=&entity_id=` | audit trail |
| `POST /api/chat` | body `{messages:[{role, content}]}` returns `{reply, proposals:[{kind:"movement"\|"factory_order", id, summary}], genie:[{question, sql, columns, rows}]}` |

**Human in the loop.**
- `approve` and `reject` require a real user identity: the `X-Forwarded-Email` header must be present, and the
  assistant is never the actor.
- The assistant's tools can create `Proposed` rows only, with `source = 'Assistant'` and
  `proposed_by = 'assistant (for <user>)'`. There is no approve tool.
- The database also rejects an approved row whose approver is empty or the assistant (see `setup_lakebase.py`).

Errors: `{detail}` with HTTP 400 for validation, 404 for an unknown id or SKU, and 409 for invalid state transitions or
an approval blocked by the rule.

Movement and order responses from create and approve include `evaluation` (the movement economics, with `meets_rule`) or
`impact` (an order's lost sales avoided). Recommendations are evaluated independently against the committed state:
several may draw on the same donor stock, so after one is approved the rest are recomputed. Only `Proposed` rows can
be deleted; `Rejected` and `Cancelled` rows stay as history and don't affect projections.

### `GET /api/executive`
```json
{"as_of": "...", "kpis": {"inventory_value_gbp", "inventory_units", "inbound_committed_units", "inbound_committed_value_gbp",
   "projected_lost_sales_gbp_90", "projected_lost_sales_gbp_90_with_proposals", "lines_high_risk_d28",
   "excess_value_gbp", "obsolete_value_gbp", "pending_approvals", "fill_rate_last_4w", "otif_last_4w"},
 "fill_rate_weekly": [{"week", "dc_id", "fill_rate", "otif_rate"}],
 "projected_position_by_dc": [{"date", "dc_id", "on_hand_units", "on_hand_value_gbp"}],
 "projected_lost_sales_weekly": [{"week", "dc_id", "lost_sales_gbp"}],
 "risk_by_dc": [{"dc_id", "lines_high_risk_d28", "projected_lost_sales_gbp_90", "excess_value_gbp", "obsolete_value_gbp"}],
 "top_risks": [ inventory rows, top 15 by projected_lost_sales_gbp_90 ],
 "top_recommendations": [ top 5 movements ],
 "pending": [ proposed movements and orders awaiting approval ]}
```
