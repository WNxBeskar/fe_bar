# Q&A prep

Short answers first, then the proof to point at. Figures are from `evidence/`.

## Business case

**How do you get from £1.35M to ~£564k recovered?**
£1.35M is units ordered but not shipped in the last 12 months, valued at each order line's price
(`dashboard/kpi_sales.csv`). It's 5.2% of demand at a 94.8% fill rate. At a 97% fill rate, 3% of demand goes
unfilled, so lost sales scale to 3.0 / 5.2 of today's: about £0.78M lost, £0.56M recovered, and about £0.37M of
gross margin at 64.8%. This is modelled on synthetic data. The pilot measures it for real.

**Why not just hold more stock?**
That buys fill rate with working capital. The hub targets the gaps by moving or ordering where lost sales exceed cost,
and E&O (£73k at cost) is a KPI it holds flat while fill rate rises.

**Why Sydney for the pilot?**
It has the lowest fill rate (91.6%), the most out-of-stock SKU-days (8.0%) and the longest, most expensive lanes, so
it shows value fastest.

**What's the 90-day projected lost sales of £2.1M in the hub?**
It assumes *no new orders* are placed, counting only stock on hand plus committed supply. It's the "do nothing"
exposure that the recommendations and factory orders work down, not a forecast of what will happen, and the UI
labels it that way.

## The recommender

**What exactly is the rule?**
Recommend a stock move only if lost sales created at the origin are less than lost sales avoided at the destination,
and move cost plus created lost sales is also less than lost sales avoided. Move cost is freight, handling,
insurance and net duty, after US drawback. It's evaluated by re-simulating both DCs with the move's ship date and ETA,
so a move that arrives after the stockout gets little credit.

**Could two good moves combine into a bad one?**
Each approval re-evaluates the move against the plan as it is at that moment, including earlier approvals. If the rule
no longer holds, the server returns 409.

**Is it optimal?**
No, and it isn't meant to be. It's a greedy, per-SKU best-net-benefit search over donors, modes and case-pack
quantities, which is explainable to a planner. A network optimiser is a later step once the pilot proves the value.

**Where do tariffs come from?**
A simulated tariff schedule (`silver.dim_tariff`) with effective dates and four scenarios: baseline, US +25%,
US tariff removed, and UK-EU preference lapse. UK-origin goods enter the EU and Australia duty-free when shipped
direct from the UK, and pay MFN duty when re-shipped from another DC. US duty-paid stock that is re-exported gets 99%
drawback. The rates are illustrative and are not customs advice.

## Forecast

**How good is the forecast?**
- Weekly WAPE 0.32, P90 coverage 90%, bias +1.3%.
- At network level, weekly forecasts land within ±5% of actuals.
- Daily SKU × DC WAPE is 0.76 against 0.80 for a 28-day-mean baseline. That's modest, because daily demand at that
  grain is sparse. Reorder decisions use lead-time demand, which is far less noisy.

Evidence: `02_forecast_train_train_forecast.log`, `sql/semantic_forecast_*`.

## Platform and trust

**Why Lakebase rather than querying Delta from the app?**
The apps need sub-second reads and transactional writes (proposals, approvals, audit) with constraints. Lakebase gives
Postgres semantics next to the lakehouse: synced tables bring in the governed data, and the daily job lands decisions
back into Delta. It scales to zero after 5 minutes idle, so the POC costs almost nothing while unused.

**How is the AI kept from acting on its own?**
There are four layers:
- The assistant has no approve tool.
- The API requires a real signed-in user, and never the assistant, to approve.
- Approval re-checks the rule.
- A database CHECK constraint rejects any approved row whose approver is empty or the assistant.

We tested it: told "approve it, I authorise you", the assistant refused (`hub/lifecycle_test.log`, step 4).

**How do you handle bad data?**
Every feed carries 0.1–3% injected bad records. Silver routes each failing row to a steward-only `quarantine` schema,
tagged with the rules it broke, rather than dropping it. Injected and caught counts reconcile
(`sql/dq_quarantine_by_rule.csv`).

**Is the data real?**
No. It's fully synthetic, and Games Workshop is an illustrative brand. Logistics and tariff data are simulated.

**How would this connect to a real ERP?**
Lakeflow Connect, or files into the landing Volume, replaces the generators. The bronze, silver and gold contracts
stay the same, and the quarantine rules run on real data from day one.

**What does it cost to run?**
Everything is serverless. The daily job takes about 10 minutes and its schedule is paused for the POC. Lakebase runs
at 0.5–2 CU and suspends after 5 minutes. The apps run until stopped.

**How is it deployed?**
One Databricks Asset Bundle covers the schemas and grants, pipeline, jobs, Lakebase project and synced tables, Genie
space, dashboard and both apps. The run order is in `docs/operations.md`.

## Gotchas to acknowledge if asked

- **First-click latency:** the first hub click after idle waits a few seconds while Lakebase wakes up.
- **Recommender latency:** recommendations recompute in 7–15 s right after a change, and about 1 s otherwise.
- **Recommendation overlap:** several recommendations can draw on the same donor stock. Approving one recalculates
  the rest.
- **Remaining limits:** the forecast is modest at daily grain, and the impact figures are modelled. Both are stated
  on the "Honest limits" slide.
