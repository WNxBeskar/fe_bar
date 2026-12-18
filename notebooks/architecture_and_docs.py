# Databricks notebook source
# MAGIC %md
# MAGIC # GW supply chain on Databricks: architecture and documentation
# MAGIC
# MAGIC Generated from `docs/*.md` by `scripts/build_docs_notebook.py`; edit the Markdown and rebuild. Sections:
# MAGIC - Architecture
# MAGIC - Pipelines
# MAGIC - Jobs
# MAGIC - Semantic Layer
# MAGIC - Lakebase
# MAGIC - Hub
# MAGIC - Governance
# MAGIC - Operations
# MAGIC
# MAGIC The last section has **live checks**: set the `catalog` widget and run them against the workspace.

# COMMAND ----------

# MAGIC %md
# MAGIC # Architecture
# MAGIC
# MAGIC An end-to-end supply chain planning prototype for an illustrative miniatures and paints distributor with four DCs
# MAGIC (Memphis, Nottingham, Rotterdam, Sydney). The journey runs from synthetic raw files to governed data, ML, operational
# MAGIC serving, natural-language query and two business apps. It is all one Databricks Asset Bundle (`databricks.yml` +
# MAGIC `resources/`), running on serverless compute.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## System context
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart TB
# MAGIC   planner([Supply planner]):::person
# MAGIC   exec([Executive sponsor]):::person
# MAGIC   steward([Data steward]):::person
# MAGIC   subgraph DBX[Databricks workspace - fe-bar]
# MAGIC     hub[gw-supply-hub<br/>Databricks App]
# MAGIC     rp[gw-reorder-planner<br/>Databricks App]
# MAGIC     dash[AI/BI dashboard<br/>GW Supply Chain Overview]
# MAGIC     genie[Genie space<br/>GW Supply Chain Planner]
# MAGIC     lake[(Lakehouse<br/>Unity Catalog)]
# MAGIC     lb[(Lakebase Autoscaling<br/>Postgres)]
# MAGIC     llm[[Model serving<br/>databricks-claude-sonnet-5-5]]
# MAGIC   end
# MAGIC   planner -->|review risks, approve moves and factory orders| hub
# MAGIC   planner -->|approve reorder lines| rp
# MAGIC   exec -->|state of the supply chain| hub
# MAGIC   exec --> dash
# MAGIC   steward -->|quarantine, lineage, grants| lake
# MAGIC   hub --> lb
# MAGIC   hub --> llm
# MAGIC   hub --> genie
# MAGIC   rp --> lb
# MAGIC   rp --> lake
# MAGIC   dash --> lake
# MAGIC   genie --> lake
# MAGIC   lake <-->|synced tables / landing job| lb
# MAGIC   classDef person fill:#fcfcfb,stroke:#2a78d6
# MAGIC </pre>
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Components and data flow
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   subgraph ingest[1 Ingest - Lakeflow]
# MAGIC     gen[generators<br/>synthetic data + bad rows] --> vol[(UC Volume<br/>raw_landing)]
# MAGIC     vol --> pipe[Lakeflow pipeline<br/>bronze to silver to gold<br/>+ quarantine]
# MAGIC   end
# MAGIC   subgraph govern[2 Govern - Unity Catalog]
# MAGIC     uc[(catalog fe_bar_tinsley_catalog<br/>bronze, silver, gold, quarantine,<br/>gold_semantic, serving, lakebase, ml)]
# MAGIC     grants[schema grants, comments,<br/>lineage, model registry]
# MAGIC   end
# MAGIC   subgraph intel[3 Intelligence - ML and semantic]
# MAGIC     ml[LightGBM forecast<br/>@champion] --> reo[reorder policy<br/>SS / ROP / EOQ]
# MAGIC     mv[metric views<br/>gold_semantic]
# MAGIC   end
# MAGIC   subgraph serve[4 Operational serving - Lakebase]
# MAGIC     sv[serving.* Delta] -->|snapshot sync| lbs[(lakebase.* synced)]
# MAGIC     hubt[(hub.* / app.*<br/>OLTP)]
# MAGIC   end
# MAGIC   subgraph consume[5 Consume]
# MAGIC     genie[Genie space]
# MAGIC     dash[AI/BI dashboard]
# MAGIC     rp[Reorder planner app]
# MAGIC     hub[Supply chain hub app<br/>+ assistant]
# MAGIC   end
# MAGIC   pipe --> uc
# MAGIC   uc --> ml
# MAGIC   uc --> mv
# MAGIC   reo --> uc
# MAGIC   mv --> sv
# MAGIC   uc --> sv
# MAGIC   lbs --> hub
# MAGIC   lbs --> rp
# MAGIC   hub <--> hubt
# MAGIC   rp <--> hubt
# MAGIC   hubt -->|land_approvals| uc
# MAGIC   mv --> genie
# MAGIC   mv --> dash
# MAGIC   genie --> hub
# MAGIC </pre>
# MAGIC
# MAGIC | Stage | Databricks product | Where |
# MAGIC |---|---|---|
# MAGIC | Ingest | Lakeflow Spark Declarative Pipelines, Auto Loader, UC Volumes | `docs/pipelines.md` |
# MAGIC | Govern | Unity Catalog: grants, lineage, quarantine, metric views, model registry | `docs/governance.md`, `docs/semantic_layer.md` |
# MAGIC | Intelligence | MLflow + UC model registry, serverless jobs | `docs/jobs.md` |
# MAGIC | Operational serving | Lakebase Autoscaling (scale to zero), synced tables | `docs/lakebase.md` |
# MAGIC | Natural language | Genie space (bundle-managed), assistant on Claude via model serving | `docs/hub.md` |
# MAGIC | Business apps | Databricks Apps (Streamlit reorder planner, FastAPI supply chain hub), AI/BI dashboard | `docs/hub.md` |

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## What the bundle deploys
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart TB
# MAGIC   B[databricks.yml<br/>target dev, profile fe-bar] --> S[8 schemas + grants + volume]
# MAGIC   B --> P[pipeline gw_medallion]
# MAGIC   B --> J[jobs: mock data, logistics,<br/>forecast and reorder, access setup]
# MAGIC   B --> L[Lakebase: postgres_project gw-supply,<br/>postgres_database gw_ops,<br/>11 postgres_synced_tables]
# MAGIC   B --> G[genie_space supply_chain]
# MAGIC   B --> D[dashboard supply_chain_overview]
# MAGIC   B --> A1[app gw-reorder-planner<br/>resources: warehouse, postgres, genie]
# MAGIC   B --> A2[app gw-supply-hub<br/>resources: postgres, serving endpoint, genie]
# MAGIC </pre>

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Identity and access
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   user([Signed-in user]) -->|X-Forwarded-Email| app[Databricks App]
# MAGIC   app -->|service principal OAuth| pg[(Lakebase gw_ops)]
# MAGIC   app -->|service principal| uc[(Unity Catalog<br/>USE CATALOG + schema SELECT)]
# MAGIC   app -->|CAN_RUN| genie[Genie space]
# MAGIC   app -->|CAN_QUERY| llm[serving endpoint]
# MAGIC   pg -. records the user as<br/>proposed_by / approved_by .- user
# MAGIC </pre>
# MAGIC
# MAGIC Each app connects as its **own service principal**. The signed-in user's identity is recorded on every write and audit
# MAGIC row; it isn't used to authorise data access. See `docs/governance.md`.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC # Pipelines: Lakeflow medallion, quarantine and lineage
# MAGIC
# MAGIC One **Lakeflow Spark Declarative Pipeline** (`resources/medallion.pipeline.yml`, serverless, triggered) builds bronze,
# MAGIC silver, gold and quarantine from files landed in the UC Volume `/Volumes/<catalog>/bronze/raw_landing/<entity>/`.
# MAGIC The source is `src/pipeline/{bronze,silver,gold}.py`.
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   subgraph landing[UC Volume raw_landing]
# MAGIC     F1[14 feeds<br/>CSV + NDJSON<br/>0.1-3% bad rows]
# MAGIC   end
# MAGIC   subgraph bronze[bronze - Auto Loader streaming tables]
# MAGIC     B[entity_raw<br/>all strings + _source_file, _ingest_ts]
# MAGIC   end
# MAGIC   subgraph silver[silver - typed, conformed]
# MAGIC     S[dims + facts<br/>dim_product SCD2 via AUTO CDC]
# MAGIC   end
# MAGIC   subgraph quarantine[quarantine - steward only]
# MAGIC     Q[entity + _failed_rules<br/>_source_file, _quarantined_at]
# MAGIC   end
# MAGIC   subgraph gold[gold - business ready]
# MAGIC     G[materialized views<br/>demand, inventory, lead times,<br/>ABC/XYZ, KPIs, burn, move costs]
# MAGIC   end
# MAGIC   F1 --> B --> STG{{staged view<br/>rules = expectations}}
# MAGIC   STG -- all rules pass, deduped --> S
# MAGIC   STG -- any rule fails --> Q
# MAGIC   S --> G
# MAGIC   style quarantine stroke:#d03b3b
# MAGIC </pre>

# COMMAND ----------

# MAGIC %md
# MAGIC ## Bronze (`src/pipeline/bronze.py`)
# MAGIC
# MAGIC Auto Loader (`cloudFiles`, schema evolution `rescue`) streams each feed into `bronze.<entity>_raw`. Every column stays
# MAGIC a string, exactly as delivered, plus `_source_file` and `_ingest_ts`.
# MAGIC
# MAGIC | Feed | Format | Content |
# MAGIC |---|---|---|
# MAGIC | products | json | Product master CDC feed (price and lifecycle changes) |
# MAGIC | distribution_centers, suppliers, customers, release_calendar | json | Reference data |
# MAGIC | sales_orders, shipments, inventory_snapshots | csv | Order lines, shipped lines, end-of-day stock |
# MAGIC | purchase_orders, po_receipts | json | Factory POs and goods receipts |
# MAGIC | transfer_lanes, tariff_schedule, hs_classification | json | Simulated rate cards, tariffs by scenario, HS headings |
# MAGIC | stock_transfers | csv | Simulated historical inter-DC transfers |

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Silver and the quarantine pattern (`src/pipeline/silver.py`)
# MAGIC
# MAGIC `quarantined_table()` builds three objects per entity:
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   BR[bronze.entity_raw] --> TY[typed columns<br/>try_cast, dual date formats]
# MAGIC   TY --> FK[referential flags<br/>known SKU, customer, supplier,<br/>order line, PO, DC]
# MAGIC   FK --> ST[(entity_staged<br/>temporary view<br/>@expect_all rules<br/>_failed_rules array)]
# MAGIC   ST -->|size = 0| DD[dropDuplicates on business key] --> SV[silver.entity]
# MAGIC   ST -->|size > 0| QV[quarantine.entity]
# MAGIC </pre>
# MAGIC
# MAGIC - **Rules are recorded as Lakeflow expectations** on the staged view. Pass and fail counts are in the event log
# MAGIC   (`evidence/sql/dq_expectations_latest_update.csv`). A NULL rule result counts as a failure.
# MAGIC - **Deduplication runs after the split**, so a bad copy of a record can never displace the good one.
# MAGIC - **Shipments and receipts are checked against the clean order lines and POs**: their referential checks read the
# MAGIC   other entity's staged view filtered to rows that passed.
# MAGIC - **`dim_product`** is an SCD Type 2 streaming table (`create_auto_cdc_flow`, sequenced by `updated_at`). Its
# MAGIC   quarantine is a streaming table fed from the same staged stream.
# MAGIC
# MAGIC | Silver table | Quarantine rules |
# MAGIC |---|---|
# MAGIC | dim_product (SCD2) | valid_sku, valid_price, cost_below_price |
# MAGIC | dim_dc, dim_supplier, release_calendar | not-null keys, positive lead time, preorder before launch |
# MAGIC | dim_customer | valid_customer, known_home_dc |
# MAGIC | fct_order_line | valid_sku, known_sku, known_customer, valid_order_date, positive_qty, positive_price, valid_currency (+ warn: plausible_qty) |
# MAGIC | fct_shipment | valid_line, known_order_line (clean order lines only), positive_qty, delivered_after_ship |
# MAGIC | fct_inventory_daily | valid_key, known_sku, non_negative_stock |
# MAGIC | fct_purchase_order | valid_po, positive_qty, known_supplier, promised_after_order |
# MAGIC | fct_po_receipt | valid_receipt, known_po (clean POs only), positive_qty |
# MAGIC | dim_transfer_lane | valid_lane, valid_rate, valid_mode |
# MAGIC | dim_tariff | valid_tariff, valid_rate (0-1), valid_period; deduped on the business key |
# MAGIC | dim_hs_classification | valid_hs |
# MAGIC | fct_stock_transfer | valid_transfer, positive_units, valid_mode, known_sku, delivered_after_ship, non_negative_costs |
# MAGIC
# MAGIC Injected versus caught counts reconcile one for one in `evidence/sql/dq_quarantine_by_rule.csv`, against the
# MAGIC generator logs in `evidence/01_generate_*.log`.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Gold (`src/pipeline/gold.py`)
# MAGIC
# MAGIC | Materialized view | Grain | Purpose |
# MAGIC |---|---|---|
# MAGIC | daily_demand_sku_dc | day × SKU × DC | units ordered and shipped, revenue (FX to GBP), stockout flag |
# MAGIC | inventory_position | SKU × DC (latest) | on hand + open PO units, next promised date, value at cost |
# MAGIC | supplier_lead_time_stats | supplier × DC × category | actual lead time mean, sd and P90, on-time receipt rate |
# MAGIC | abc_xyz_classification | SKU × DC | ABC by trailing-year revenue, XYZ by weekly CV |
# MAGIC | kpi_service_daily | day × DC | fill rate, OTIF, SKUs out of stock, inventory value |
# MAGIC | inventory_burn_daily | day × SKU × DC | stock, units shipped, trailing 4-week burn rate, COGS |
# MAGIC | stock_move_cost_matrix | scenario × SKU × lane × mode | per-unit freight, handling, insurance, destination duty, drawback, fixed cost per move |
# MAGIC
# MAGIC The daily job writes `gold.demand_forecast`, `gold.forecast_backtest`, `gold.reorder_recommendations`,
# MAGIC `gold.reorder_approvals` and `gold.hub_*` (see `docs/jobs.md`).

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Lineage (generated)
# MAGIC
# MAGIC <!-- lineage:start (generated by scripts/generate_lineage_docs.py) -->
# MAGIC
# MAGIC ### Lakeflow medallion: bronze to silver to gold (and the ML job outputs)
# MAGIC
# MAGIC 57 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC %% Lakeflow medallion: bronze to silver to gold (and the ML job outputs)
# MAGIC flowchart LR
# MAGIC   subgraph bronze[bronze]
# MAGIC     direction TB
# MAGIC     bronze_customers_raw["customers_raw"]
# MAGIC     bronze_distribution_centers_raw["distribution_centers_raw"]
# MAGIC     bronze_hs_classification_raw["hs_classification_raw"]
# MAGIC     bronze_inventory_snapshots_raw["inventory_snapshots_raw"]
# MAGIC     bronze_po_receipts_raw["po_receipts_raw"]
# MAGIC     bronze_products_raw["products_raw"]
# MAGIC     bronze_purchase_orders_raw["purchase_orders_raw"]
# MAGIC     bronze_release_calendar_raw["release_calendar_raw"]
# MAGIC     bronze_sales_orders_raw["sales_orders_raw"]
# MAGIC     bronze_shipments_raw["shipments_raw"]
# MAGIC     bronze_stock_transfers_raw["stock_transfers_raw"]
# MAGIC     bronze_suppliers_raw["suppliers_raw"]
# MAGIC     bronze_tariff_schedule_raw["tariff_schedule_raw"]
# MAGIC     bronze_transfer_lanes_raw["transfer_lanes_raw"]
# MAGIC   end
# MAGIC   style bronze fill:none,stroke:#b08d57,stroke-width:2px
# MAGIC   subgraph silver[silver]
# MAGIC     direction TB
# MAGIC     silver_dim_customer["dim_customer"]
# MAGIC     silver_dim_dc["dim_dc"]
# MAGIC     silver_dim_hs_classification["dim_hs_classification"]
# MAGIC     silver_dim_product["dim_product"]
# MAGIC     silver_dim_supplier["dim_supplier"]
# MAGIC     silver_dim_tariff["dim_tariff"]
# MAGIC     silver_dim_transfer_lane["dim_transfer_lane"]
# MAGIC     silver_fct_inventory_daily["fct_inventory_daily"]
# MAGIC     silver_fct_order_line["fct_order_line"]
# MAGIC     silver_fct_po_receipt["fct_po_receipt"]
# MAGIC     silver_fct_purchase_order["fct_purchase_order"]
# MAGIC     silver_fct_shipment["fct_shipment"]
# MAGIC     silver_fct_stock_transfer["fct_stock_transfer"]
# MAGIC     silver_release_calendar["release_calendar"]
# MAGIC   end
# MAGIC   style silver fill:none,stroke:#8a9199,stroke-width:2px
# MAGIC   subgraph gold[gold]
# MAGIC     direction TB
# MAGIC     gold_abc_xyz_classification["abc_xyz_classification"]
# MAGIC     gold_daily_demand_sku_dc["daily_demand_sku_dc"]
# MAGIC     gold_demand_forecast["demand_forecast"]
# MAGIC     gold_inventory_burn_daily["inventory_burn_daily"]
# MAGIC     gold_inventory_position["inventory_position"]
# MAGIC     gold_kpi_service_daily["kpi_service_daily"]
# MAGIC     gold_reorder_recommendations["reorder_recommendations"]
# MAGIC     gold_stock_move_cost_matrix["stock_move_cost_matrix"]
# MAGIC     gold_supplier_lead_time_stats["supplier_lead_time_stats"]
# MAGIC   end
# MAGIC   style gold fill:none,stroke:#c9a227,stroke-width:2px
# MAGIC   bronze_customers_raw --> silver_dim_customer
# MAGIC   bronze_customers_raw --> silver_fct_order_line
# MAGIC   bronze_customers_raw --> silver_fct_shipment
# MAGIC   bronze_distribution_centers_raw --> silver_dim_customer
# MAGIC   bronze_distribution_centers_raw --> silver_dim_dc
# MAGIC   bronze_hs_classification_raw --> silver_dim_hs_classification
# MAGIC   bronze_inventory_snapshots_raw --> silver_fct_inventory_daily
# MAGIC   bronze_po_receipts_raw --> silver_fct_po_receipt
# MAGIC   bronze_products_raw --> silver_dim_product
# MAGIC   bronze_products_raw --> silver_fct_inventory_daily
# MAGIC   bronze_products_raw --> silver_fct_order_line
# MAGIC   bronze_products_raw --> silver_fct_shipment
# MAGIC   bronze_products_raw --> silver_fct_stock_transfer
# MAGIC   bronze_purchase_orders_raw --> silver_fct_po_receipt
# MAGIC   bronze_purchase_orders_raw --> silver_fct_purchase_order
# MAGIC   bronze_release_calendar_raw --> silver_release_calendar
# MAGIC   bronze_sales_orders_raw --> silver_fct_order_line
# MAGIC   bronze_sales_orders_raw --> silver_fct_shipment
# MAGIC   bronze_shipments_raw --> silver_fct_shipment
# MAGIC   bronze_stock_transfers_raw --> silver_fct_stock_transfer
# MAGIC   bronze_suppliers_raw --> silver_dim_supplier
# MAGIC   bronze_suppliers_raw --> silver_fct_po_receipt
# MAGIC   bronze_suppliers_raw --> silver_fct_purchase_order
# MAGIC   bronze_tariff_schedule_raw --> silver_dim_tariff
# MAGIC   bronze_transfer_lanes_raw --> silver_dim_transfer_lane
# MAGIC   gold_abc_xyz_classification -.-> gold_reorder_recommendations
# MAGIC   gold_daily_demand_sku_dc --> gold_abc_xyz_classification
# MAGIC   gold_daily_demand_sku_dc --> gold_inventory_burn_daily
# MAGIC   gold_daily_demand_sku_dc --> gold_kpi_service_daily
# MAGIC   gold_daily_demand_sku_dc -.-> gold_reorder_recommendations
# MAGIC   gold_demand_forecast -.-> gold_reorder_recommendations
# MAGIC   gold_inventory_position -.-> gold_reorder_recommendations
# MAGIC   gold_supplier_lead_time_stats -.-> gold_reorder_recommendations
# MAGIC   silver_dim_dc -.-> gold_reorder_recommendations
# MAGIC   silver_dim_dc --> gold_stock_move_cost_matrix
# MAGIC   silver_dim_hs_classification --> gold_stock_move_cost_matrix
# MAGIC   silver_dim_product --> gold_inventory_burn_daily
# MAGIC   silver_dim_product --> gold_inventory_position
# MAGIC   silver_dim_product --> gold_kpi_service_daily
# MAGIC   silver_dim_product -.-> gold_reorder_recommendations
# MAGIC   silver_dim_product --> gold_stock_move_cost_matrix
# MAGIC   silver_dim_product --> gold_supplier_lead_time_stats
# MAGIC   silver_dim_supplier -.-> gold_reorder_recommendations
# MAGIC   silver_dim_supplier --> gold_supplier_lead_time_stats
# MAGIC   silver_dim_tariff --> gold_stock_move_cost_matrix
# MAGIC   silver_dim_transfer_lane --> gold_stock_move_cost_matrix
# MAGIC   silver_fct_inventory_daily --> gold_inventory_burn_daily
# MAGIC   silver_fct_inventory_daily --> gold_inventory_position
# MAGIC   silver_fct_inventory_daily --> gold_kpi_service_daily
# MAGIC   silver_fct_order_line --> gold_daily_demand_sku_dc
# MAGIC   silver_fct_order_line --> gold_kpi_service_daily
# MAGIC   silver_fct_po_receipt --> gold_inventory_position
# MAGIC   silver_fct_po_receipt --> gold_supplier_lead_time_stats
# MAGIC   silver_fct_purchase_order --> gold_inventory_position
# MAGIC   silver_fct_purchase_order --> gold_supplier_lead_time_stats
# MAGIC   silver_fct_shipment --> gold_daily_demand_sku_dc
# MAGIC   silver_fct_shipment --> gold_kpi_service_daily
# MAGIC </pre>
# MAGIC
# MAGIC ### Semantic layer: metric views over silver and gold
# MAGIC
# MAGIC 37 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC %% Semantic layer: metric views over silver and gold
# MAGIC flowchart LR
# MAGIC   subgraph silver[silver]
# MAGIC     direction TB
# MAGIC     silver_dim_customer["dim_customer"]
# MAGIC     silver_dim_dc["dim_dc"]
# MAGIC     silver_dim_hs_classification["dim_hs_classification"]
# MAGIC     silver_dim_product["dim_product"]
# MAGIC     silver_dim_supplier["dim_supplier"]
# MAGIC     silver_dim_tariff["dim_tariff"]
# MAGIC     silver_dim_transfer_lane["dim_transfer_lane"]
# MAGIC     silver_fct_order_line["fct_order_line"]
# MAGIC     silver_fct_po_receipt["fct_po_receipt"]
# MAGIC     silver_fct_purchase_order["fct_purchase_order"]
# MAGIC     silver_fct_shipment["fct_shipment"]
# MAGIC     silver_fct_stock_transfer["fct_stock_transfer"]
# MAGIC   end
# MAGIC   style silver fill:none,stroke:#8a9199,stroke-width:2px
# MAGIC   subgraph gold[gold]
# MAGIC     direction TB
# MAGIC     gold_abc_xyz_classification["abc_xyz_classification"]
# MAGIC     gold_daily_demand_sku_dc["daily_demand_sku_dc"]
# MAGIC     gold_demand_forecast["demand_forecast"]
# MAGIC     gold_forecast_backtest["forecast_backtest"]
# MAGIC     gold_inventory_burn_daily["inventory_burn_daily"]
# MAGIC     gold_reorder_recommendations["reorder_recommendations"]
# MAGIC     gold_stock_move_cost_matrix["stock_move_cost_matrix"]
# MAGIC   end
# MAGIC   style gold fill:none,stroke:#c9a227,stroke-width:2px
# MAGIC   subgraph gold_semantic[gold_semantic]
# MAGIC     direction TB
# MAGIC     gold_semantic_dim_product["dim_product"]
# MAGIC     gold_semantic_dim_tariff["dim_tariff"]
# MAGIC     gold_semantic_dim_transfer_lane["dim_transfer_lane"]
# MAGIC     gold_semantic_forecast_accuracy["forecast_accuracy"]
# MAGIC     gold_semantic_inventory_health["inventory_health"]
# MAGIC     gold_semantic_logistics_spend["logistics_spend"]
# MAGIC     gold_semantic_sales_performance["sales_performance"]
# MAGIC     gold_semantic_stock_move_costs["stock_move_costs"]
# MAGIC     gold_semantic_stockout_risk["stockout_risk"]
# MAGIC     gold_semantic_supplier_performance["supplier_performance"]
# MAGIC   end
# MAGIC   style gold_semantic fill:none,stroke:#2a78d6,stroke-width:2px
# MAGIC   gold_abc_xyz_classification -.-> gold_semantic_forecast_accuracy
# MAGIC   gold_abc_xyz_classification -.-> gold_semantic_inventory_health
# MAGIC   gold_abc_xyz_classification -.-> gold_semantic_sales_performance
# MAGIC   gold_abc_xyz_classification -.-> gold_semantic_stockout_risk
# MAGIC   gold_daily_demand_sku_dc -.-> gold_semantic_forecast_accuracy
# MAGIC   gold_demand_forecast -.-> gold_semantic_forecast_accuracy
# MAGIC   gold_forecast_backtest -.-> gold_semantic_forecast_accuracy
# MAGIC   gold_inventory_burn_daily -.-> gold_semantic_inventory_health
# MAGIC   gold_reorder_recommendations -.-> gold_semantic_stockout_risk
# MAGIC   gold_stock_move_cost_matrix -.-> gold_semantic_stock_move_costs
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_forecast_accuracy
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_inventory_health
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_logistics_spend
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_sales_performance
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_stock_move_costs
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_stockout_risk
# MAGIC   gold_semantic_dim_product -.-> gold_semantic_supplier_performance
# MAGIC   silver_dim_customer -.-> gold_semantic_sales_performance
# MAGIC   silver_dim_dc -.-> gold_semantic_dim_transfer_lane
# MAGIC   silver_dim_dc -.-> gold_semantic_forecast_accuracy
# MAGIC   silver_dim_dc -.-> gold_semantic_inventory_health
# MAGIC   silver_dim_dc -.-> gold_semantic_logistics_spend
# MAGIC   silver_dim_dc -.-> gold_semantic_sales_performance
# MAGIC   silver_dim_dc -.-> gold_semantic_stock_move_costs
# MAGIC   silver_dim_dc -.-> gold_semantic_stockout_risk
# MAGIC   silver_dim_dc -.-> gold_semantic_supplier_performance
# MAGIC   silver_dim_hs_classification -.-> gold_semantic_dim_tariff
# MAGIC   silver_dim_product -.-> gold_semantic_dim_product
# MAGIC   silver_dim_supplier -.-> gold_semantic_stockout_risk
# MAGIC   silver_dim_supplier -.-> gold_semantic_supplier_performance
# MAGIC   silver_dim_tariff -.-> gold_semantic_dim_tariff
# MAGIC   silver_dim_transfer_lane -.-> gold_semantic_dim_transfer_lane
# MAGIC   silver_fct_order_line -.-> gold_semantic_sales_performance
# MAGIC   silver_fct_po_receipt -.-> gold_semantic_supplier_performance
# MAGIC   silver_fct_purchase_order -.-> gold_semantic_supplier_performance
# MAGIC   silver_fct_shipment -.-> gold_semantic_sales_performance
# MAGIC   silver_fct_stock_transfer -.-> gold_semantic_logistics_spend
# MAGIC </pre>
# MAGIC
# MAGIC ### Serving tables synced to Lakebase
# MAGIC
# MAGIC 17 table-to-table edges from `system.access.table_lineage` (last 7 days). Solid arrows: Lakeflow pipeline; dashed arrows: job tasks.
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC %% Serving tables synced to Lakebase
# MAGIC flowchart LR
# MAGIC   subgraph silver[silver]
# MAGIC     direction TB
# MAGIC     silver_dim_dc["dim_dc"]
# MAGIC     silver_dim_hs_classification["dim_hs_classification"]
# MAGIC     silver_dim_product["dim_product"]
# MAGIC     silver_dim_supplier["dim_supplier"]
# MAGIC     silver_fct_po_receipt["fct_po_receipt"]
# MAGIC     silver_fct_purchase_order["fct_purchase_order"]
# MAGIC   end
# MAGIC   style silver fill:none,stroke:#8a9199,stroke-width:2px
# MAGIC   subgraph gold[gold]
# MAGIC     direction TB
# MAGIC     gold_abc_xyz_classification["abc_xyz_classification"]
# MAGIC     gold_demand_forecast["demand_forecast"]
# MAGIC     gold_inventory_position["inventory_position"]
# MAGIC     gold_kpi_service_daily["kpi_service_daily"]
# MAGIC     gold_reorder_recommendations["reorder_recommendations"]
# MAGIC     gold_stock_move_cost_matrix["stock_move_cost_matrix"]
# MAGIC     gold_supplier_lead_time_stats["supplier_lead_time_stats"]
# MAGIC   end
# MAGIC   style gold fill:none,stroke:#c9a227,stroke-width:2px
# MAGIC   subgraph gold_semantic[gold_semantic]
# MAGIC     direction TB
# MAGIC     gold_semantic_dim_product["dim_product"]
# MAGIC   end
# MAGIC   style gold_semantic fill:none,stroke:#2a78d6,stroke-width:2px
# MAGIC   subgraph serving[serving]
# MAGIC     direction TB
# MAGIC     serving_dcs["dcs"]
# MAGIC     serving_demand_forecast["demand_forecast"]
# MAGIC     serving_inventory_position["inventory_position"]
# MAGIC     serving_kpi_weekly["kpi_weekly"]
# MAGIC     serving_open_purchase_orders["open_purchase_orders"]
# MAGIC     serving_products["products"]
# MAGIC     serving_reorder_recommendations["reorder_recommendations"]
# MAGIC     serving_sku_dc_params["sku_dc_params"]
# MAGIC     serving_stock_move_costs["stock_move_costs"]
# MAGIC     serving_supplier_lead_times["supplier_lead_times"]
# MAGIC     serving_suppliers["suppliers"]
# MAGIC   end
# MAGIC   style serving fill:none,stroke:#1baf7a,stroke-width:2px
# MAGIC   gold_abc_xyz_classification -.-> serving_inventory_position
# MAGIC   gold_demand_forecast -.-> serving_demand_forecast
# MAGIC   gold_inventory_position -.-> serving_inventory_position
# MAGIC   gold_kpi_service_daily -.-> serving_kpi_weekly
# MAGIC   gold_reorder_recommendations -.-> serving_reorder_recommendations
# MAGIC   gold_reorder_recommendations -.-> serving_sku_dc_params
# MAGIC   gold_stock_move_cost_matrix -.-> serving_stock_move_costs
# MAGIC   gold_supplier_lead_time_stats -.-> serving_supplier_lead_times
# MAGIC   gold_supplier_lead_time_stats -.-> serving_suppliers
# MAGIC   gold_semantic_dim_product -.-> serving_inventory_position
# MAGIC   gold_semantic_dim_product -.-> serving_products
# MAGIC   silver_dim_dc -.-> serving_dcs
# MAGIC   silver_dim_hs_classification -.-> serving_products
# MAGIC   silver_dim_product -.-> serving_products
# MAGIC   silver_dim_supplier -.-> serving_suppliers
# MAGIC   silver_fct_po_receipt -.-> serving_open_purchase_orders
# MAGIC   silver_fct_purchase_order -.-> serving_open_purchase_orders
# MAGIC </pre>
# MAGIC
# MAGIC <!-- lineage:end -->

# COMMAND ----------

# MAGIC %md
# MAGIC # Jobs and task DAGs
# MAGIC
# MAGIC All jobs are bundle resources in `resources/*.job.yml` and `resources/lakebase.yml`. Python tasks run on
# MAGIC **serverless** environments (version 3) with their dependencies pinned in the job's `environments` block.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## `gw_forecast_and_reorder`: the daily run
# MAGIC
# MAGIC `resources/forecast.job.yml`. The schedule is 05:00 Europe/London, **paused** for the POC. The `retrain` parameter
# MAGIC (default `"true"`) selects weekly retraining or daily scoring with the existing `@champion` model.
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   LA[land_approvals<br/>Lakebase app.* / hub.* to gold]:::lb
# MAGIC   RM[refresh_medallion<br/>pipeline update]:::pipe
# MAGIC   SR{should_retrain<br/>retrain != false}
# MAGIC   TF[train_forecast<br/>LightGBM mean + P90<br/>backtest, register @champion]:::ml
# MAGIC   SF[score_forecast<br/>90-day forecast]:::ml
# MAGIC   RC[reorder_calc<br/>SS / ROP / EOQ]:::ml
# MAGIC   SL[build_semantic_layer<br/>gold_semantic metric views]:::uc
# MAGIC   BS[build_serving_tables<br/>serving.* + PK checks]:::uc
# MAGIC   RL[refresh_lakebase<br/>11 synced tables, Delta = Postgres]:::lb
# MAGIC   RM --> SR
# MAGIC   SR -- true --> TF --> SF
# MAGIC   SR -- false --> SF
# MAGIC   SF --> RC --> SL --> BS --> RL
# MAGIC   classDef pipe stroke:#b08d57,stroke-width:2px
# MAGIC   classDef ml stroke:#eb6834,stroke-width:2px
# MAGIC   classDef uc stroke:#2a78d6,stroke-width:2px
# MAGIC   classDef lb stroke:#1baf7a,stroke-width:2px
# MAGIC </pre>
# MAGIC
# MAGIC `score_forecast` runs if **at least one** of its parents succeeds (`run_if: AT_LEAST_ONE_SUCCESS`), so it runs
# MAGIC whether or not training was skipped. `land_approvals` has no upstream task and runs in parallel.
# MAGIC
# MAGIC | Task | Code | Writes |
# MAGIC |---|---|---|
# MAGIC | land_approvals | `src/lakebase/approvals_to_uc.py` | `gold.reorder_approvals` (MERGE), `gold.hub_inventory_movements`, `gold.hub_factory_orders` |
# MAGIC | refresh_medallion | pipeline `gw_medallion` | bronze, silver, quarantine, gold MVs |
# MAGIC | train_forecast | `src/ml/train_forecast.py` | MLflow run, `ml.demand_forecaster@champion`, `gold.forecast_backtest` |
# MAGIC | score_forecast | `src/ml/score_forecast.py` | `gold.demand_forecast` |
# MAGIC | reorder_calc | `src/ml/reorder_calc.py` | `gold.reorder_recommendations` |
# MAGIC | build_semantic_layer | `src/semantic/build_metric_views.py` | `gold_semantic.*` views and metric views, plus smoke queries |
# MAGIC | build_serving_tables | `src/serving/build_serving_tables.py` | `serving.*` (fails if a primary key is duplicated or null) |
# MAGIC | refresh_lakebase | `src/lakebase/refresh_synced_tables.py` | triggers the 11 synced-table pipelines, then compares Postgres with Delta |

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## `gw_generate_mock_data`: full rebuild from scratch
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   G[generate<br/>generate_mock_data.py<br/>--clean]:::gen --> L[generate_logistics<br/>generate_logistics_data.py]:::gen --> P[run_medallion_pipeline<br/>full refresh]:::pipe
# MAGIC   classDef gen stroke:#8a9199,stroke-width:2px
# MAGIC   classDef pipe stroke:#b08d57,stroke-width:2px
# MAGIC </pre>

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## `gw_generate_logistics_data`: add or refresh the logistics feeds only
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   L[generate_logistics] --> R[refresh_medallion<br/>incremental]
# MAGIC </pre>

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## `gw_lakebase_setup`: app access setup
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   U[uc_catalog_grants<br/>USE CATALOG for both app SPs]
# MAGIC   S[setup<br/>Lakebase app.* / hub.* DDL<br/>per-app Postgres grants]
# MAGIC </pre>
# MAGIC
# MAGIC The two tasks are independent and run in parallel. Run this job after the first deploy, and again whenever an app's
# MAGIC service principal changes. Schema-level UC grants are declared on the bundle's schemas, so `bundle deploy`
# MAGIC applies them.

# COMMAND ----------

# MAGIC %md
# MAGIC ## `gw_docs_live_checks`: documentation notebook
# MAGIC
# MAGIC Runs `notebooks/architecture_and_docs.py`, which is built from these docs by `scripts/build_docs_notebook.py`. It
# MAGIC checks UC lineage, quarantine counts by rule, serving Delta vs Lakebase row counts, a metric view query and the
# MAGIC model's `@champion` alias.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Lakebase synced-table pipelines
# MAGIC
# MAGIC The bundle creates each `postgres_synced_tables.lb_<table>` resource with its own managed snapshot pipeline.
# MAGIC `refresh_lakebase` starts all 11 in parallel and waits for them. See `docs/lakebase.md`.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Run order
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC sequenceDiagram
# MAGIC   autonumber
# MAGIC   participant Dev as Developer
# MAGIC   participant DAB as databricks bundle
# MAGIC   participant WS as Workspace
# MAGIC   Dev->>DAB: bundle deploy
# MAGIC   DAB->>WS: schemas + grants, pipeline, jobs, Lakebase project/db/synced tables, Genie, dashboard, apps
# MAGIC   Dev->>DAB: bundle run gw_generate_mock_data
# MAGIC   WS-->>WS: landing files, then full pipeline refresh
# MAGIC   Dev->>DAB: bundle run gw_forecast_and_reorder
# MAGIC   WS-->>WS: train, score, reorder, metric views, serving, Lakebase sync
# MAGIC   Dev->>DAB: bundle run gw_lakebase_setup
# MAGIC   WS-->>WS: USE CATALOG, Lakebase DDL and app grants
# MAGIC   Dev->>DAB: bundle run gw_app / gw_supply_hub
# MAGIC </pre>
# MAGIC
# MAGIC On a first deploy into an empty workspace, the synced tables fail until `serving.*` exists. Run the jobs, then
# MAGIC `bundle deploy` again (see `docs/operations.md`).

# COMMAND ----------

# MAGIC %md
# MAGIC # Semantic layer, Genie and dashboard

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## `gold_semantic` metric views
# MAGIC
# MAGIC Built by the `build_semantic_layer` task (`src/semantic/build_metric_views.py`, metric view YAML spec 1.1). Every KPI
# MAGIC is defined once and used by Genie, the AI/BI dashboard and SQL users with `MEASURE()`.
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   subgraph dims[Conformed dims]
# MAGIC     DP[dim_product<br/>game system, faction,<br/>faction abbrev, grand alliance]
# MAGIC     DL[dim_transfer_lane]
# MAGIC     DT[dim_tariff<br/>scenario x territory x HS]
# MAGIC   end
# MAGIC   subgraph mvs[Metric views]
# MAGIC     SP[sales_performance<br/>order line]
# MAGIC     IH[inventory_health<br/>SKU x DC x day]
# MAGIC     SR[stockout_risk<br/>SKU x DC latest]
# MAGIC     FA[forecast_accuracy<br/>backtest + forward]
# MAGIC     SU[supplier_performance<br/>PO]
# MAGIC     SM[stock_move_costs<br/>SKU x lane x mode x scenario]
# MAGIC     LS[logistics_spend<br/>transfer]
# MAGIC   end
# MAGIC   DP --> SP & IH & SR & FA & SU & SM & LS
# MAGIC   mvs --> GEN[Genie space]
# MAGIC   mvs --> DASH[AI/BI dashboard]
# MAGIC </pre>
# MAGIC
# MAGIC | Metric view | Key measures |
# MAGIC |---|---|
# MAGIC | sales_performance | Net Sales, Demand Value, Lost Sales GBP / Pct, COGS, Gross Margin GBP / Pct, ASP, AOV, Unit / Line Fill Rate, OTIF, On-Time Delivery, Weekly Burn Rate Units, Weekly Net Sales Run Rate, Pre-order Unit Share |
# MAGIC | inventory_health | Avg On Hand Units / Value, Weekly Burn Rate (trailing 4 wk), Weeks of Supply, Stockout SKU Day Rate, Inventory Turns, Days Inventory Outstanding, Excess Stock Value |
# MAGIC | stockout_risk | Avg / Demand-Weighted Stockout Probability (within lead time, no further order), Lines At High Risk, Expected Lost Units / Sales GBP, Forward Weeks of Supply, Recommended Order Value |
# MAGIC | forecast_accuracy | Actual vs Forecast Units and GBP, WAPE, Forecast Accuracy, Naive WAPE, Bias, P90 Coverage, by horizon bucket |
# MAGIC | supplier_performance | On-Time / In-Full / OTIF Receipt Rate, Avg and P90 Lead Time, Lead Time vs Quoted, Open PO Units / Value |
# MAGIC | stock_move_costs | Variable / Freight / Handling / Destination Duty / Drawback / Net Duty per unit, Effective Net Duty Rate, Fixed Cost per Move, Cost per Unit at a reference move size, Landed Cost Uplift, Transit Days, CO2 |
# MAGIC | logistics_spend | Transfers, Units Moved, Freight Spend vs Quote, Handling, Customs, Duty Paid, Total Logistics Cost, Cost per Unit / kg, % of Goods Value, On-Time Transfer Rate |
# MAGIC
# MAGIC Stockout probability uses a normal model of lead-time demand: `sigma = sqrt(LT * sd_d^2 + d^2 * sd_LT^2)`, with Phi
# MAGIC from the logistic approximation (maximum error about 1.4e-4) and the standard normal loss function for expected
# MAGIC shortage.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Genie space (bundle-managed)
# MAGIC
# MAGIC `resources/genie.yml` deploys `genie/supply_chain.geniespace.json`, which
# MAGIC `python3 src/genie/create_genie_space.py --write` generates. The ids in the file are derived from its content, so
# MAGIC regenerating an unchanged definition gives an identical file.
# MAGIC - **Data sources:** 22 tables and metric views (gold, silver dims, gold_semantic, `gold.hub_*`).
# MAGIC - **Instructions:** domain rules (DC codes, SCD2 filter, faction shorthand, burn rate / WOS, tariff scenarios,
# MAGIC   hub statuses and the lost-sales rule).
# MAGIC - **Sample questions:** 16.
# MAGIC
# MAGIC Both apps get the space through a `genie_space` app resource.

# COMMAND ----------

# MAGIC %md
# MAGIC ## AI/BI dashboard
# MAGIC
# MAGIC `resources/dashboard.yml` deploys `dashboards/supply_chain_overview.lvdash.json`, which
# MAGIC `src/dashboards/build_supply_chain_overview.py` generates. Every dataset queries the metric views. There are two
# MAGIC pages: **Network overview**, and **Supply, logistics & data quality**. The dataset results are in
# MAGIC `evidence/dashboard/`.

# COMMAND ----------

# MAGIC %md
# MAGIC # Lakebase: operational serving
# MAGIC
# MAGIC **Lakebase Autoscaling** project `gw-supply` (Postgres 17), branch `production`, endpoint `primary`, database
# MAGIC `gw_ops`. Defined in `resources/lakebase.yml`.
# MAGIC
# MAGIC | Setting | Value | Why |
# MAGIC |---|---|---|
# MAGIC | `autoscaling_limit_min_cu` / `max_cu` | 0.5 / 2 | POC load |
# MAGIC | `suspend_timeout_duration` | **300s** | scale to zero after 5 minutes idle (cost control); the first request after a pause waits a few seconds for wake-up |
# MAGIC | owner role | `roles/clayton-tinsley` | the database owner; change it for another workspace |

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Schemas in `gw_ops`
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC erDiagram
# MAGIC   LAKEBASE_INVENTORY_POSITION ||--o{ LAKEBASE_DEMAND_FORECAST : "sku, dc_id"
# MAGIC   LAKEBASE_PRODUCTS ||--o{ LAKEBASE_INVENTORY_POSITION : sku
# MAGIC   LAKEBASE_PRODUCTS ||--o{ LAKEBASE_STOCK_MOVE_COSTS : sku
# MAGIC   LAKEBASE_DCS ||--o{ LAKEBASE_INVENTORY_POSITION : dc_id
# MAGIC   LAKEBASE_SUPPLIERS ||--o{ LAKEBASE_OPEN_PURCHASE_ORDERS : supplier_id
# MAGIC   LAKEBASE_PRODUCTS ||--o{ HUB_INVENTORY_MOVEMENTS : sku
# MAGIC   LAKEBASE_PRODUCTS ||--o{ HUB_FACTORY_ORDERS : sku
# MAGIC   HUB_INVENTORY_MOVEMENTS ||--o{ HUB_AUDIT_LOG : "entity_id"
# MAGIC   HUB_FACTORY_ORDERS ||--o{ HUB_AUDIT_LOG : "entity_id"
# MAGIC   HUB_INVENTORY_MOVEMENTS {
# MAGIC     text movement_id PK
# MAGIC     text sku
# MAGIC     text origin_dc_id
# MAGIC     text dest_dc_id
# MAGIC     text mode "Road Sea Air Courier"
# MAGIC     int units
# MAGIC     text status "Proposed Approved InTransit Received Rejected Cancelled"
# MAGIC     text source "Recommender Assistant User"
# MAGIC     date ship_date
# MAGIC     date eta
# MAGIC     numeric est_total_cost_gbp
# MAGIC     numeric lost_sales_avoided_gbp
# MAGIC     numeric lost_sales_created_gbp
# MAGIC     text proposed_by
# MAGIC     text approved_by "never the assistant"
# MAGIC   }
# MAGIC   HUB_FACTORY_ORDERS {
# MAGIC     text order_id PK
# MAGIC     text sku
# MAGIC     text dc_id
# MAGIC     text supplier_id
# MAGIC     int units
# MAGIC     date order_date
# MAGIC     int lead_time_days
# MAGIC     date promised_date
# MAGIC     text status "Proposed Approved Received Rejected Cancelled"
# MAGIC     text approved_by "never the assistant"
# MAGIC   }
# MAGIC   HUB_AUDIT_LOG {
# MAGIC     bigserial audit_id PK
# MAGIC     text entity
# MAGIC     text entity_id
# MAGIC     text action
# MAGIC     text actor
# MAGIC     jsonb before
# MAGIC     jsonb after
# MAGIC   }
# MAGIC </pre>
# MAGIC
# MAGIC | Schema | Tables | Written by |
# MAGIC |---|---|---|
# MAGIC | `lakebase` | products, dcs, inventory_position, sku_dc_params, demand_forecast, open_purchase_orders, stock_move_costs, suppliers, supplier_lead_times, reorder_recommendations, kpi_weekly | synced tables (read-only) |
# MAGIC | `hub` | inventory_movements, factory_orders, audit_log | supply chain hub (service principal) |
# MAGIC | `app` | reorder_approvals | reorder planner app (service principal) |
# MAGIC
# MAGIC The DDL is in `src/lakebase/setup_lakebase.py`. The CHECK constraints `mv_needs_human_approver` and
# MAGIC `fo_needs_human_approver` reject any `Approved` / `In Transit` / `Received` row without an approver, or whose
# MAGIC approver is the assistant.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Sync: Delta to Postgres
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   G[(gold / gold_semantic / silver)] --> BS[build_serving_tables<br/>CTAS + PK checks] --> SV[(serving.* Delta)]
# MAGIC   SV -->|postgres_synced_tables<br/>SNAPSHOT pipeline| PG[(gw_ops.lakebase.*)]
# MAGIC   SV -.->|UC online view| UCV[(catalog.lakebase.*)]
# MAGIC   RL[refresh_lakebase task] -->|start_update x11| PIPES[[11 sync pipelines]]
# MAGIC   PIPES --> PG
# MAGIC   RL -->|count Delta vs Postgres| CHECK{equal?}
# MAGIC </pre>
# MAGIC
# MAGIC Each synced table is a bundle resource (`synced_table_id: <catalog>.lakebase.<table>`, source
# MAGIC `<catalog>.serving.<table>`, primary key from `src/serving/build_serving_tables.py`, policy `SNAPSHOT`). The daily
# MAGIC job refreshes all of them and fails if any Postgres count differs from Delta
# MAGIC (`evidence/04_integrated_daily_run_refresh_lakebase.log`).

# COMMAND ----------

# MAGIC %md
# MAGIC ## Write-back: Postgres to Delta
# MAGIC
# MAGIC `land_approvals` (`src/lakebase/approvals_to_uc.py`) reads `app.reorder_approvals`, `hub.inventory_movements` and
# MAGIC `hub.factory_orders` with an OAuth credential:
# MAGIC - `gold.reorder_approvals` is MERGEd (append-only).
# MAGIC - `gold.hub_*` are overwritten with the current state.
# MAGIC
# MAGIC The Genie space and the dashboard can then query planner decisions.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Connecting
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC sequenceDiagram
# MAGIC   participant App as App / job
# MAGIC   participant SDK as databricks-sdk (w.postgres)
# MAGIC   participant EP as Lakebase endpoint
# MAGIC   App->>SDK: get_endpoint(projects/gw-supply/.../endpoints/primary)
# MAGIC   SDK-->>App: hosts.host
# MAGIC   App->>SDK: generate_database_credential(endpoint)
# MAGIC   SDK-->>App: OAuth token (about 1 h)
# MAGIC   App->>EP: psycopg connect(user = SP client id or user email, password = token, sslmode=require)
# MAGIC   Note over EP: endpoint wakes from zero if suspended
# MAGIC </pre>
# MAGIC
# MAGIC - **Apps** get `PGHOST`, `PGDATABASE` and `PGUSER` from their `postgres` app resource. The hub's pool
# MAGIC   (`hub/backend/db.py`) mints a fresh token for every new connection, so token expiry never breaks a request.
# MAGIC - **Jobs** use `src/lakebase/pg.py`.

# COMMAND ----------

# MAGIC %md
# MAGIC # Supply chain management hub (`gw-supply-hub`)
# MAGIC
# MAGIC A Databricks App: FastAPI (`hub/app.py`, `hub/backend/`) serves a single-page UI (`hub/static/`, Alpine.js and
# MAGIC ECharts vendored, no build step). The REST contract is in `hub/API.md`. The app resources are in
# MAGIC `resources/hub_app.yml`: the Lakebase `postgres` resource, the `databricks-claude-sonnet-5-5` serving endpoint
# MAGIC (CAN_QUERY) and the bundle's Genie space (CAN_RUN).

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Components
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   UI[Browser SPA<br/>Executive summary, Inventory,<br/>Stock moves, Factory orders,<br/>Assistant drawer] -->|/api/*| RC[routes_core.py]
# MAGIC   UI -->|/api/chat| RCH[routes_chat.py]
# MAGIC   RC --> SVC[service.py<br/>CRUD, transitions,<br/>human approval, audit]
# MAGIC   RCH --> AG[agent.py<br/>tool loop, max 8 rounds]
# MAGIC   AG --> SVC
# MAGIC   AG --> GN[genie.py] --> GS[Genie space]
# MAGIC   AG --> LLM[[Claude Sonnet 5.5<br/>serving endpoint]]
# MAGIC   SVC --> EN[engine.py<br/>projection, risk, E&O,<br/>recommenders]
# MAGIC   EN -->|10 min cache| LBS[(lakebase.* synced)]
# MAGIC   EN -->|recompute on any hub write| HUB[(hub.*)]
# MAGIC   SVC --> HUB
# MAGIC </pre>

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Planning engine (`hub/backend/engine.py`)
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart TB
# MAGIC   base[Base data, cached 10 min<br/>inventory_position, demand_forecast, open POs,<br/>stock_move_costs, sku_dc_params, products] --> flows
# MAGIC   hubrows[hub.* rows, read fresh<br/>cache key = count + max updated_at] --> flows
# MAGIC   flows[Committed flows per SKU x DC x day<br/>+ open POs at promised date, overdue at as-of + 7<br/>+ Approved / Received factory orders at promised date<br/>- approved moves at origin on ship date<br/>+ approved moves at destination on ETA] --> sim
# MAGIC   sim[Daily simulation, 90 days<br/>avail = on_hand + inbound<br/>sold = min avail, demand<br/>lost = demand - sold] --> out
# MAGIC   out[Per SKU x DC<br/>projected on hand d28 / d90, days of cover,<br/>stockout probability d14 / d28 normal approximation,<br/>lost units and lost sales x ASP,<br/>excess over 17 wks cover, obsolete stock]
# MAGIC </pre>
# MAGIC
# MAGIC ### Movement recommender: never create lost sales unless more are avoided
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart TB
# MAGIC   A[SKU x DC with projected lost sales] --> B[each other DC as donor<br/>x each mode on the lane<br/>x quantities in case-pack steps, up to 40 steps]
# MAGIC   B --> C[ship = as-of + 1, ETA = ship + ceil transit days]
# MAGIC   C --> D[re-simulate donor and destination]
# MAGIC   D --> E["avoided = destination lost sales before - after<br/>created = donor lost sales after - before<br/>cost = max(min charge, fixed + freight) + handling + insurance + net duty"]
# MAGIC   E --> F{"created < avoided<br/>AND cost + created < avoided"}
# MAGIC   F -- no --> X[discard]
# MAGIC   F -- yes --> G[keep the option with the largest<br/>net benefit = avoided - created - cost]
# MAGIC   G --> H[skip SKU x lane pairs that already have a Proposed move]
# MAGIC </pre>
# MAGIC
# MAGIC Factory-order suggestions cover the lost sales that remain. They use the SKU's supplier and lead time from
# MAGIC `sku_dc_params`, round to case pack, and flag orders that land after the projected stockout.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Human in the loop
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC sequenceDiagram
# MAGIC   autonumber
# MAGIC   actor P as Planner
# MAGIC   participant UI as Hub UI
# MAGIC   participant API as service.py
# MAGIC   participant EN as engine.py
# MAGIC   participant PG as Lakebase hub.*
# MAGIC   P->>UI: Create proposal (from a recommendation or manually)
# MAGIC   UI->>API: POST /api/movements/evaluate (live, as the form changes)
# MAGIC   API->>EN: evaluate against the committed state
# MAGIC   EN-->>UI: costs, avoided, created, net benefit, meets_rule
# MAGIC   UI->>API: POST /api/movements
# MAGIC   API->>PG: INSERT status=Proposed, proposed_by=user + audit row
# MAGIC   P->>UI: Approve (confirmation modal shows the economics)
# MAGIC   UI->>API: POST /api/movements/{id}/approve
# MAGIC   API->>API: require_human: X-Forwarded-Email present, not the assistant
# MAGIC   API->>EN: re-evaluate now (earlier approvals may have changed the picture)
# MAGIC   alt rule still holds
# MAGIC     API->>PG: UPDATE status=Approved, approved_by=user + audit (CHECK: approver not assistant)
# MAGIC     API-->>UI: 200 + new evaluation
# MAGIC     Note over EN: the hub write changes the cache key, so projections and recommendations recompute
# MAGIC   else rule now fails
# MAGIC     API-->>UI: 409 Blocked: avoided / created / cost
# MAGIC   end
# MAGIC </pre>
# MAGIC
# MAGIC **Status transitions**
# MAGIC - Movements: Proposed → Approved / Rejected (delete only while Proposed); Approved → In Transit → Received;
# MAGIC   Approved / In Transit → Cancelled.
# MAGIC - Factory orders: Proposed → Approved / Rejected; Approved → Received / Cancelled.
# MAGIC - Approved factory orders can still be edited (units, lead time, promised date), and each edit is audited.

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Assistant (`hub/backend/agent.py`)
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC sequenceDiagram
# MAGIC   actor U as User
# MAGIC   participant CH as /api/chat
# MAGIC   participant AG as agent loop
# MAGIC   participant LLM as Claude Sonnet 5.5
# MAGIC   participant T as tools
# MAGIC   U->>CH: messages
# MAGIC   CH->>AG: run(messages, user)
# MAGIC   loop up to 8 tool rounds
# MAGIC     AG->>LLM: messages + tool schemas
# MAGIC     LLM-->>AG: tool calls
# MAGIC     AG->>T: ask_genie / get_inventory / get_sku_detail / search_products /<br/>get_recommendations / evaluate_movement / list_pending
# MAGIC     AG->>T: propose_inventory_movement / propose_factory_order<br/>status=Proposed, source=Assistant, proposed_by="assistant (for user)"
# MAGIC     T-->>AG: results (15 rows / 6,000 chars max)
# MAGIC   end
# MAGIC   AG-->>U: reply + proposal cards + Genie tables
# MAGIC   Note over U,T: There is no approve or reject tool. Approval is a human button in the UI,<br/>and the database rejects an assistant approver.
# MAGIC </pre>
# MAGIC
# MAGIC `propose_inventory_movement` re-checks the lost-sales rule and refuses to queue a move that fails it. The system
# MAGIC prompt says the assistant only proposes, must never claim something was approved, and refuses approval requests.
# MAGIC The assistant reaches Genie through the SDK (`w.genie`), using the space id from the app's `genie-space` resource.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Evidence
# MAGIC
# MAGIC `scripts/hub_smoke_test.py` runs the loop end to end against the deployed app and live Lakebase:
# MAGIC recommendation, proposal, the assistant refusing to approve, human approval, recalculation, factory order edits,
# MAGIC the rule blocking a bad move, and cleanup. The transcript is in `evidence/hub/lifecycle_test.log`.

# COMMAND ----------

# MAGIC %md
# MAGIC # Governance and security

# COMMAND ----------

# MAGIC %md-sandbox
# MAGIC ## Unity Catalog layout (`fe_bar_tinsley_catalog`)
# MAGIC
# MAGIC <script type="module">
# MAGIC import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
# MAGIC mermaid.initialize({ startOnLoad: false });
# MAGIC await mermaid.run();
# MAGIC </script>
# MAGIC
# MAGIC <pre class="mermaid">
# MAGIC flowchart LR
# MAGIC   vol[(bronze.raw_landing<br/>Volume)] --> bronze --> silver --> gold
# MAGIC   bronze --> quarantine
# MAGIC   gold --> gold_semantic
# MAGIC   silver --> gold_semantic
# MAGIC   gold --> serving --> lakebase
# MAGIC   gold --> ml
# MAGIC   style quarantine stroke:#d03b3b
# MAGIC </pre>
# MAGIC
# MAGIC | Schema | Contents | Who reads it |
# MAGIC |---|---|---|
# MAGIC | bronze | raw `<entity>_raw` streaming tables, the landing Volume | pipeline |
# MAGIC | silver | typed and conformed dims and facts, `dim_product` SCD2 | apps (SELECT), Genie |
# MAGIC | quarantine | rows that failed silver rules, with `_failed_rules` | data stewards only (no app grant) |
# MAGIC | gold | aggregates, forecasts, recommendations, landed decisions | apps (SELECT), Genie, dashboard |
# MAGIC | gold_semantic | metric views and conformed dims | apps (SELECT), Genie, dashboard |
# MAGIC | serving | Delta sources of the Lakebase synced tables | sync pipelines |
# MAGIC | lakebase | UC online views of the Postgres synced tables | (federated) |
# MAGIC | ml | `demand_forecaster` model (`@champion` alias) | jobs |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Grants, all declared in the bundle
# MAGIC
# MAGIC | Grant | Declared in |
# MAGIC |---|---|
# MAGIC | `USE SCHEMA`, `SELECT` on silver, gold and gold_semantic for **both app service principals** | `databricks.yml` (`grants` on each schema, principals resolved from `${resources.apps.<app>.service_principal_client_id}`) |
# MAGIC | `USE CATALOG` for both app service principals | `gw_lakebase_setup` task `uc_catalog_grants` (the catalog pre-exists outside the bundle) |
# MAGIC | Genie `CAN_RUN`, serving endpoint `CAN_QUERY`, SQL warehouse `CAN_USE` | app resources in `resources/app.yml` and `resources/hub_app.yml` |
# MAGIC | Postgres: SELECT on `lakebase.*`; read/write on `app.*` (reorder planner) or `hub.*` (hub) | `src/lakebase/setup_lakebase.py` (per-app grant lists) |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Data quality
# MAGIC
# MAGIC The quarantine pattern is described in `docs/pipelines.md`. Bad rows are never silently dropped; they stay
# MAGIC queryable in `quarantine.<entity>` with the rules they failed, the source file and the time they were quarantined.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Human approval controls
# MAGIC
# MAGIC | Layer | Control |
# MAGIC |---|---|
# MAGIC | UI | approve and reject always open a confirmation modal showing the economics; a move that fails the rule can't be approved |
# MAGIC | API | `auth.require_human`: needs the platform's `X-Forwarded-Email` and rejects any actor containing "assistant" |
# MAGIC | Service | approval re-evaluates the move against the current committed state, and returns 409 if the lost-sales rule now fails |
# MAGIC | Assistant | no approve or reject tool; proposals are written as `source = 'Assistant'`, `proposed_by = 'assistant (for <user>)'` |
# MAGIC | Database | CHECK constraints require a non-assistant approver for any Approved / In Transit / Received row |
# MAGIC | Audit | every create, update, approve, reject and delete writes `hub.audit_log` with before and after JSON, in the same transaction |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Data and secrets
# MAGIC
# MAGIC - **Synthetic data only.** Games Workshop is an illustrative brand; there is no customer data.
# MAGIC - **Logistics and tariff rates are simulated** and illustrative. They are not customs advice.
# MAGIC - **No secrets in the repo.** Apps and jobs use OAuth (service principal or job identity), and Lakebase uses
# MAGIC   short-lived OAuth credentials. `scripts/capture_evidence.py` scrubs tokens from logs.

# COMMAND ----------

# MAGIC %md
# MAGIC # Operations: deploy, run, evidence, troubleshooting

# COMMAND ----------

# MAGIC %md
# MAGIC ## Deploy and run (bundle only)
# MAGIC
# MAGIC ```bash
# MAGIC databricks auth login --host https://<workspace> --profile fe-bar
# MAGIC export DATABRICKS_CONFIG_PROFILE=fe-bar          # target dev sets warehouse_id
# MAGIC
# MAGIC databricks bundle validate
# MAGIC databricks bundle deploy
# MAGIC databricks bundle run gw_generate_mock_data      # landing files + full pipeline refresh (about 4 min)
# MAGIC databricks bundle run gw_forecast_and_reorder    # retrain=true by default (about 10 min); --params retrain=false to score only
# MAGIC databricks bundle run gw_lakebase_setup          # USE CATALOG + Lakebase DDL and grants for both apps
# MAGIC databricks bundle run gw_app
# MAGIC databricks bundle run gw_supply_hub
# MAGIC ```
# MAGIC
# MAGIC **First deploy into an empty workspace:**
# MAGIC 1. `bundle deploy` creates everything except the Lakebase synced tables, which fail because `serving.*` doesn't
# MAGIC    exist yet.
# MAGIC 2. Run `gw_generate_mock_data` and `gw_forecast_and_reorder`.
# MAGIC 3. Run `bundle deploy` again to create the synced tables.
# MAGIC 4. Run `gw_lakebase_setup` and both apps.
# MAGIC
# MAGIC For another workspace, change `resources/lakebase.yml` → `postgres_databases.gw_ops.role` (the Postgres owner role)
# MAGIC and the `warehouse_id` variable.
# MAGIC
# MAGIC **Single task:** `databricks bundle run gw_forecast_and_reorder --only build_serving_tables`.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Generated artefacts
# MAGIC
# MAGIC Regenerate these from code rather than editing them by hand:
# MAGIC
# MAGIC | Artefact | Generator |
# MAGIC |---|---|
# MAGIC | `genie/supply_chain.geniespace.json` | `python3 src/genie/create_genie_space.py --write` |
# MAGIC | `dashboards/supply_chain_overview.lvdash.json` | `python3 src/dashboards/build_supply_chain_overview.py` |
# MAGIC | `docs/diagrams/lineage_*.mmd`, the lineage block in `docs/pipelines.md` | `python3 scripts/generate_lineage_docs.py` |
# MAGIC | `notebooks/architecture_and_docs.py` | `python3 scripts/build_docs_notebook.py` |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Evidence capture
# MAGIC
# MAGIC ```bash
# MAGIC python3 scripts/capture_evidence.py sql --warehouse-id <wh>
# MAGIC python3 scripts/capture_evidence.py semantic --warehouse-id <wh>
# MAGIC python3 scripts/capture_evidence.py dashboard --warehouse-id <wh>
# MAGIC python3 scripts/capture_evidence.py job-logs --job gw_forecast_and_reorder --prefix 04_integrated_daily_run
# MAGIC python3 scripts/capture_evidence.py genie
# MAGIC python3 scripts/capture_evidence.py status
# MAGIC python3 scripts/hub_smoke_test.py
# MAGIC ```
# MAGIC
# MAGIC All output is text (`.log`, `.csv`, `.json`) under `evidence/`, indexed in `evidence/README.md`.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Cost controls (POC)
# MAGIC
# MAGIC - Lakebase Autoscaling scales to zero after **5 minutes** idle (0.5–2 CU).
# MAGIC - The daily job schedule is **paused**; run it on demand.
# MAGIC - All jobs, the pipeline and the warehouse are serverless. Apps keep running until stopped:
# MAGIC   `databricks apps stop gw-supply-hub`.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Troubleshooting
# MAGIC
# MAGIC | Symptom | Cause / fix |
# MAGIC |---|---|
# MAGIC | First hub request takes several seconds | Lakebase is waking from zero; the UI shows "waking the database" |
# MAGIC | `deployment lock` on `bundle deploy` | another deploy is running; wait and retry |
# MAGIC | Synced table missing rows | run `bundle run gw_forecast_and_reorder --only build_serving_tables+`; refresh_lakebase fails on any Delta / Postgres mismatch |
# MAGIC | App can't read a table | rerun `gw_lakebase_setup` (Postgres grants and USE CATALOG) and `bundle deploy` (schema grants) |
# MAGIC | `ModuleNotFoundError` in a job | serverless runs the file without `__file__`; the scripts fall back to the working directory for sibling imports |
# MAGIC | CLI JSON parse errors inside the repo | the CLI prints bundle hints when run inside a bundle folder; run account-level commands from another directory |

# COMMAND ----------

# MAGIC %md
# MAGIC ## Live checks
# MAGIC
# MAGIC Run these on serverless or a SQL warehouse. They read the same objects the docs describe.

# COMMAND ----------

dbutils.widgets.text("catalog", "fe_bar_tinsley_catalog")
catalog = dbutils.widgets.get("catalog")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Table lineage into silver, gold, gold_semantic and serving (Unity Catalog)

# COMMAND ----------

display(spark.sql(f"""
SELECT source_table_full_name, target_table_full_name, collect_set(entity_type) AS via, max(event_time) AS last_seen
FROM system.access.table_lineage
WHERE target_table_catalog = '{catalog}' AND source_table_catalog = '{catalog}'
  AND target_table_schema IN ('silver', 'gold', 'gold_semantic', 'serving')
  AND event_time > current_timestamp() - INTERVAL 7 DAYS
GROUP BY ALL ORDER BY target_table_full_name, source_table_full_name"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Quarantine: rows held back per feed and rule

# COMMAND ----------

tables = [r.tableName for r in spark.sql(f"SHOW TABLES IN {catalog}.quarantine").collect()]
display(spark.sql(" UNION ALL ".join(
    f"SELECT '{t}' AS entity, rule, COUNT(*) AS rows FROM {catalog}.quarantine.{t} "
    f"LATERAL VIEW explode(_failed_rules) r AS rule GROUP BY rule" for t in tables) + " ORDER BY entity, rows DESC"))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Lakebase: serving Delta tables vs their synced Postgres copies (UC online views)

# COMMAND ----------

rows = []
for t in [r.tableName for r in spark.sql(f"SHOW TABLES IN {catalog}.serving").collect()]:
    delta = spark.table(f"{catalog}.serving.{t}").count()
    try:
        synced = spark.table(f"{catalog}.lakebase.{t}").count()
    except Exception as e:  # the online view needs Lakebase awake; it scales to zero when idle
        synced = None
    rows.append((t, delta, synced, delta == synced))
display(spark.createDataFrame(rows, "table string, delta_rows long, lakebase_rows long, match boolean"))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Metric views: one governed definition

# COMMAND ----------

display(spark.sql(f"""
SELECT `Game System`, MEASURE(`Net Sales GBP`) AS net_sales, MEASURE(`Gross Margin Pct`) AS gm_pct,
       MEASURE(`Lost Sales GBP`) AS lost_sales, MEASURE(`Weekly Burn Rate Units`) AS weekly_burn
FROM {catalog}.gold_semantic.sales_performance GROUP BY ALL ORDER BY net_sales DESC"""))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Model registry: the champion demand forecaster

# COMMAND ----------

from mlflow import MlflowClient
import mlflow
mlflow.set_registry_uri("databricks-uc")
mv = MlflowClient().get_model_version_by_alias(f"{catalog}.ml.demand_forecaster", "champion")
print(f"{catalog}.ml.demand_forecaster v{mv.version} (run {mv.run_id})")
