# Speaker notes

Target: about 15 minutes for 12 slides, then the live demo (`deck/demo_script.md`) and Q&A (`deck/qa_prep.md`).

## 1. Stop losing release-weekend sales

Open with the money. Everything in this deck comes from a working build on Databricks with synthetic data modelled on a miniatures and paints distributor with four DCs. Games Workshop is an illustrative brand, not a customer.

## 2. The outcome

Three numbers. Last year £1.35M of trade demand went unfilled: units ordered but not shipped, valued at the price on the order line. Fill rate was 94.8%. Lifting it to 97% recovers about £564k of revenue, roughly £366k of gross margin at our 64.8% margin. That is modelled: lost sales scale with the unfilled share of demand. The ask comes at the end.

## 3. Where the sales are lost

This is why it happens. Demand is event driven, and lead times are long and unreliable: suppliers hit on-time-in-full only 48% of the time and run about 15 days late against their quoted lead time. Sydney sits at the end of the longest lanes and suffers most.

## 4. The KPIs we move

These are the buyer's KPIs, and the build measures every one. Fill rate and lost sales are the revenue story; stock cover and E&O are the working-capital guard rail. We don't buy fill rate with excess stock.

## 5. What we built: one integrated flow

Six stages, one platform, no spreadsheet hand-offs. Each stage reads the previous stage's governed output. Planner decisions flow back into the lakehouse, so the next forecast and every report sees them.

## 6. Value for the executive sponsor

For the sponsor: revenue, cash and control. The risk number is forward-looking: what we lose within the supplier lead time if nobody acts. It is the value of acting on the recommendations.

## 7. Value for the domain owner

For the planner: less rework, more judgement. Projections respect what is already on the water and on order. The assistant is a drafting tool; the planner owns the decision.

## 8. A stock move only happens when it pays

This rule is the heart of the hub. Moving stock is never free: freight, handling, insurance and tariffs, and it can starve the origin. We only recommend a move when the destination gains more than the origin loses plus the cost. The approval re-checks the rule against the current plan, so two good moves can't add up to a bad one.

## 9. People stay in control

Trust is the adoption risk with AI in planning, so control is designed in, not bolted on. Even if the app had a bug, the database rejects an approval without a human approver.

## 10. Proof it runs

Everything I have claimed is backed by committed run output, not screenshots.

## 11. Honest limits

Say these before the audience does. None of them changes the approach; they define what the pilot measures.

## 12. The ask: a 6-week Sydney pilot

Sydney has the lowest fill rate and the longest lanes, so it shows value fastest. We measure fill rate and stock cover weekly against the baseline in this deck.
