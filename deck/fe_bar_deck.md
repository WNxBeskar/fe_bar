# Fewer stockouts on release weekends, with less cash tied up in stock
### Games Workshop distribution reorder planner on Databricks

FE BAR submission · industry: consumer products / hobby retail distribution
*All figures are from the prototype's synthetic dataset (2 years, 234 SKUs, 4 DCs). Games Workshop is an
illustrative brand, not a customer engagement.*

---

## 1. The business outcome

**Planners order the right stock early, on one governed platform, instead of rebuilding spreadsheets after a release has already sold out.**

| Buyer KPI | Baseline (last 12 months) | Target with this solution |
|---|---|---|
| Unit fill rate | **94.8%** network, **91.6%** Sydney | 97% network, 95% Sydney |
| Demand lost to stockouts | **£748k** / yr unfilled at average trade price | recover ~£320k / yr |
| SKU-days out of stock | **6.3%** (8.0% Sydney) | < 3% |
| Excess stock (120+ days cover) | £18k at cost, 36 SKU×DC lines | held flat while fill rate rises |
| Planner time on weekly reorders | spreadsheet rebuild per DC | approve exceptions in one app |

Sources: `evidence/sql/business_baseline_last_365d.csv`, `evidence/sql/inventory_cover_latest.csv`.

---

## 2. The problem: release-driven demand outruns a spreadsheet process

- Demand is **event-driven**: pre-order Saturdays, new editions, Black Friday. Weekly reorder spreadsheets react after the spike.
- **Lead times are long and variable**, and supplier reliability differs by lane. The worst lane is Warhammer Print & Publishing into Sydney, with **40% on-time receipts** (Genie answer, `evidence/genie_answers.json`).
- On the latest snapshot, **25 A-class SKUs in Memphis** will stock out within 14 days. All 25 are flagged Critical, including Kill Team boxes, Calgar Blue paint and Leman Russ tanks.
- Data arrives messy: duplicate EDI messages, unknown SKUs and customers, zero prices, deliveries dated before dispatch, and duty rates keyed as percentages. The pipeline removed **6,397 duplicate order lines** and quarantined 0.1–1% of each feed by rule (`evidence/sql/dq_quarantine_by_rule.csv`).

---

## 3. What we built: one integrated flow

```
Raw files ─► Lakeflow (bronze ─► silver ─► gold, with data quality rules)
           ─► Unity Catalog (governance, lineage, model registry)
           ─► ML: LightGBM demand forecast + safety stock / reorder point / EOQ
           ─► Lakebase Postgres: recommendations served to the app, planner decisions captured as transactions
           ─► Genie: plain-English questions over the same governed tables
           ─► Databricks App: review, approve or reject orders ─► decisions flow back to Unity Catalog
```

Every stage reads the previous stage's governed output. Nothing is exported to a spreadsheet.

---

## 4. For the executive sponsor (COO / Supply Chain Director)

- **Revenue protected.** Raising unit fill rate from 94.8% to 97% recovers about **20,000 units, roughly £320k a year** of demand that is lost today.
  (2.2 points × 919k units ordered × £15.77 average trade price.)
- **Working capital is controlled.** Safety stock is set per SKU and DC by ABC class (service levels of 98%, 95% and 90%) instead of blanket cover, so A-class lines are protected without overstocking the long tail.
- **Trustworthy data, not silent drops.** Every feed carries 0.1–3% bad records. A Lakeflow quarantine routes each failing row to a steward-only `quarantine` schema, tagged with the rules it broke, so it can be fixed and replayed (`evidence/sql/dq_quarantine_by_rule.csv`).
- **One governed source of truth.** Unity Catalog lineage traces every recommendation back to raw files (`evidence/sql/uc_lineage_into_gold.csv`), and planner approvals are audited with who decided, when and why.
- **Low build and run cost.** Everything is serverless and defined as code in one Databricks Asset Bundle, and the whole daily flow runs end to end in about 9 minutes (`evidence/04_integrated_daily_run_job_summary.txt`).

---

## 5. For the domain owner (Head of Demand & Supply Planning)

- **A ranked exception list replaces the spreadsheet.** 900 SKU×DC lines are scored daily. Planners review **291 Critical** (£810k), **248 High** (£291k) and **169 Medium** (£328k) lines, with stockout dates, reorder point, safety stock and EOQ rounded to case pack.
- **Fast approvals.** The approval screen reads from Lakebase Postgres in milliseconds. Approve and reject decisions are written as transactional rows and land in Unity Catalog on the next run.
- **One set of KPI definitions.** `gold_semantic` Unity Catalog metric views define net sales, gross margin, lost sales, weekly burn rate, weeks of supply, turns, stockout probability, expected lost sales, actual vs forecast and supplier OTIF once. They can be sliced by game system, faction (SM, AdMech…) and DC. For example, the latest stock cover for Adeptus Mechanicus is 1.9 weeks of supply in Nottingham against 19.5 in Sydney: rebalance, don't buy (`evidence/genie_answers.json`).
- **Rebalance before you buy.** A stock move planner prices every road, sea, air and courier option between DCs: freight, handling, insurance and the **tariff impact** (destination duty less US drawback). It compares that with the lost sales the move avoids and lets you switch tariff scenarios (US +25%, US tariff removed, UK-EU preference lapse). Simulated history shows **£770k of transfer spend over 2 years**, with freight running 1–6% above quote.
- **Ask, don't build reports.** Genie answers questions such as *"fill rate by DC last 90 days"* or *"worst supplier on-time into Sydney"* using SQL it generates over governed tables.
- **The forecast shows its uncertainty.** It gives a P90 alongside the mean, and the backtest's P90 coverage is **90.4%**. Weekly WAPE is **32%**, and bias is **+1.3%**, which is close to unbiased.

---

## 6. Supply chain management hub: from insight to approved action

- **One operational hub on Lakebase.** The executive summary shows stock value, committed inbound, projected lost
  sales, stockout risk, E&O and future stock positions by DC. The inventory view projects every SKU × DC 90 days ahead
  from on-hand stock, open factory POs and approved moves and orders.
- **Moves that pay for themselves.** The hub recommends a stock move only when freight + handling + tariffs + any lost
  sales created at the origin are less than the lost sales avoided at the destination, and the stock arrives in time.
  In the end-to-end test, 60 Ork Boyz moved Sydney → Rotterdam by air: £484 cost (incl. £35 net duty) against £2,124
  of lost sales avoided.
- **Planners stay in control.** Users create, edit and approve moves and factory orders, and every approval
  recalculates the plan. The assistant (Claude on Databricks + Genie) answers questions and queues proposals, but
  only a human can approve, which is enforced in the app and in the database.
- **Cost-aware POC.** Lakebase Autoscaling scales to zero after 5 minutes idle.

---

## 7. Proof it runs

| Stage | Evidence (text, in `evidence/`) |
|---|---|
| Lakeflow ingest + quarantine | `01_generate_*`, `sql/dq_quarantine_by_rule.csv`, `sql/dq_expectations_latest_update.csv`, `sql/medallion_row_counts.csv` |
| Stock moves + tariffs | `sql/semantic_move_cost_*`, `sql/semantic_tariff_scenarios_into_memphis.csv`, `sql/semantic_logistics_spend_by_lane.csv` |
| Unity Catalog | `sql/uc_table_inventory.csv`, `sql/uc_grants_gold.csv`, `sql/uc_lineage_into_gold.csv` |
| ML | `02_forecast_train_train_forecast.log` (backtest metrics, model v1 registered @champion) |
| Lakebase | `03_lakebase_setup_setup.log`, `04_integrated_daily_run_refresh_lakebase.log` (900 = 900 rows), `lakebase_and_app_status.json` |
| Semantic layer | `05_semantic_retrain_run_build_semantic_layer.log`, `sql/semantic_*.csv` |
| Genie | `genie_answers.json` (questions, generated SQL, results) |
| App | `lakebase_and_app_status.json`, `app_logs.txt`, `sql/planner_decisions.csv` |
| Supply chain hub | `hub/lifecycle_test.log` (recommend → propose → assistant refuses → human approves → recalculate → rule block) |

---

## 8. Honest limits and next steps

- **The daily forecast is modest.** Daily WAPE of 0.76 beats the trailing 28-day-mean baseline's 0.80, about 5% better, because SKU×DC daily demand is sparse. Weekly accuracy, at 32% WAPE, is what drives reorder quantities. Next steps are to add release-calendar features per faction and test hierarchical reconciliation.
- **The impact numbers are synthetic.** The fill-rate target and recovered revenue are modelled on generated data. They should be revalidated against a customer's real order history in a 4–6 week pilot.
- **Pilot plan:**
  - Weeks 1–2: connect ERP order and inventory extracts through Lakeflow Connect.
  - Weeks 3–4: shadow-run recommendations alongside planners.
  - Weeks 5–6: approve live for one DC, starting with Sydney, which has the lowest fill rate, then measure fill rate and stock cover.

**Ask:** sponsor a 6-week Sydney pilot, with success defined as fill rate ≥ 95% and no increase in stock cover.
