# fe_bar: Games Workshop distribution reorder planner on Databricks

**Industry:** consumer products / hobby retail distribution. **Customer problem:** a miniatures and paints maker ships
234 active SKUs through four distribution centres (Memphis, Nottingham, Rotterdam, Sydney). Release-driven demand
spikes (pre-order Saturdays, new editions, Black Friday) and long, variable supplier lead times cause stockouts on
fast movers while slow lines tie up working capital. Planners rebuild reorder spreadsheets weekly, so they react too late.

This prototype replaces that with one integrated flow: raw files to a governed medallion, then a demand forecast and
reorder policy, then operational serving in Lakebase where planners approve orders in an app. Decisions flow back into
Unity Catalog, and anyone can ask questions in plain English through Genie.

> All data is synthetic, produced by `src/data_gen/generate_mock_data.py`. Games Workshop is used as an illustrative
> brand only. It is not a customer engagement and no real company data is used.

**Run evidence is in [`evidence/`](evidence/)**. See [`evidence/README.md`](evidence/README.md) for what each file proves.
**Business deck:** [`deck/fe_bar_deck.md`](deck/fe_bar_deck.md).

## End-to-end journey

```
 synthetic CSV/NDJSON (DQ issues injected)
        │  UC Volume  /Volumes/<catalog>/bronze/raw_landing
        ▼
 ┌─ Lakeflow Declarative Pipeline (serverless) ─────────────────────────────┐
 │ bronze  Auto Loader, raw strings + _source_file/_ingest_ts                 │
 │ silver  typed, deduped, expectations (drop/warn), SCD2 dim_product (AUTO CDC)│
 │ gold    daily demand, inventory position, lead-time stats, ABC/XYZ, KPIs  │
 └───────────────────────────────────────────────────────────────────────────┘
        │  Unity Catalog: catalog/schemas, comments, grants, lineage, model registry
        ▼
 ML job: LightGBM direct multi-horizon forecast (mean + P90) → ml.demand_forecaster@champion
         → gold.demand_forecast → safety stock / ROP / EOQ → gold.reorder_recommendations
        │
        ├──► Lakebase (Postgres)  synced table planner.reorder_recommendations  (snapshot sync)
        │       ▲  app.reorder_approvals  ← planner decisions (OLTP inserts from the app)
        │       └── registered in UC as catalog gw_lakebase → job lands decisions in gold.reorder_approvals
        │
        ├──► gold_semantic: UC metric views (sales & margin, inventory health, stockout risk,
        │    forecast accuracy, supplier performance), the governed KPI definitions
        │
        ├──► Genie space over gold + silver + metric views (+ planner decisions), with domain instructions
        │
        └──► Databricks App (Streamlit): network overview, reorder approvals (Lakebase), SKU drilldown,
             stock move planner (lane x mode x tariff scenario what-if), Ask Genie
```

| Stage | Where |
|---|---|
| Lakeflow ingest | `resources/medallion.pipeline.yml`, `src/pipeline/{bronze,silver,gold}.py`, `resources/data_gen.job.yml` |
| Unity Catalog governance | `databricks.yml` (schemas, volume), table comments, expectations, `scripts/workspace_setup.py` (grants), UC model registry |
| Lakebase operational serving | `resources/lakebase.yml` (instance, UC database catalog, synced table, setup job), `scripts/lakebase_setup.py`, `src/lakebase/*`, `app/lib/lakebase.py` |
| ML | `src/ml/train_forecast.py`, `score_forecast.py`, `reorder_calc.py`, `resources/forecast.job.yml` |
| Semantic layer (UC metric views) | `src/semantic/build_metric_views.py` → schema `gold_semantic` |
| Genie | `src/genie/create_genie_space.py` |
| Databricks App | `app/`, `resources/app.yml` |

## Semantic layer: `gold_semantic` metric views

Built by the `build_semantic_layer` task of the daily job. Every view can be sliced by **Game System** (range),
**Product Type**, **Faction**, **Faction Abbrev** (SM, AdMech, CSM, ...), **Grand Alliance**, **DC**, **DC Region**,
ABC/XYZ class and time. Query them with `MEASURE()`:

```sql
SELECT `Faction Abbrev`, MEASURE(`Net Sales GBP`), MEASURE(`Gross Margin Pct`), MEASURE(`Weekly Burn Rate Units`)
FROM fe_bar_tinsley_catalog.gold_semantic.sales_performance
WHERE `Game System` = 'Warhammer 40,000' GROUP BY ALL
```

| Metric view | Grain | Key measures |
|---|---|---|
| `sales_performance` | order line | Net Sales, Demand Value, **Lost Sales GBP / %**, COGS, **Gross Margin GBP / %**, ASP, AOV, Unit / Line Fill Rate, OTIF, On-Time Delivery, **Weekly Burn Rate Units**, Weekly Net Sales Run Rate, Pre-order Share |
| `inventory_health` | SKU × DC × day | Avg On Hand Units / Value, **Weekly Burn Rate** (trailing 4 wk), **Weeks of Supply**, Stockout SKU-Day Rate, Inventory Turns, DIO, Excess Stock Value (>17 wks cover or no demand) |
| `stockout_risk` | SKU × DC (latest) | **Stockout probability** within lead time if no further order is placed (normal lead-time demand model), Lines at High Risk, **Expected Lost Units / Lost Sales GBP**, Forward Weeks of Supply, Recommended Order Value |
| `forecast_accuracy` | SKU × DC × target day | **Actual vs Forecast** units and GBP (backtest with actuals + forward), WAPE, Forecast Accuracy, Naive WAPE, Bias, P90 Coverage, by horizon bucket |
| `stock_move_costs` | SKU × lane × mode × tariff scenario | What-if cost to move stock between DCs: freight, handling, insurance, **destination duty**, **drawback** of duty already paid, **net duty**, effective net duty rate, fixed cost per move, cost per unit at a typical move size, landed-cost uplift, transit days, CO2 |
| `logistics_spend` | historical transfer | Transfers, units moved, freight spend vs quote, handling, customs fees, **duty paid**, total logistics cost, cost per unit / per kg, % of goods value, on-time transfer rate |
| `supplier_performance` | purchase order | On-Time / In-Full / OTIF Receipt Rate, Avg and P90 Lead Time, Lead Time vs Quoted, Open PO Units / Value |

Conformed dims in the same schema: `dim_product` (game system, faction, faction abbreviation, grand alliance),
`dim_transfer_lane` (current rate card per lane × mode) and `dim_tariff` (duty by destination × shipped-from
territory × HS heading × **scenario**: Baseline, US additional 25%, US tariff removed, UK-EU preference lapses, with
effective dates such as the US additional tariff from 2025-04-05).

### Stock moves, tariffs and logistics costs (simulated)

`src/data_gen/generate_logistics_data.py` lands quarterly lane rate cards (road, sea, air and courier between all four
DCs), a tariff schedule, an HS classification and 2 years of historical stock transfers with actual freight,
handling, customs, insurance and duty. Lakeflow builds `silver.dim_transfer_lane`, `silver.dim_tariff`,
`silver.fct_stock_transfer` and `gold.stock_move_cost_matrix`:

```
total move cost = fixed_cost_per_move_total_gbp + units × variable_cost_per_unit_gbp
variable cost   = freight (kg × rate) + handling out/in + insurance + destination duty − drawback on re-export
```

All goods are UK-made, so preference depends on where stock ships *from*. Stock sent straight from Nottingham enters
the EU and Australia duty-free. Stock re-shipped from Memphis or Sydney loses proof of origin and pays MFN duty.
US-bound stock pays MFN plus the additional tariff, and US duty-paid stock that is re-exported recovers 99% as
drawback. These rates are illustrative and are not customs advice.
`evidence/sql/semantic_speculative_move_admech_sydney_to_nottingham.csv` shows a speculative move query that
joins excess stock, destination stockout risk and move cost.
The app's **Stock move planner** page (`app/pages/5_Stock_Move_Planner.py`) is the interactive version. It suggests
a move quantity from cover at both ends, prices every mode, flags the cheapest mode that arrives before the projected
stockout, nets the cost against the lost sales the move avoids, and charts the cost under every tariff scenario.

## Data quality: quarantine

Every generated feed has 0.1–3% bad records appended (`src/data_gen/dq_injection.py`): null keys, unknown
SKUs, customers, suppliers or order lines, non-positive quantities, zero prices, invalid currencies, deliveries
before ship dates, duty rates keyed as percentages, negative freight and unknown transport modes. Silver uses a
**quarantine pattern** (`quarantined_table` in `src/pipeline/silver.py`):

- a staged view evaluates each rule as a Lakeflow expectation and tags every row with `_failed_rules`
- clean rows go to `silver.<entity>`, deduplicated after the split so a bad copy never displaces the good record
- failing rows go to `quarantine.<entity>` with the rule names, `_source_file` and `_quarantined_at`, ready to fix
  and replay. The `quarantine` schema is for data stewards only; the app has no access.

Evidence: `evidence/sql/dq_quarantine_by_rule.csv` and `evidence/sql/dq_expectations_latest_update.csv`.

## Run it

```bash
databricks auth login --host https://<workspace> --profile fe-bar
export DATABRICKS_CONFIG_PROFILE=fe-bar WH=<serverless-warehouse-id>

databricks bundle deploy --var warehouse_id=$WH
databricks bundle run gw_generate_mock_data   --var warehouse_id=$WH   # synthetic data (+ logistics, bad rows) + full pipeline refresh
databricks bundle run gw_forecast_and_reorder --var warehouse_id=$WH   # land decisions, train, score, reorder, sync Lakebase
databricks bundle run gw_lakebase_setup       --var warehouse_id=$WH   # Postgres decision table + app grants

python3 src/genie/create_genie_space.py --warehouse-id $WH             # prints space_id -> app/app.yaml GENIE_SPACE_ID
databricks bundle deploy --var warehouse_id=$WH && databricks bundle run gw_app --var warehouse_id=$WH
python3 scripts/workspace_setup.py grants --warehouse-id $WH --genie-space-id <space_id>

# capture evidence
python3 scripts/capture_evidence.py sql --warehouse-id $WH
python3 scripts/capture_evidence.py semantic --warehouse-id $WH
python3 scripts/capture_evidence.py job-logs --job gw_forecast_and_reorder --prefix 02_forecast
python3 scripts/capture_evidence.py genie --space-id <space_id>
python3 scripts/capture_evidence.py status
```

The catalog defaults to `fe_bar_tinsley_catalog` (override with `--var catalog=...`). On a first deploy into an empty
workspace, `resources/lakebase.yml` needs `gold.reorder_recommendations` to exist, so run the two jobs before adding it.
