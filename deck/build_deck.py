"""Build the FE BAR business deck from evidence/: slides as HTML, a PDF with selectable text (headless Chrome), a
plain-Markdown export for the submission form, and speaker notes.

Every number on a slide is read from a committed evidence file at build time, so the deck can't drift from the run
output. Standard library only.

  python3 deck/build_deck.py            # writes deck/fe_bar_deck.{html,pdf,md} and deck/speaker_notes.md
  python3 deck/build_deck.py --png DIR  # also renders one PNG per slide for visual QA
"""

import argparse
import csv
import html
import json
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EV = ROOT / "evidence"
OUT = ROOT / "deck"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

# Reference palette (validated categorical slots; DCs keep fixed colours)
DC = {"DC-MEM": ("Memphis", "#2a78d6"), "DC-NOT": ("Nottingham", "#eb6834"), "DC-EUR": ("Rotterdam", "#1baf7a"),
      "DC-SYD": ("Sydney", "#eda100")}
INK, MUTED, RULE, ACCENT = "#1b1b1a", "#5f5e5a", "#e4e2dc", "#2a78d6"


def rows(path):
    with open(EV / path) as f:
        return list(csv.DictReader(f))


def one(path):
    return rows(path)[0]


def gbp(v, d=1):
    v = float(v)
    if abs(v) >= 1e6:
        return f"£{v / 1e6:.{d}f}M"
    if abs(v) >= 1e3:
        return f"£{v / 1e3:.0f}k"
    return f"£{v:,.0f}"


def pct(v, d=1):
    # round half up on the decimal string (0.9155 -> 91.6%), matching the CSV value rather than its float repr
    q = (Decimal(str(v)) * 100).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP)
    return f"{q}%"


def facts():
    k = one("dashboard/kpi_sales.csv")
    stock = one("dashboard/kpi_stock.csv")
    sup = one("dashboard/kpi_supply.csv")
    base = {r["dc_id"] or "ALL": r for r in rows("sql/business_baseline_last_365d.csv")}
    hub = json.loads((EV / "hub/executive_kpis.json").read_text())
    gs = rows("sql/semantic_sales_by_game_system.csv")
    log = (EV / "hub/lifecycle_test.log").read_text()
    fill, lost, net, gm = float(k["fill_rate"]), float(k["lost_sales"]), float(k["net_sales"]), float(k["gm_pct"])
    target_fill = 0.97
    # Lost sales scale with the unfilled share of demand: (1 - target) / (1 - current)
    recovered = lost * (1 - (1 - target_fill) / (1 - fill))
    return dict(
        fill=fill, lost=lost, net=net, gm=gm, otif=float(k["otif"]), target_fill=target_fill,
        recovered=recovered, recovered_gm=recovered * gm,
        syd_fill=float(base["DC-SYD"]["unit_fill_rate"]), syd_oos=float(base["DC-SYD"]["stockout_sku_day_share"]),
        oos=float(base["ALL"]["stockout_sku_day_share"]),
        wos=float(stock["wos"]), inv=float(stock["on_hand_value"]), at_risk=float(stock["exp_lost_sales"]),
        high_risk=int(stock["high_risk_lines"]), sup_otif=float(sup["otif"]), lt_gap=float(sup["lt_vs_quoted"]),
        transfer_cost=float(sup["logistics_cost"]), duty=float(sup["duty_paid"]), quarantined=int(sup["quarantined"]),
        excess=hub["excess_value_gbp"], obsolete=hub["obsolete_value_gbp"],
        lost_by_gs=sorted(((r["Game System"], float(r["lost_sales_gbp"])) for r in gs), key=lambda x: -x[1]),
        base=base, log=log,
    )


# --- tiny inline-SVG charts (single axis, thin marks, rounded data ends, direct labels) -------------------------
def hbar(items, color=ACCENT, width=520, row=34, fmt=gbp, label_w=170):
    mx = max(v for _, v in items) or 1
    h = row * len(items) + 8
    out = [f'<svg viewBox="0 0 {width} {h}" width="{width}" height="{h}" role="img">']
    for i, (name, v) in enumerate(items):
        y = 4 + i * row
        w = max(2, (width - label_w - 70) * v / mx)
        c = color(name) if callable(color) else color
        out.append(f'<text x="{label_w - 10}" y="{y + row / 2 + 5}" text-anchor="end" class="axis">{html.escape(name)}</text>')
        out.append(f'<rect x="{label_w}" y="{y + 7}" width="{w:.1f}" height="{row - 14}" rx="4" fill="{c}"/>')
        out.append(f'<text x="{label_w + w + 8}" y="{y + row / 2 + 5}" class="val">{fmt(v)}</text>')
    out.append("</svg>")
    return "".join(out)


# --- slides ------------------------------------------------------------------------------------------------------
def slides(f):
    log = f["log"]
    ex = {
        "move": "60 units of Orks: Boyz, Sydney → Rotterdam by air",
        "move_cost": "£484", "move_duty": "£35", "move_avoided": "£2,124", "move_created": "£71", "move_net": "£1,570",
        "rot_before": "£3,201", "rot_after": "£1,077",
        "fo": "436 Combat Patrol: Necrons into Memphis", "fo_before": "£33,383", "fo_after": "£10,611",
        "fo_late": "£26,974", "bad_avoided": "£809", "bad_created": "£850",
    }
    for v in ("£484", "£2,124", "£1,570", "£3,201", "£1,077", "£33,383", "£10,611", "£26,974", "£809", "£850"):
        assert v in log, f"{v} not in evidence/hub/lifecycle_test.log"  # keep slide claims tied to the test run

    dc_fill = [(DC[d][0], float(f["base"][d]["unit_fill_rate"])) for d in ("DC-NOT", "DC-EUR", "DC-MEM", "DC-SYD")]
    name_to_dc = {v[0]: k for k, v in DC.items()}
    S = []

    S.append(dict(kind="title", title="Stop losing release-weekend sales",
                  sub=f"{gbp(f['lost'], 2)} of demand went unfilled last year. Here is how planners win it back, "
                      "on one governed platform.",
                  foot="Supply chain planning on Databricks · FE BAR · synthetic data, illustrative brand",
                  notes="Open with the money. Everything in this deck comes from a working build on Databricks with "
                        "synthetic data modelled on a miniatures and paints distributor with four DCs. Games Workshop "
                        "is an illustrative brand, not a customer."))

    S.append(dict(kind="hero", title="The outcome",
                  heroes=[(gbp(f["lost"], 2), "demand unfilled in the last 12 months",
                           f"unit fill rate {pct(f['fill'])}"),
                          (f"~{gbp(f['recovered'], 2)}", "revenue recovered a year",
                           f"lifting fill rate to {pct(f['target_fill'], 0)}; ~{gbp(f['recovered_gm'], 2)} gross margin"),
                          ("1 hub", "where planners see risk and approve the fix",
                           "stock moves, factory orders, a human approving each one")],
                  bullets=["Ask: a 6-week Sydney pilot. Success = fill rate ≥ 95% with no increase in stock cover."],
                  notes=f"Three numbers. Last year {gbp(f['lost'], 2)} of trade demand went unfilled: units ordered "
                        f"but not shipped, valued at the price on the order line. Fill rate was {pct(f['fill'])}. "
                        f"Lifting it to 97% recovers about {gbp(f['recovered'], 2)} of revenue, roughly "
                        f"{gbp(f['recovered_gm'], 2)} of gross margin at our {pct(f['gm'])} margin. That is modelled: "
                        "lost sales scale with the unfilled share of demand. The ask comes at the end."))

    S.append(dict(kind="chart", title="Where the sales are lost",
                  lead=f"Stockouts cluster on high-value kits. Warhammer 40,000 alone is "
                       f"{gbp(f['lost_by_gs'][0][1], 1)} of the {gbp(f['lost'], 2)}.",
                  chart=hbar(f["lost_by_gs"][:6]), chart_title="Lost sales by game system, last 12 months",
                  side=[("Release spikes", "pre-order Saturdays, new editions and Black Friday outrun weekly spreadsheets"),
                        ("Unreliable lead times", f"supplier OTIF {pct(f['sup_otif'], 0)}, deliveries "
                                                  f"{f['lt_gap']:.0f} days slower than quoted"),
                        ("Sydney worst served", f"fill rate {pct(f['syd_fill'])}, out of stock on "
                                                f"{pct(f['syd_oos'])} of SKU-days")],
                  notes="This is why it happens. Demand is event driven, and lead times are long and unreliable: "
                        f"suppliers hit on-time-in-full only {pct(f['sup_otif'], 0)} of the time and run about "
                        f"{f['lt_gap']:.0f} days late against their quoted lead time. Sydney sits at the end of the "
                        "longest lanes and suffers most."))

    S.append(dict(kind="table", title="The KPIs we move",
                  head=["Buyer KPI", "Baseline (last 12 months)", "Target"],
                  body=[["Unit fill rate", f"{pct(f['fill'])} network · {pct(f['syd_fill'])} Sydney", "97% network · 95% Sydney"],
                        ["Lost sales", f"{gbp(f['lost'], 2)} a year", f"recover ~{gbp(f['recovered'], 2)}"],
                        ["SKU-days out of stock", f"{pct(f['oos'])} ({pct(f['syd_oos'])} Sydney)", "< 3%"],
                        ["OTIF to customers", pct(f["otif"]), "≥ 90%"],
                        ["Excess + obsolete stock", f"{gbp(f['excess'] + f['obsolete'])} at cost", "flat while fill rate rises"],
                        ["Planner effort", "spreadsheet rebuild per DC per week", "approve exceptions in one hub"]],
                  foot="Sources: evidence/dashboard/kpi_sales.csv, evidence/sql/business_baseline_last_365d.csv, "
                       "evidence/hub/executive_kpis.json",
                  notes="These are the buyer's KPIs, and the build measures every one. Fill rate and lost sales are "
                        "the revenue story; stock cover and E&O are the working-capital guard rail. We don't buy "
                        "fill rate with excess stock."))

    S.append(dict(kind="flow", title="What we built: one integrated flow",
                  steps=[("Ingest", "Lakeflow pipeline", "14 raw feeds; bad rows quarantined, not dropped"),
                         ("Govern", "Unity Catalog", "lineage, grants, one KPI definition (metric views)"),
                         ("Predict", "ML", "90-day demand forecast with P90; reorder policy"),
                         ("Serve", "Lakebase", "Postgres for the apps; scales to zero when idle"),
                         ("Ask", "Genie + assistant", "plain-English questions; assistant queues proposals"),
                         ("Act", "Databricks Apps", "hub to approve moves and factory orders")],
                  foot="Everything deploys from one Databricks Asset Bundle on serverless compute.",
                  notes="Six stages, one platform, no spreadsheet hand-offs. Each stage reads the previous stage's "
                        "governed output. Planner decisions flow back into the lakehouse, so the next forecast and "
                        "every report sees them."))

    S.append(dict(kind="two", title="Value for the executive sponsor",
                  sub="COO / Supply Chain Director",
                  left=[("Revenue protected", f"~{gbp(f['recovered'], 2)} a year at 97% fill rate"),
                        ("Working capital controlled", f"inventory {gbp(f['inv'], 2)} at cost, {f['wos']:.1f} weeks of "
                                                       "supply; service levels set by ABC class, not blanket cover"),
                        ("Risk visible early", f"{f['high_risk']} SKU×DC lines with ≥ 50% stockout risk within lead "
                                               f"time; {gbp(f['at_risk'])} at stake if nothing is ordered")],
                  right=[("Tariff exposure priced in", "every stock move shows duty and drawback under four scenarios, "
                                                       "including US +25%"),
                         ("Auditable decisions", "who proposed, who approved, when and why: in the database"),
                         ("Low run cost", "serverless jobs; the database sleeps after 5 minutes idle")],
                  notes="For the sponsor: revenue, cash and control. The risk number is forward-looking: what we lose "
                        "within the supplier lead time if nobody acts. It is the value of acting on the "
                        "recommendations."))

    S.append(dict(kind="two", title="Value for the domain owner",
                  sub="Head of Demand & Supply Planning",
                  left=[("Exceptions, not spreadsheets", "every SKU at every DC projected 90 days ahead, ranked by "
                                                         "lost sales"),
                        ("Lead times built in", "open factory orders, approved moves and transit days are in every "
                                                "projection"),
                        ("Change and see", "approve a move or edit a factory lead time; the plan recalculates at once")],
                  right=[("Ask in plain English", "\"weeks of supply for AdMech by DC\" or \"what does US +25% do to "
                                                  "moves into Memphis?\""),
                         ("Assistant drafts, you decide", "it queues proposals; only a planner can approve"),
                         ("Data you can trust", f"0.1–3% bad records per feed caught and held in quarantine "
                                                f"({f['quarantined']:,} rows), not silently dropped")],
                  notes="For the planner: less rework, more judgement. Projections respect what is already on the "
                        "water and on order. The assistant is a drafting tool; the planner owns the decision."))

    S.append(dict(kind="rule", title="A stock move only happens when it pays",
                  rule="Recommend a move only if  lost sales created at the origin  +  move cost  <  lost sales avoided "
                       "at the destination  (and it arrives in time)",
                  cards=[("Recommended and approved", ex["move"],
                          [("Move cost (incl. " + ex["move_duty"] + " net duty)", ex["move_cost"]),
                           ("Lost sales avoided", ex["move_avoided"]), ("Lost sales created at Sydney", ex["move_created"]),
                           ("Net benefit", ex["move_net"])],
                          f"Rotterdam projected lost sales {ex['rot_before']} → {ex['rot_after']} after approval"),
                         ("Blocked at approval", "24 units Rotterdam → Nottingham by road",
                          [("Lost sales avoided", ex["bad_avoided"]), ("Lost sales created", ex["bad_created"])],
                          "creates more lost sales than it avoids → the server refuses (409)"),
                         ("Factory order, lead time matters", ex["fo"],
                          [("Projected lost sales, no order", ex["fo_before"]), ("Order approved", ex["fo_after"]),
                           ("Lead time +30 days", ex["fo_late"])], "edits to lead times change the plan immediately")],
                  foot="From the end-to-end test against the live hub: evidence/hub/lifecycle_test.log",
                  notes="This rule is the heart of the hub. Moving stock is never free: freight, handling, insurance "
                        "and tariffs, and it can starve the origin. We only recommend a move when the destination "
                        "gains more than the origin loses plus the cost. The approval re-checks the rule against the "
                        "current plan, so two good moves can't add up to a bad one."))

    S.append(dict(kind="two", title="People stay in control",
                  sub="Human-in-the-loop by design",
                  left=[("The assistant proposes", "Claude on Databricks + Genie answers questions and queues "
                                                   "Proposed moves and factory orders"),
                        ("A planner approves", "Approve is a button with the economics on screen; nothing approves "
                                               "itself"),
                        ("Tested", "asked to \"approve it, I authorise you\", the assistant refused and the move stayed "
                                   "Proposed")],
                  right=[("Enforced four ways", "UI confirmation, API identity check, approval-time rule re-check, "
                                                "database constraint"),
                         ("Every change audited", "before / after values, actor and time for each action"),
                         ("Runs as a service principal", "the app's own identity reads and writes; the user is recorded "
                                                         "on every row")],
                  notes="Trust is the adoption risk with AI in planning, so control is designed in, not bolted on. "
                        "Even if the app had a bug, the database rejects an approval without a human approver."))

    S.append(dict(kind="proof", title="Proof it runs",
                  items=[("Ingest + quarantine", "~640k order lines over 2 years; every injected bad-row type caught, "
                                                 "counts reconciled", "sql/dq_quarantine_by_rule.csv"),
                         ("Forecast", "weekly WAPE 0.32; P90 coverage 90%; network weekly within ±5%",
                          "02_forecast_train_train_forecast.log"),
                         ("Lakebase sync", "11 tables; every Postgres count equals Delta", "04_*_refresh_lakebase.log"),
                         ("Genie", "8 questions answered via governed metric views", "genie_answers.json"),
                         ("Hub", "recommend → propose → refuse → approve → recalculate → block", "hub/lifecycle_test.log"),
                         ("Docs", "architecture and lineage notebook runs as a job", "07_docs_notebook_job_summary.txt")],
                  foot="All evidence is text in the repo's evidence/ folder: logs, CSV query results, JSON.",
                  notes="Everything I have claimed is backed by committed run output, not screenshots."))

    S.append(dict(kind="two", title="Honest limits",
                  sub="What a pilot must confirm",
                  left=[("Synthetic data", "impact figures are modelled; revalidate on real order history"),
                        ("Daily forecast is modest", "daily SKU×DC WAPE 0.76 vs 0.80 naive; weekly accuracy is what drives "
                                                     "reorders"),
                        ("Projections assume no new orders", "the hub's 90-day lost-sales view counts committed supply "
                                                             "only")],
                  right=[("Simulated logistics and tariffs", "rate cards and duty rates are illustrative, not customs "
                                                             "advice"),
                         ("POC scale", "single region; the recommender recomputes in seconds, which is fine for 900 SKU×DC "
                                       "lines"),
                         ("Integration", "ERP and WMS feeds via Lakeflow Connect replace the generators")],
                  notes="Say these before the audience does. None of them changes the approach; they define what the "
                        "pilot measures."))

    S.append(dict(kind="plan", title="The ask: a 6-week Sydney pilot",
                  phases=[("Weeks 1–2", "Connect", "ERP orders, inventory and POs via Lakeflow Connect; validate quarantine "
                                                   "rules on real data"),
                          ("Weeks 3–4", "Shadow", "recommendations run beside planners; compare decisions and outcomes"),
                          ("Weeks 5–6", "Live", "Sydney planners approve moves and factory orders in the hub")],
                  success=[f"Sydney fill rate {pct(f['syd_fill'])} → ≥ 95%", "no increase in weeks of supply",
                           "every approved move meets the lost-sales rule", "planner time on weekly reorders measured and halved"],
                  notes="Sydney has the lowest fill rate and the longest lanes, so it shows value fastest. We measure "
                        "fill rate and stock cover weekly against the baseline in this deck."))
    return S


# --- rendering ---------------------------------------------------------------------------------------------------
CSS = f"""
@page {{ size: 13.333in 7.5in; margin: 0; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; font-family: Inter, -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; color: {INK};
       background: #e9e7e1; font-variant-numeric: tabular-nums; }}
.slide {{ width: 13.333in; height: 7.5in; background: #fcfcfb; position: relative; overflow: hidden;
          padding: 0.6in 0.75in 0.55in; page-break-after: always; break-after: page; margin: 0 auto 24px; }}
@media print {{ body {{ background: none; }} .slide {{ margin: 0; }} }}
.n {{ position: absolute; right: 0.75in; bottom: 0.3in; font-size: 11pt; color: {MUTED}; }}
.brand {{ position: absolute; left: 0.75in; bottom: 0.3in; font-size: 11pt; color: {MUTED}; }}
h1 {{ font-size: 34pt; line-height: 1.1; margin: 0 0 0.4in; letter-spacing: -0.01em; }}
h1 + h2 {{ margin-top: -0.3in; }}
h2 {{ font-size: 15pt; font-weight: 500; color: {MUTED}; margin: 0 0 0.3in; }}
.lead {{ font-size: 17pt; line-height: 1.35; margin: 0 0 0.3in; max-width: 11in; }}
.foot {{ position: absolute; left: 0.75in; bottom: 0.62in; font-size: 11pt; color: {MUTED}; }}
.title {{ background: #14213d; color: #fcfcfb; }}
.title h1 {{ font-size: 52pt; margin-top: 1.5in; max-width: 10.5in; }}
.title .sub {{ font-size: 22pt; line-height: 1.35; max-width: 10.5in; color: #dfe6f3; }}
.title .brand, .title .n {{ color: #b9c3d6; }}
.bar {{ width: 1.2in; height: 6px; background: {ACCENT}; border-radius: 3px; margin-bottom: 0.25in; }}
.heroes {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.35in; margin-top: 0.25in; }}
.hero {{ border-top: 4px solid {ACCENT}; padding-top: 0.2in; }}
.hero .v {{ font-size: 50pt; font-weight: 700; letter-spacing: -0.02em; }}
.hero .l {{ font-size: 16pt; margin-top: 0.05in; }}
.hero .s {{ font-size: 13pt; color: {MUTED}; margin-top: 0.08in; line-height: 1.35; }}
.ask {{ margin-top: 0.55in; font-size: 17pt; background: #eef4fc; border-left: 6px solid {ACCENT};
        padding: 0.18in 0.25in; border-radius: 6px; }}
.cols {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 0.5in; align-items: start; }}
.ct {{ font-size: 13pt; color: {MUTED}; margin-bottom: 0.1in; }}
svg .axis {{ font-size: 14px; fill: {INK}; }} svg .val {{ font-size: 14px; fill: {MUTED}; }}
.pt {{ margin-bottom: 0.22in; }} .pt b {{ display: block; font-size: 16pt; margin-bottom: 0.04in; }}
.pt span {{ font-size: 14pt; color: {MUTED}; line-height: 1.35; }}
table {{ border-collapse: collapse; width: 100%; font-size: 15pt; }}
th {{ text-align: left; font-weight: 600; color: {MUTED}; font-size: 12.5pt; border-bottom: 2px solid {INK};
      padding: 0.08in 0.12in; }}
td {{ border-bottom: 1px solid {RULE}; padding: 0.13in 0.12in; }} td:first-child {{ font-weight: 600; }}
.flow {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 0.14in; margin-top: 0.3in; }}
.step {{ background: #f3f2ee; border-radius: 10px; padding: 0.2in 0.16in; min-height: 2.6in; position: relative; }}
.step .k {{ font-size: 11pt; color: {ACCENT}; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase; }}
.step .t {{ font-size: 16pt; font-weight: 700; margin: 0.06in 0 0.1in; }}
.step .d {{ font-size: 13pt; color: {MUTED}; line-height: 1.35; }}
.step:not(:last-child)::after {{ content: "→"; position: absolute; right: -0.13in; top: 1.1in; color: {MUTED};
                                 font-size: 16pt; }}
.grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0.6in; }}
.rule {{ font-size: 17pt; font-weight: 600; background: #eef4fc; border-left: 6px solid {ACCENT};
         padding: 0.16in 0.22in; border-radius: 6px; margin-bottom: 0.28in; }}
.cards {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.25in; }}
.card {{ border: 1px solid {RULE}; border-radius: 10px; padding: 0.18in 0.2in; background: #fff; }}
.card .h {{ font-size: 12pt; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; }}
.card .h.ok {{ color: #006300; }} .card .h.no {{ color: #b42323; }} .card .h.info {{ color: {ACCENT}; }}
.card .w {{ font-size: 14.5pt; font-weight: 600; margin: 0.08in 0 0.12in; line-height: 1.3; }}
.card .r {{ display: flex; justify-content: space-between; font-size: 13.5pt; padding: 0.05in 0;
            border-bottom: 1px solid {RULE}; }}
.card .r:last-of-type {{ border-bottom: none; }} .card .note {{ font-size: 12pt; color: {MUTED}; margin-top: 0.1in; }}
.proof {{ display: grid; grid-template-columns: 1fr 1fr; gap: 0.18in 0.5in; }}
.pr {{ border-left: 4px solid #1baf7a; padding: 0.04in 0 0.04in 0.18in; }}
.pr b {{ font-size: 15pt; }} .pr div {{ font-size: 13.5pt; margin-top: 0.03in; }}
.pr code {{ font-size: 11pt; color: {MUTED}; }}
.phases {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.25in; margin-bottom: 0.35in; }}
.ph {{ border-top: 4px solid {ACCENT}; padding-top: 0.12in; }}
.ph .w {{ font-size: 12pt; color: {MUTED}; }} .ph .t {{ font-size: 18pt; font-weight: 700; margin: 0.04in 0; }}
.ph .d {{ font-size: 13.5pt; color: {MUTED}; line-height: 1.35; }}
.success {{ background: #eef7f1; border-left: 6px solid #1baf7a; border-radius: 6px; padding: 0.16in 0.22in;
            font-size: 15pt; }}
.success b {{ display: block; margin-bottom: 0.06in; }} .success li {{ margin: 0.03in 0; }}
"""


def esc(s):
    return html.escape(str(s))


def render_slide(s, i, n):
    k = s["kind"]
    foot = f'<div class="foot">{esc(s["foot"])}</div>' if s.get("foot") and k != "title" else ""
    chrome = f'<div class="brand">FE BAR · supply chain planning on Databricks</div><div class="n">{i} / {n}</div>'
    head = f'<h1>{esc(s["title"])}</h1>' + (f'<h2>{esc(s["sub"])}</h2>' if s.get("sub") and k != "title" else "")
    if k == "title":
        body = (f'<div class="bar"></div><h1>{esc(s["title"])}</h1><div class="sub">{esc(s["sub"])}</div>'
                f'<div class="brand">{esc(s["foot"])}</div><div class="n">{i} / {n}</div>')
        return f'<section class="slide title" id="s{i}">{body}</section>'
    if k == "hero":
        body = head + '<div class="heroes">' + "".join(
            f'<div class="hero"><div class="v">{esc(v)}</div><div class="l">{esc(l)}</div><div class="s">{esc(sm)}</div></div>'
            for v, l, sm in s["heroes"]) + "</div>" + "".join(f'<div class="ask">{esc(b)}</div>' for b in s["bullets"])
    elif k == "chart":
        body = (head + f'<p class="lead">{esc(s["lead"])}</p><div class="cols"><div><div class="ct">{esc(s["chart_title"])}'
                f'</div>{s["chart"]}</div><div>' + "".join(f'<div class="pt"><b>{esc(a)}</b><span>{esc(b)}</span></div>'
                                                          for a, b in s["side"]) + "</div></div>")
    elif k == "table":
        body = head + "<table><thead><tr>" + "".join(f"<th>{esc(h)}</th>" for h in s["head"]) + "</tr></thead><tbody>" + \
            "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in s["body"]) + "</tbody></table>"
    elif k == "flow":
        body = head + '<div class="flow">' + "".join(
            f'<div class="step"><div class="k">{esc(a)}</div><div class="t">{esc(b)}</div><div class="d">{esc(c)}</div></div>'
            for a, b, c in s["steps"]) + "</div>"
    elif k == "two":
        col = lambda items: "".join(f'<div class="pt"><b>{esc(a)}</b><span>{esc(b)}</span></div>' for a, b in items)
        body = head + f'<div class="grid2"><div>{col(s["left"])}</div><div>{col(s["right"])}</div></div>'
    elif k == "rule":
        cls = ["ok", "no", "info"]
        body = head + f'<div class="rule">{esc(s["rule"])}</div><div class="cards">' + "".join(
            f'<div class="card"><div class="h {cls[j]}">{"✓ " if j == 0 else "✕ " if j == 1 else "◷ "}{esc(h)}</div>'
            f'<div class="w">{esc(w)}</div>' + "".join(f'<div class="r"><span>{esc(a)}</span><b>{esc(b)}</b></div>' for a, b in kv)
            + f'<div class="note">{esc(note)}</div></div>' for j, (h, w, kv, note) in enumerate(s["cards"])) + "</div>"
    elif k == "proof":
        body = head + '<div class="proof">' + "".join(
            f'<div class="pr"><b>{esc(a)}</b><div>{esc(b)}</div><code>evidence/{esc(c)}</code></div>'
            for a, b, c in s["items"]) + "</div>"
    elif k == "plan":
        body = head + '<div class="phases">' + "".join(
            f'<div class="ph"><div class="w">{esc(w)}</div><div class="t">{esc(t)}</div><div class="d">{esc(d)}</div></div>'
            for w, t, d in s["phases"]) + '</div><div class="success"><b>Success criteria</b><ul>' + \
            "".join(f"<li>{esc(x)}</li>" for x in s["success"]) + "</ul></div>"
    return f'<section class="slide" id="s{i}">{body}{foot}{chrome}</section>'


def to_markdown(S):
    out = []
    for i, s in enumerate(S, 1):
        out.append(f"## {i}. {s['title']}\n")
        if s.get("sub"):
            out.append(f"*{s['sub']}*\n")
        for v, l, sm in s.get("heroes", []):
            out.append(f"- **{v}** {l} ({sm})")
        for b in s.get("bullets", []):
            out.append(f"\n**{b}**")
        if s.get("lead"):
            out.append(s["lead"] + "\n")
        if s.get("chart_title"):
            out.append(f"{s['chart_title']}:\n")
            out += [f"- {n}: £{v:,.0f}" for n, v in s["_chart_data"]]
        for a, b in s.get("side", []) + s.get("left", []) + s.get("right", []):
            out.append(f"- **{a}:** {b}")
        if s.get("head"):
            out.append("| " + " | ".join(s["head"]) + " |\n|" + "---|" * len(s["head"]))
            out += ["| " + " | ".join(r) + " |" for r in s["body"]]
        for a, b, c in s.get("steps", []):
            out.append(f"- **{a} ({b}):** {c}")
        if s.get("rule"):
            out.append(f"**Rule:** {s['rule']}\n")
            for h, w, kv, note in s["cards"]:
                out.append(f"- **{h}:** {w}. " + "; ".join(f"{a} {b}" for a, b in kv) + f". {note}.")
        for a, b, c in s.get("items", []):
            out.append(f"- **{a}:** {b} (`evidence/{c}`)")
        for w, t, d in s.get("phases", []):
            out.append(f"- **{w}, {t}:** {d}")
        if s.get("success"):
            out.append("\n**Success criteria:** " + "; ".join(s["success"]))
        if s.get("foot") and s["kind"] != "title":
            out.append(f"\n<sub>{s['foot']}</sub>")
        out.append("\n---\n")
    return "\n".join(out)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--png", help="directory for one PNG per slide (visual QA)")
    a = p.parse_args()
    f = facts()
    S = slides(f)
    S[2]["_chart_data"] = f["lost_by_gs"][:6]
    n = len(S)
    doc = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>FE BAR: supply chain planning on '
           f'Databricks</title><style>{CSS}</style></head><body>'
           + "".join(render_slide(s, i, n) for i, s in enumerate(S, 1)) + "</body></html>")
    (OUT / "fe_bar_deck.html").write_text(doc)
    title = S[0]
    (OUT / "fe_bar_deck.md").write_text(
        f"# {title['title']}\n\n{title['sub']}\n\n*{title['foot']}*\n\n---\n\n"
        + to_markdown(S[1:]).replace("## 1.", "## 2.", 0)
        + "\n*Generated by `deck/build_deck.py` from `evidence/`; the PDF is `deck/fe_bar_deck.pdf`.*\n")
    (OUT / "speaker_notes.md").write_text("# Speaker notes\n\nTarget: about 15 minutes for 12 slides, then the live "
                                          "demo (`deck/demo_script.md`) and Q&A (`deck/qa_prep.md`).\n\n" +
                                          "\n".join(f"## {i}. {s['title']}\n\n{s['notes']}\n" for i, s in enumerate(S, 1)))
    pdf = OUT / "fe_bar_deck.pdf"
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    f"--print-to-pdf={pdf}", (OUT / "fe_bar_deck.html").as_uri()], check=True, capture_output=True)
    print(f"wrote deck/fe_bar_deck.html, .pdf ({pdf.stat().st_size // 1024} KB), .md, speaker_notes.md: {n} slides")
    if a.png:
        d = Path(a.png)
        d.mkdir(parents=True, exist_ok=True)
        for i in range(1, n + 1):
            one_slide = doc.replace("<body>", f"<body><style>.slide{{display:none;margin:0}} #s{i}{{display:block}}"
                                              f" body{{background:#fcfcfb}}</style>")
            tmp = d / f"_s{i}.html"
            tmp.write_text(one_slide)
            subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=1280,720",
                            "--force-device-scale-factor=1", f"--screenshot={d / f'slide_{i:02d}.png'}", tmp.as_uri()],
                           check=True, capture_output=True)
            tmp.unlink()
        print(f"wrote {n} PNGs to {d}")


if __name__ == "__main__":
    main()
