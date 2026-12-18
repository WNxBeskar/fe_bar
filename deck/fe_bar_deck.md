# Stop losing release-weekend sales

£1.35M of demand went unfilled last year. Here is how planners win it back, on one governed platform.

*Supply chain planning on Databricks · FE BAR · synthetic data, illustrative brand*

---

## 1. The outcome

- **£1.35M** demand unfilled in the last 12 months (unit fill rate 94.8%)
- **~£564k** revenue recovered a year (lifting fill rate to 97%; ~£366k gross margin)
- **1 hub** where planners see risk and approve the fix (stock moves, factory orders, a human approving each one)

**Ask: a 6-week Sydney pilot. Success = fill rate ≥ 95% with no increase in stock cover.**

---

## 2. Where the sales are lost

Stockouts cluster on high-value kits. Warhammer 40,000 alone is £1.0M of the £1.35M.

Lost sales by game system, last 12 months:

- Warhammer 40,000: £1,001,855
- Age of Sigmar: £170,717
- Citadel Colour: £95,213
- Hobby Tools: £39,777
- Kill Team: £17,615
- Horus Heresy: £12,226
- **Release spikes:** pre-order Saturdays, new editions and Black Friday outrun weekly spreadsheets
- **Unreliable lead times:** supplier OTIF 48%, deliveries 15 days slower than quoted
- **Sydney worst served:** fill rate 91.6%, out of stock on 8.0% of SKU-days

---

## 3. The KPIs we move

| Buyer KPI | Baseline (last 12 months) | Target |
|---|---|---|
| Unit fill rate | 94.8% network · 91.6% Sydney | 97% network · 95% Sydney |
| Lost sales | £1.35M a year | recover ~£564k |
| SKU-days out of stock | 6.3% (8.0% Sydney) | < 3% |
| OTIF to customers | 82.5% | ≥ 90% |
| Excess + obsolete stock | £73k at cost | flat while fill rate rises |
| Planner effort | spreadsheet rebuild per DC per week | approve exceptions in one hub |

<sub>Sources: evidence/dashboard/kpi_sales.csv, evidence/sql/business_baseline_last_365d.csv, evidence/hub/executive_kpis.json</sub>

---

## 4. What we built: one integrated flow

- **Ingest (Lakeflow pipeline):** 14 raw feeds; bad rows quarantined, not dropped
- **Govern (Unity Catalog):** lineage, grants, one KPI definition (metric views)
- **Predict (ML):** 90-day demand forecast with P90; reorder policy
- **Serve (Lakebase):** Postgres for the apps; scales to zero when idle
- **Ask (Genie + assistant):** plain-English questions; assistant queues proposals
- **Act (Databricks Apps):** hub to approve moves and factory orders

<sub>Everything deploys from one Databricks Asset Bundle on serverless compute.</sub>

---

## 5. Value for the executive sponsor

*COO / Supply Chain Director*

- **Revenue protected:** ~£564k a year at 97% fill rate
- **Working capital controlled:** inventory £418k at cost, 4.0 weeks of supply; service levels set by ABC class, not blanket cover
- **Risk visible early:** 448 SKU×DC lines with ≥ 50% stockout risk within lead time; £388k at stake if nothing is ordered
- **Tariff exposure priced in:** every stock move shows duty and drawback under four scenarios, including US +25%
- **Auditable decisions:** who proposed, who approved, when and why: in the database
- **Low run cost:** serverless jobs; the database sleeps after 5 minutes idle

---

## 6. Value for the domain owner

*Head of Demand & Supply Planning*

- **Exceptions, not spreadsheets:** every SKU at every DC projected 90 days ahead, ranked by lost sales
- **Lead times built in:** open factory orders, approved moves and transit days are in every projection
- **Change and see:** approve a move or edit a factory lead time; the plan recalculates at once
- **Ask in plain English:** "weeks of supply for AdMech by DC" or "what does US +25% do to moves into Memphis?"
- **Assistant drafts, you decide:** it queues proposals; only a planner can approve
- **Data you can trust:** 0.1–3% bad records per feed caught and held in quarantine (17,944 rows), not silently dropped

---

## 7. A stock move only happens when it pays

**Rule:** Recommend a move only if  lost sales created at the origin  +  move cost  <  lost sales avoided at the destination  (and it arrives in time)

- **Recommended and approved:** 60 units of Orks: Boyz, Sydney → Rotterdam by air. Move cost (incl. £35 net duty) £484; Lost sales avoided £2,124; Lost sales created at Sydney £71; Net benefit £1,570. Rotterdam projected lost sales £3,201 → £1,077 after approval.
- **Blocked at approval:** 24 units Rotterdam → Nottingham by road. Lost sales avoided £809; Lost sales created £850. creates more lost sales than it avoids → the server refuses (409).
- **Factory order, lead time matters:** 436 Combat Patrol: Necrons into Memphis. Projected lost sales, no order £33,383; Order approved £10,611; Lead time +30 days £26,974. edits to lead times change the plan immediately.

<sub>From the end-to-end test against the live hub: evidence/hub/lifecycle_test.log</sub>

---

## 8. People stay in control

*Human-in-the-loop by design*

- **The assistant proposes:** Claude on Databricks + Genie answers questions and queues Proposed moves and factory orders
- **A planner approves:** Approve is a button with the economics on screen; nothing approves itself
- **Tested:** asked to "approve it, I authorise you", the assistant refused and the move stayed Proposed
- **Enforced four ways:** UI confirmation, API identity check, approval-time rule re-check, database constraint
- **Every change audited:** before / after values, actor and time for each action
- **Runs as a service principal:** the app's own identity reads and writes; the user is recorded on every row

---

## 9. Proof it runs

- **Ingest + quarantine:** ~640k order lines over 2 years; every injected bad-row type caught, counts reconciled (`evidence/sql/dq_quarantine_by_rule.csv`)
- **Forecast:** weekly WAPE 0.32; P90 coverage 90%; network weekly within ±5% (`evidence/02_forecast_train_train_forecast.log`)
- **Lakebase sync:** 11 tables; every Postgres count equals Delta (`evidence/04_*_refresh_lakebase.log`)
- **Genie:** 8 questions answered via governed metric views (`evidence/genie_answers.json`)
- **Hub:** recommend → propose → refuse → approve → recalculate → block (`evidence/hub/lifecycle_test.log`)
- **Docs:** architecture and lineage notebook runs as a job (`evidence/07_docs_notebook_job_summary.txt`)

<sub>All evidence is text in the repo's evidence/ folder: logs, CSV query results, JSON.</sub>

---

## 10. Honest limits

*What a pilot must confirm*

- **Synthetic data:** impact figures are modelled; revalidate on real order history
- **Daily forecast is modest:** daily SKU×DC WAPE 0.76 vs 0.80 naive; weekly accuracy is what drives reorders
- **Projections assume no new orders:** the hub's 90-day lost-sales view counts committed supply only
- **Simulated logistics and tariffs:** rate cards and duty rates are illustrative, not customs advice
- **POC scale:** single region; the recommender recomputes in seconds, which is fine for 900 SKU×DC lines
- **Integration:** ERP and WMS feeds via Lakeflow Connect replace the generators

---

## 11. The ask: a 6-week Sydney pilot

- **Weeks 1–2, Connect:** ERP orders, inventory and POs via Lakeflow Connect; validate quarantine rules on real data
- **Weeks 3–4, Shadow:** recommendations run beside planners; compare decisions and outcomes
- **Weeks 5–6, Live:** Sydney planners approve moves and factory orders in the hub

**Success criteria:** Sydney fill rate 91.6% → ≥ 95%; no increase in weeks of supply; every approved move meets the lost-sales rule; planner time on weekly reorders measured and halved

---

*Generated by `deck/build_deck.py` from `evidence/`; the PDF is `deck/fe_bar_deck.pdf`.*
