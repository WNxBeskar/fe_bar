# Pipelines: Lakeflow medallion, quarantine and lineage

One **Lakeflow Spark Declarative Pipeline** (`resources/medallion.pipeline.yml`, serverless, triggered) builds bronze,
silver, gold and quarantine from files landed in the UC Volume `/Volumes/<catalog>/bronze/raw_landing/<entity>/`.
The source is `src/pipeline/{bronze,silver,gold}.py`.

```mermaid
flowchart LR
  subgraph landing[UC Volume raw_landing]
    F1[14 feeds<br/>CSV + NDJSON<br/>0.1-3% bad rows]
  end
  subgraph bronze[bronze - Auto Loader streaming tables]
    B[entity_raw<br/>all strings + _source_file, _ingest_ts]
  end
  subgraph silver[silver - typed, conformed]
    S[dims + facts<br/>dim_product SCD2 via AUTO CDC]
  end
  subgraph quarantine[quarantine - steward only]
    Q[entity + _failed_rules<br/>_source_file, _quarantined_at]
  end
  subgraph gold[gold - business ready]
    G[materialized views<br/>demand, inventory, lead times,<br/>ABC/XYZ, KPIs, burn, move costs]
  end
  F1 --> B --> STG{{staged view<br/>rules = expectations}}
  STG -- all rules pass, deduped --> S
  STG -- any rule fails --> Q
  S --> G
  style quarantine stroke:#d03b3b
```

## Bronze (`src/pipeline/bronze.py`)

Auto Loader (`cloudFiles`, schema evolution `rescue`) streams each feed into `bronze.<entity>_raw`. Every column stays
a string, exactly as delivered, plus `_source_file` and `_ingest_ts`.

| Feed | Format | Content |
|---|---|---|
| products | json | Product master CDC feed (price and lifecycle changes) |
| distribution_centers, suppliers, customers, release_calendar | json | Reference data |
| sales_orders, shipments, inventory_snapshots | csv | Order lines, shipped lines, end-of-day stock |
| purchase_orders, po_receipts | json | Factory POs and goods receipts |
| transfer_lanes, tariff_schedule, hs_classification | json | Simulated rate cards, tariffs by scenario, HS headings |
| stock_transfers | csv | Simulated historical inter-DC transfers |

## Silver and the quarantine pattern (`src/pipeline/silver.py`)

`quarantined_table()` builds three objects per entity:

```mermaid
flowchart LR
  BR[bronze.entity_raw] --> TY[typed columns<br/>try_cast, dual date formats]
  TY --> FK[referential flags<br/>known SKU, customer, supplier,<br/>order line, PO, DC]
  FK --> ST[(entity_staged<br/>temporary view<br/>@expect_all rules<br/>_failed_rules array)]
  ST -->|size = 0| DD[dropDuplicates on business key] --> SV[silver.entity]
  ST -->|size > 0| QV[quarantine.entity]
```

- **Rules are recorded as Lakeflow expectations** on the staged view. Pass and fail counts are in the event log
  (`evidence/sql/dq_expectations_latest_update.csv`). A NULL rule result counts as a failure.
- **Deduplication runs after the split**, so a bad copy of a record can never displace the good one.
- **Shipments and receipts are checked against the clean order lines and POs**: their referential checks read the
  other entity's staged view filtered to rows that passed.
- **`dim_product`** is an SCD Type 2 streaming table (`create_auto_cdc_flow`, sequenced by `updated_at`). Its
  quarantine is a streaming table fed from the same staged stream.

| Silver table | Quarantine rules |
|---|---|
| dim_product (SCD2) | valid_sku, valid_price, cost_below_price |
| dim_dc, dim_supplier, release_calendar | not-null keys, positive lead time, preorder before launch |
| dim_customer | valid_customer, known_home_dc |
| fct_order_line | valid_sku, known_sku, known_customer, valid_order_date, positive_qty, positive_price, valid_currency (+ warn: plausible_qty) |
| fct_shipment | valid_line, known_order_line (clean order lines only), positive_qty, delivered_after_ship |
| fct_inventory_daily | valid_key, known_sku, non_negative_stock |
| fct_purchase_order | valid_po, positive_qty, known_supplier, promised_after_order |
| fct_po_receipt | valid_receipt, known_po (clean POs only), positive_qty |
| dim_transfer_lane | valid_lane, valid_rate, valid_mode |
| dim_tariff | valid_tariff, valid_rate (0-1), valid_period; deduped on the business key |
| dim_hs_classification | valid_hs |
| fct_stock_transfer | valid_transfer, positive_units, valid_mode, known_sku, delivered_after_ship, non_negative_costs |

Injected versus caught counts reconcile one for one in `evidence/sql/dq_quarantine_by_rule.csv`, against the
generator logs in `evidence/01_generate_*.log`.

## Gold (`src/pipeline/gold.py`)

| Materialized view | Grain | Purpose |
|---|---|---|
| daily_demand_sku_dc | day × SKU × DC | units ordered and shipped, revenue (FX to GBP), stockout flag |
| inventory_position | SKU × DC (latest) | on hand + open PO units, next promised date, value at cost |
| supplier_lead_time_stats | supplier × DC × category | actual lead time mean, sd and P90, on-time receipt rate |
| abc_xyz_classification | SKU × DC | ABC by trailing-year revenue, XYZ by weekly CV |
| kpi_service_daily | day × DC | fill rate, OTIF, SKUs out of stock, inventory value |
| inventory_burn_daily | day × SKU × DC | stock, units shipped, trailing 4-week burn rate, COGS |
| stock_move_cost_matrix | scenario × SKU × lane × mode | per-unit freight, handling, insurance, destination duty, drawback, fixed cost per move |

The daily job writes `gold.demand_forecast`, `gold.forecast_backtest`, `gold.reorder_recommendations`,
`gold.reorder_approvals` and `gold.hub_*` (see [jobs.md](jobs.md)).

## Lineage (generated)

<!-- lineage:start (generated by scripts/generate_lineage_docs.py) -->

### Lakeflow medallion: bronze to silver to gold (and the ML job outputs)

57 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.

```mermaid
%% Lakeflow medallion: bronze to silver to gold (and the ML job outputs)
flowchart LR
  subgraph bronze[bronze]
    direction TB
    bronze_customers_raw["customers_raw"]
    bronze_distribution_centers_raw["distribution_centers_raw"]
    bronze_hs_classification_raw["hs_classification_raw"]
    bronze_inventory_snapshots_raw["inventory_snapshots_raw"]
    bronze_po_receipts_raw["po_receipts_raw"]
    bronze_products_raw["products_raw"]
    bronze_purchase_orders_raw["purchase_orders_raw"]
    bronze_release_calendar_raw["release_calendar_raw"]
    bronze_sales_orders_raw["sales_orders_raw"]
    bronze_shipments_raw["shipments_raw"]
    bronze_stock_transfers_raw["stock_transfers_raw"]
    bronze_suppliers_raw["suppliers_raw"]
    bronze_tariff_schedule_raw["tariff_schedule_raw"]
    bronze_transfer_lanes_raw["transfer_lanes_raw"]
  end
  style bronze fill:none,stroke:#b08d57,stroke-width:2px
  subgraph silver[silver]
    direction TB
    silver_dim_customer["dim_customer"]
    silver_dim_dc["dim_dc"]
    silver_dim_hs_classification["dim_hs_classification"]
    silver_dim_product["dim_product"]
    silver_dim_supplier["dim_supplier"]
    silver_dim_tariff["dim_tariff"]
    silver_dim_transfer_lane["dim_transfer_lane"]
    silver_fct_inventory_daily["fct_inventory_daily"]
    silver_fct_order_line["fct_order_line"]
    silver_fct_po_receipt["fct_po_receipt"]
    silver_fct_purchase_order["fct_purchase_order"]
    silver_fct_shipment["fct_shipment"]
    silver_fct_stock_transfer["fct_stock_transfer"]
    silver_release_calendar["release_calendar"]
  end
  style silver fill:none,stroke:#8a9199,stroke-width:2px
  subgraph gold[gold]
    direction TB
    gold_abc_xyz_classification["abc_xyz_classification"]
    gold_daily_demand_sku_dc["daily_demand_sku_dc"]
    gold_demand_forecast["demand_forecast"]
    gold_inventory_burn_daily["inventory_burn_daily"]
    gold_inventory_position["inventory_position"]
    gold_kpi_service_daily["kpi_service_daily"]
    gold_reorder_recommendations["reorder_recommendations"]
    gold_stock_move_cost_matrix["stock_move_cost_matrix"]
    gold_supplier_lead_time_stats["supplier_lead_time_stats"]
  end
  style gold fill:none,stroke:#c9a227,stroke-width:2px
  bronze_customers_raw --> silver_dim_customer
  bronze_customers_raw --> silver_fct_order_line
  bronze_customers_raw --> silver_fct_shipment
  bronze_distribution_centers_raw --> silver_dim_customer
  bronze_distribution_centers_raw --> silver_dim_dc
  bronze_hs_classification_raw --> silver_dim_hs_classification
  bronze_inventory_snapshots_raw --> silver_fct_inventory_daily
  bronze_po_receipts_raw --> silver_fct_po_receipt
  bronze_products_raw --> silver_dim_product
  bronze_products_raw --> silver_fct_inventory_daily
  bronze_products_raw --> silver_fct_order_line
  bronze_products_raw --> silver_fct_shipment
  bronze_products_raw --> silver_fct_stock_transfer
  bronze_purchase_orders_raw --> silver_fct_po_receipt
  bronze_purchase_orders_raw --> silver_fct_purchase_order
  bronze_release_calendar_raw --> silver_release_calendar
  bronze_sales_orders_raw --> silver_fct_order_line
  bronze_sales_orders_raw --> silver_fct_shipment
  bronze_shipments_raw --> silver_fct_shipment
  bronze_stock_transfers_raw --> silver_fct_stock_transfer
  bronze_suppliers_raw --> silver_dim_supplier
  bronze_suppliers_raw --> silver_fct_po_receipt
  bronze_suppliers_raw --> silver_fct_purchase_order
  bronze_tariff_schedule_raw --> silver_dim_tariff
  bronze_transfer_lanes_raw --> silver_dim_transfer_lane
  gold_abc_xyz_classification -.-> gold_reorder_recommendations
  gold_daily_demand_sku_dc --> gold_abc_xyz_classification
  gold_daily_demand_sku_dc --> gold_inventory_burn_daily
  gold_daily_demand_sku_dc --> gold_kpi_service_daily
  gold_daily_demand_sku_dc -.-> gold_reorder_recommendations
  gold_demand_forecast -.-> gold_reorder_recommendations
  gold_inventory_position -.-> gold_reorder_recommendations
  gold_supplier_lead_time_stats -.-> gold_reorder_recommendations
  silver_dim_dc -.-> gold_reorder_recommendations
  silver_dim_dc --> gold_stock_move_cost_matrix
  silver_dim_hs_classification --> gold_stock_move_cost_matrix
  silver_dim_product --> gold_inventory_burn_daily
  silver_dim_product --> gold_inventory_position
  silver_dim_product --> gold_kpi_service_daily
  silver_dim_product -.-> gold_reorder_recommendations
  silver_dim_product --> gold_stock_move_cost_matrix
  silver_dim_product --> gold_supplier_lead_time_stats
  silver_dim_supplier -.-> gold_reorder_recommendations
  silver_dim_supplier --> gold_supplier_lead_time_stats
  silver_dim_tariff --> gold_stock_move_cost_matrix
  silver_dim_transfer_lane --> gold_stock_move_cost_matrix
  silver_fct_inventory_daily --> gold_inventory_burn_daily
  silver_fct_inventory_daily --> gold_inventory_position
  silver_fct_inventory_daily --> gold_kpi_service_daily
  silver_fct_order_line --> gold_daily_demand_sku_dc
  silver_fct_order_line --> gold_kpi_service_daily
  silver_fct_po_receipt --> gold_inventory_position
  silver_fct_po_receipt --> gold_supplier_lead_time_stats
  silver_fct_purchase_order --> gold_inventory_position
  silver_fct_purchase_order --> gold_supplier_lead_time_stats
  silver_fct_shipment --> gold_daily_demand_sku_dc
  silver_fct_shipment --> gold_kpi_service_daily
```

### Semantic layer: metric views over silver and gold

37 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.

```mermaid
%% Semantic layer: metric views over silver and gold
flowchart LR
  subgraph silver[silver]
    direction TB
    silver_dim_customer["dim_customer"]
    silver_dim_dc["dim_dc"]
    silver_dim_hs_classification["dim_hs_classification"]
    silver_dim_product["dim_product"]
    silver_dim_supplier["dim_supplier"]
    silver_dim_tariff["dim_tariff"]
    silver_dim_transfer_lane["dim_transfer_lane"]
    silver_fct_order_line["fct_order_line"]
    silver_fct_po_receipt["fct_po_receipt"]
    silver_fct_purchase_order["fct_purchase_order"]
    silver_fct_shipment["fct_shipment"]
    silver_fct_stock_transfer["fct_stock_transfer"]
  end
  style silver fill:none,stroke:#8a9199,stroke-width:2px
  subgraph gold[gold]
    direction TB
    gold_abc_xyz_classification["abc_xyz_classification"]
    gold_daily_demand_sku_dc["daily_demand_sku_dc"]
    gold_demand_forecast["demand_forecast"]
    gold_forecast_backtest["forecast_backtest"]
    gold_inventory_burn_daily["inventory_burn_daily"]
    gold_reorder_recommendations["reorder_recommendations"]
    gold_stock_move_cost_matrix["stock_move_cost_matrix"]
  end
  style gold fill:none,stroke:#c9a227,stroke-width:2px
  subgraph gold_semantic[gold_semantic]
    direction TB
    gold_semantic_dim_product["dim_product"]
    gold_semantic_dim_tariff["dim_tariff"]
    gold_semantic_dim_transfer_lane["dim_transfer_lane"]
    gold_semantic_forecast_accuracy["forecast_accuracy"]
    gold_semantic_inventory_health["inventory_health"]
    gold_semantic_logistics_spend["logistics_spend"]
    gold_semantic_sales_performance["sales_performance"]
    gold_semantic_stock_move_costs["stock_move_costs"]
    gold_semantic_stockout_risk["stockout_risk"]
    gold_semantic_supplier_performance["supplier_performance"]
  end
  style gold_semantic fill:none,stroke:#2a78d6,stroke-width:2px
  gold_abc_xyz_classification -.-> gold_semantic_forecast_accuracy
  gold_abc_xyz_classification -.-> gold_semantic_inventory_health
  gold_abc_xyz_classification -.-> gold_semantic_sales_performance
  gold_abc_xyz_classification -.-> gold_semantic_stockout_risk
  gold_daily_demand_sku_dc -.-> gold_semantic_forecast_accuracy
  gold_demand_forecast -.-> gold_semantic_forecast_accuracy
  gold_forecast_backtest -.-> gold_semantic_forecast_accuracy
  gold_inventory_burn_daily -.-> gold_semantic_inventory_health
  gold_reorder_recommendations -.-> gold_semantic_stockout_risk
  gold_stock_move_cost_matrix -.-> gold_semantic_stock_move_costs
  gold_semantic_dim_product -.-> gold_semantic_forecast_accuracy
  gold_semantic_dim_product -.-> gold_semantic_inventory_health
  gold_semantic_dim_product -.-> gold_semantic_logistics_spend
  gold_semantic_dim_product -.-> gold_semantic_sales_performance
  gold_semantic_dim_product -.-> gold_semantic_stock_move_costs
  gold_semantic_dim_product -.-> gold_semantic_stockout_risk
  gold_semantic_dim_product -.-> gold_semantic_supplier_performance
  silver_dim_customer -.-> gold_semantic_sales_performance
  silver_dim_dc -.-> gold_semantic_dim_transfer_lane
  silver_dim_dc -.-> gold_semantic_forecast_accuracy
  silver_dim_dc -.-> gold_semantic_inventory_health
  silver_dim_dc -.-> gold_semantic_logistics_spend
  silver_dim_dc -.-> gold_semantic_sales_performance
  silver_dim_dc -.-> gold_semantic_stock_move_costs
  silver_dim_dc -.-> gold_semantic_stockout_risk
  silver_dim_dc -.-> gold_semantic_supplier_performance
  silver_dim_hs_classification -.-> gold_semantic_dim_tariff
  silver_dim_product -.-> gold_semantic_dim_product
  silver_dim_supplier -.-> gold_semantic_stockout_risk
  silver_dim_supplier -.-> gold_semantic_supplier_performance
  silver_dim_tariff -.-> gold_semantic_dim_tariff
  silver_dim_transfer_lane -.-> gold_semantic_dim_transfer_lane
  silver_fct_order_line -.-> gold_semantic_sales_performance
  silver_fct_po_receipt -.-> gold_semantic_supplier_performance
  silver_fct_purchase_order -.-> gold_semantic_supplier_performance
  silver_fct_shipment -.-> gold_semantic_sales_performance
  silver_fct_stock_transfer -.-> gold_semantic_logistics_spend
```

### Serving tables synced to Lakebase

17 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.

```mermaid
%% Serving tables synced to Lakebase
flowchart LR
  subgraph silver[silver]
    direction TB
    silver_dim_dc["dim_dc"]
    silver_dim_hs_classification["dim_hs_classification"]
    silver_dim_product["dim_product"]
    silver_dim_supplier["dim_supplier"]
    silver_fct_po_receipt["fct_po_receipt"]
    silver_fct_purchase_order["fct_purchase_order"]
  end
  style silver fill:none,stroke:#8a9199,stroke-width:2px
  subgraph gold[gold]
    direction TB
    gold_abc_xyz_classification["abc_xyz_classification"]
    gold_demand_forecast["demand_forecast"]
    gold_inventory_position["inventory_position"]
    gold_kpi_service_daily["kpi_service_daily"]
    gold_reorder_recommendations["reorder_recommendations"]
    gold_stock_move_cost_matrix["stock_move_cost_matrix"]
    gold_supplier_lead_time_stats["supplier_lead_time_stats"]
  end
  style gold fill:none,stroke:#c9a227,stroke-width:2px
  subgraph gold_semantic[gold_semantic]
    direction TB
    gold_semantic_dim_product["dim_product"]
  end
  style gold_semantic fill:none,stroke:#2a78d6,stroke-width:2px
  subgraph serving[serving]
    direction TB
    serving_dcs["dcs"]
    serving_demand_forecast["demand_forecast"]
    serving_inventory_position["inventory_position"]
    serving_kpi_weekly["kpi_weekly"]
    serving_open_purchase_orders["open_purchase_orders"]
    serving_products["products"]
    serving_reorder_recommendations["reorder_recommendations"]
    serving_sku_dc_params["sku_dc_params"]
    serving_stock_move_costs["stock_move_costs"]
    serving_supplier_lead_times["supplier_lead_times"]
    serving_suppliers["suppliers"]
  end
  style serving fill:none,stroke:#1baf7a,stroke-width:2px
  gold_abc_xyz_classification -.-> serving_inventory_position
  gold_demand_forecast -.-> serving_demand_forecast
  gold_inventory_position -.-> serving_inventory_position
  gold_kpi_service_daily -.-> serving_kpi_weekly
  gold_reorder_recommendations -.-> serving_reorder_recommendations
  gold_reorder_recommendations -.-> serving_sku_dc_params
  gold_stock_move_cost_matrix -.-> serving_stock_move_costs
  gold_supplier_lead_time_stats -.-> serving_supplier_lead_times
  gold_supplier_lead_time_stats -.-> serving_suppliers
  gold_semantic_dim_product -.-> serving_inventory_position
  gold_semantic_dim_product -.-> serving_products
  silver_dim_dc -.-> serving_dcs
  silver_dim_hs_classification -.-> serving_products
  silver_dim_product -.-> serving_products
  silver_dim_supplier -.-> serving_suppliers
  silver_fct_po_receipt -.-> serving_open_purchase_orders
  silver_fct_purchase_order -.-> serving_open_purchase_orders
```

<!-- lineage:end -->
