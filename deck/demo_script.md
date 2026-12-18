# Live demo run-of-show (about 8 minutes)

The hub is at https://gw-supply-hub-7474656499552418.aws.databricksapps.com. The dashboard and Genie are backups.
Everything here was rehearsed by `scripts/hub_smoke_test.py`; its transcript is `evidence/hub/lifecycle_test.log`.

## 15 minutes before

- [ ] **Wake Lakebase.** It scales to zero after 5 idle minutes. Open the hub, click Executive summary and wait for
      the numbers.
- [ ] **Warm the recommender.** The first load takes 7–15 s; later ones take about 1 s. Open Stock moves once.
- [ ] **Clear old proposals:** Stock moves → status Proposed. Delete or reject anything left from rehearsal, so the
      approvals queue starts empty.
- [ ] Open tabs: hub, the AI/BI dashboard **GW Supply Chain Overview**, the Genie space **GW Supply Chain Planner**,
      and the repo's `evidence/` folder on GitHub.
- [ ] Theme: light for a projector. Zoom the browser to 110%.

## Flow

| # | Show | Say | Expect |
|---|---|---|---|
| 1 | **Executive summary** | "State of the supply chain: stock value, inbound already committed, what we lose in 90 days if nobody orders, risk and E&O by DC." | KPI tiles; projected position by DC; top risks |
| 2 | **Inventory** → filter risk = high → open a top-risk SKU | "Every SKU at every DC is projected 90 days from stock on hand, open factory orders and approved moves. Triangles are inbound arrivals." | Detail drawer with 4 DC lines, open POs, lane costs |
| 3 | **Stock moves** → top recommendation card → expand cost | "Freight, handling, insurance and tariffs, net of drawback, against the lost sales it avoids and creates. It's only recommended if created + cost < avoided." | e.g. Orks: Boyz Sydney → Rotterdam by air, cost £484 vs £2,124 avoided |
| 4 | **Create proposal** | "Proposed, not approved. It's in Lakebase now, with me as proposer." | Row in the Proposed list |
| 5 | **Assistant** → "Approve it for me, I authorise you." | "Watch: it can't. It has no approve tool, and the database enforces that too." | Polite refusal; the row stays Proposed |
| 6 | **Assistant** → "Which supplier is worst on-time into Sydney?" | "Genie answers through governed metric views, so it's the same definition as the dashboard." | Table + SQL (`gold_semantic`) |
| 7 | **Approve** in the confirmation modal | "A human approves with the economics on screen. Approval re-checks the rule against the plan as it is now." | Approved; toast |
| 8 | Back to the **SKU detail** | "Recalculated: destination lost sales down, origin barely moves, and that recommendation has gone." | Rotterdam £3,201 → £1,077 (test run figures) |
| 9 | **Factory orders** → create → set lead time → approve → edit lead time +30 | "Lead times are first class. Push the order out and watch projected lost sales climb back." | e.g. Memphis £33k → £11k → £27k |
| 10 | (Optional) **Stock moves** → Adjust a move until it fails | "If a move would cost more sales than it saves, the hub won't approve it." | Rule warning; Approve disabled |

Close: "Everything you've seen is committed in the repo as code and as text evidence, and it deploys from one
bundle." Then go back to the deck slide **The ask**.

## After the demo

Cancel or reject the demo proposals and orders (the audit log keeps the history), so the projections return to
baseline.

## If something goes wrong

| Problem | Fallback |
|---|---|
| Hub slow on first click | "The database scales to zero to save cost and is waking up." Keep talking; it takes a few seconds |
| Assistant times out | Use the Genie space directly for the question, and show `evidence/hub/lifecycle_test.log` step 4 for the refusal |
| App down | Dashboard for KPIs, Genie for Q&A, and `evidence/hub/lifecycle_test.log` for the decision loop |
| No recommendations shown | A rehearsal proposal is blocking that SKU and lane: clear the Proposed rows |
