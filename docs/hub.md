# Supply chain management hub (`gw-supply-hub`)

A Databricks App: FastAPI (`hub/app.py`, `hub/backend/`) serves a single-page UI (`hub/static/`, Alpine.js and
ECharts vendored, no build step). The REST contract is in [`hub/API.md`](../hub/API.md). The app resources are in
`resources/hub_app.yml`: the Lakebase `postgres` resource, the `databricks-claude-sonnet-5-5` serving endpoint
(CAN_QUERY) and the bundle's Genie space (CAN_RUN).

## Components

```mermaid
flowchart LR
  UI[Browser SPA<br/>Executive summary, Inventory,<br/>Stock moves, Factory orders,<br/>Assistant drawer] -->|/api/*| RC[routes_core.py]
  UI -->|/api/chat| RCH[routes_chat.py]
  RC --> SVC[service.py<br/>CRUD, transitions,<br/>human approval, audit]
  RCH --> AG[agent.py<br/>tool loop, max 8 rounds]
  AG --> SVC
  AG --> GN[genie.py] --> GS[Genie space]
  AG --> LLM[[Claude Sonnet 5.5<br/>serving endpoint]]
  SVC --> EN[engine.py<br/>projection, risk, E&O,<br/>recommenders]
  EN -->|10 min cache| LBS[(lakebase.* synced)]
  EN -->|recompute on any hub write| HUB[(hub.*)]
  SVC --> HUB
```

## Planning engine (`hub/backend/engine.py`)

```mermaid
flowchart TB
  base[Base data, cached 10 min<br/>inventory_position, demand_forecast, open POs,<br/>stock_move_costs, sku_dc_params, products] --> flows
  hubrows[hub.* rows, read fresh<br/>cache key = count + max updated_at] --> flows
  flows[Committed flows per SKU x DC x day<br/>+ open POs at promised date, overdue at as-of + 7<br/>+ Approved / Received factory orders at promised date<br/>- approved moves at origin on ship date<br/>+ approved moves at destination on ETA] --> sim
  sim[Daily simulation, 90 days<br/>avail = on_hand + inbound<br/>sold = min avail, demand<br/>lost = demand - sold] --> out
  out[Per SKU x DC<br/>projected on hand d28 / d90, days of cover,<br/>stockout probability d14 / d28 normal approximation,<br/>lost units and lost sales x ASP,<br/>excess over 17 wks cover, obsolete stock]
```

### Movement recommender: never create lost sales unless more are avoided

```mermaid
flowchart TB
  A[SKU x DC with projected lost sales] --> B[each other DC as donor<br/>x each mode on the lane<br/>x quantities in case-pack steps, up to 40 steps]
  B --> C[ship = as-of + 1, ETA = ship + ceil transit days]
  C --> D[re-simulate donor and destination]
  D --> E["avoided = destination lost sales before - after<br/>created = donor lost sales after - before<br/>cost = max(min charge, fixed + freight) + handling + insurance + net duty"]
  E --> F{"created < avoided<br/>AND cost + created < avoided"}
  F -- no --> X[discard]
  F -- yes --> G[keep the option with the largest<br/>net benefit = avoided - created - cost]
  G --> H[skip SKU x lane pairs that already have a Proposed move]
```

Factory-order suggestions cover the lost sales that remain. They use the SKU's supplier and lead time from
`sku_dc_params`, round to case pack, and flag orders that land after the projected stockout.

## Human in the loop

```mermaid
sequenceDiagram
  autonumber
  actor P as Planner
  participant UI as Hub UI
  participant API as service.py
  participant EN as engine.py
  participant PG as Lakebase hub.*
  P->>UI: Create proposal (from a recommendation or manually)
  UI->>API: POST /api/movements/evaluate (live, as the form changes)
  API->>EN: evaluate against the committed state
  EN-->>UI: costs, avoided, created, net benefit, meets_rule
  UI->>API: POST /api/movements
  API->>PG: INSERT status=Proposed, proposed_by=user + audit row
  P->>UI: Approve (confirmation modal shows the economics)
  UI->>API: POST /api/movements/{id}/approve
  API->>API: require_human: X-Forwarded-Email present, not the assistant
  API->>EN: re-evaluate now (earlier approvals may have changed the picture)
  alt rule still holds
    API->>PG: UPDATE status=Approved, approved_by=user + audit (CHECK: approver not assistant)
    API-->>UI: 200 + new evaluation
    Note over EN: the hub write changes the cache key, so projections and recommendations recompute
  else rule now fails
    API-->>UI: 409 Blocked: avoided / created / cost
  end
```

**Status transitions**
- Movements: Proposed → Approved / Rejected (delete only while Proposed); Approved → In Transit → Received;
  Approved / In Transit → Cancelled.
- Factory orders: Proposed → Approved / Rejected; Approved → Received / Cancelled.
- Approved factory orders can still be edited (units, lead time, promised date), and each edit is audited.

## Assistant (`hub/backend/agent.py`)

```mermaid
sequenceDiagram
  actor U as User
  participant CH as /api/chat
  participant AG as agent loop
  participant LLM as Claude Sonnet 5.5
  participant T as tools
  U->>CH: messages
  CH->>AG: run(messages, user)
  loop up to 8 tool rounds
    AG->>LLM: messages + tool schemas
    LLM-->>AG: tool calls
    AG->>T: ask_genie / get_inventory / get_sku_detail / search_products /<br/>get_recommendations / evaluate_movement / list_pending
    AG->>T: propose_inventory_movement / propose_factory_order<br/>status=Proposed, source=Assistant, proposed_by="assistant (for user)"
    T-->>AG: results (15 rows / 6,000 chars max)
  end
  AG-->>U: reply + proposal cards + Genie tables
  Note over U,T: There is no approve or reject tool. Approval is a human button in the UI,<br/>and the database rejects an assistant approver.
```

`propose_inventory_movement` re-checks the lost-sales rule and refuses to queue a move that fails it. The system
prompt says the assistant only proposes, must never claim something was approved, and refuses approval requests.
The assistant reaches Genie through the SDK (`w.genie`), using the space id from the app's `genie-space` resource.

## Evidence

`scripts/hub_smoke_test.py` runs the loop end to end against the deployed app and live Lakebase:
recommendation, proposal, the assistant refusing to approve, human approval, recalculation, factory order edits,
the rule blocking a bad move, and cleanup. The transcript is in `evidence/hub/lifecycle_test.log`.
