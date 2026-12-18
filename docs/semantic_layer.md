# Semantic layer, Genie and dashboard

## `gold_semantic` metric views

Built by the `build_semantic_layer` task (`src/semantic/build_metric_views.py`, metric view YAML spec 1.1). Every KPI
is defined once and used by Genie, the AI/BI dashboard and SQL users with `MEASURE()`.

```mermaid
flowchart LR
  subgraph dims[Conformed dims]
    DP[dim_product<br/>game system, faction,<br/>faction abbrev, grand alliance]
    DL[dim_transfer_lane]
    DT[dim_tariff<br/>scenario x territory x HS]
  end
  subgraph mvs[Metric views]
    SP[sales_performance<br/>order line]
    IH[inventory_health<br/>SKU x DC x day]
    SR[stockout_risk<br/>SKU x DC latest]
    FA[forecast_accuracy<br/>backtest + forward]
    SU[supplier_performance<br/>PO]
    SM[stock_move_costs<br/>SKU x lane x mode x scenario]
    LS[logistics_spend<br/>transfer]
  end
  DP --> SP & IH & SR & FA & SU & SM & LS
  mvs --> GEN[Genie space]
  mvs --> DASH[AI/BI dashboard]
```

| Metric view | Key measures |
|---|---|
| sales_performance | Net Sales, Demand Value, Lost Sales GBP / Pct, COGS, Gross Margin GBP / Pct, ASP, AOV, Unit / Line Fill Rate, OTIF, On-Time Delivery, Weekly Burn Rate Units, Weekly Net Sales Run Rate, Pre-order Unit Share |
| inventory_health | Avg On Hand Units / Value, Weekly Burn Rate (trailing 4 wk), Weeks of Supply, Stockout SKU Day Rate, Inventory Turns, Days Inventory Outstanding, Excess Stock Value |
| stockout_risk | Avg / Demand-Weighted Stockout Probability (within lead time, no further order), Lines At High Risk, Expected Lost Units / Sales GBP, Forward Weeks of Supply, Recommended Order Value |
| forecast_accuracy | Actual vs Forecast Units and GBP, WAPE, Forecast Accuracy, Naive WAPE, Bias, P90 Coverage, by horizon bucket |
| supplier_performance | On-Time / In-Full / OTIF Receipt Rate, Avg and P90 Lead Time, Lead Time vs Quoted, Open PO Units / Value |
| stock_move_costs | Variable / Freight / Handling / Destination Duty / Drawback / Net Duty per unit, Effective Net Duty Rate, Fixed Cost per Move, Cost per Unit at a reference move size, Landed Cost Uplift, Transit Days, CO2 |
| logistics_spend | Transfers, Units Moved, Freight Spend vs Quote, Handling, Customs, Duty Paid, Total Logistics Cost, Cost per Unit / kg, % of Goods Value, On-Time Transfer Rate |

Stockout probability uses a normal model of lead-time demand: `sigma = sqrt(LT * sd_d^2 + d^2 * sd_LT^2)`, with Phi
from the logistic approximation (maximum error about 1.4e-4) and the standard normal loss function for expected
shortage.

## Genie space (bundle-managed)

`resources/genie.yml` deploys `genie/supply_chain.geniespace.json`, which
`python3 src/genie/create_genie_space.py --write` generates. The ids in the file are derived from its content, so
regenerating an unchanged definition gives an identical file.
- **Data sources:** 22 tables and metric views (gold, silver dims, gold_semantic, `gold.hub_*`).
- **Instructions:** domain rules (DC codes, SCD2 filter, faction shorthand, burn rate / WOS, tariff scenarios,
  hub statuses and the lost-sales rule).
- **Sample questions:** 16.

Both apps get the space through a `genie_space` app resource.

## AI/BI dashboard

`resources/dashboard.yml` deploys `dashboards/supply_chain_overview.lvdash.json`, which
`src/dashboards/build_supply_chain_overview.py` generates. Every dataset queries the metric views. There are two
pages: **Network overview**, and **Supply, logistics & data quality**. The dataset results are in
`evidence/dashboard/`.
