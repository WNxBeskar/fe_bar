"""Create (or update) the AI/BI Genie space over the gold supply chain tables.

Standard library only: calls the Genie management API through the Databricks CLI,
so it runs from a laptop with just `databricks auth login` done.

  python3 src/genie/create_genie_space.py --profile fe-bar --warehouse-id <id> [--space-id <existing>]
"""

import argparse
import json
import subprocess
import uuid

TITLE = "Games Workshop Supply Chain Planner"
DESCRIPTION = ("Ask about demand, stock, service levels and reorder recommendations for Games Workshop "
               "products across the Memphis, Nottingham, Rotterdam and Sydney distribution centres.")

TABLES = [
    "gold.reorder_recommendations", "gold.reorder_approvals", "gold.demand_forecast", "gold.inventory_position",
    "gold.daily_demand_sku_dc",
    "gold.kpi_service_daily", "gold.supplier_lead_time_stats", "gold.abc_xyz_classification",
    "silver.dim_product", "silver.dim_dc", "silver.release_calendar",
    # Metric views: governed KPI definitions (prefer these for KPI questions)
    "gold_semantic.sales_performance", "gold_semantic.inventory_health", "gold_semantic.stockout_risk",
    "gold_semantic.forecast_accuracy", "gold_semantic.supplier_performance",
    "gold_semantic.stock_move_costs", "gold_semantic.logistics_spend", "gold_semantic.dim_tariff",
    "gold_semantic.dim_transfer_lane",
]

INSTRUCTIONS = """\
Domain: Games Workshop (Warhammer) product distribution. DC codes: DC-MEM = Memphis (US), DC-NOT = Nottingham (UK),
DC-EUR = Rotterdam EU hub, DC-SYD = Sydney. When a user names a city or region, map it to the dc_id.
- silver.dim_product is SCD Type 2: always filter `__END_AT IS NULL` for current product attributes and prices.
- Categories include Warhammer 40,000, Age of Sigmar, Kill Team, Horus Heresy, Warhammer Underworlds, Citadel Colour
  (paints: Base, Layer, Shade, Contrast, Technical, Spray), Hobby Tools and Black Library. "Paints" means category
  'Citadel Colour'. "Contrast" means subcategory 'Contrast'. A "Combat Patrol" is subcategory 'Combat Patrol'.
- Pre-orders open on a Saturday one week before release ("pre-order Saturday"); see silver.release_calendar.
- Fill rate = units_shipped / units_ordered. OTIF = order lines delivered on time and in full (otif_rate).
- "Stockout" or "out of stock" = qty_on_hand = 0 (inventory) or stockout_flag = true (demand censored).
- Reorder questions: use gold.reorder_recommendations. reorder_flag = true means inventory_position <= reorder_point.
  Priority order: Critical > High > Medium > Low. Value of an order = recommended_qty * unit_cost_gbp.
- Planner decisions: gold.reorder_approvals (one row per decision, latest decided_at wins per recommendation_id).
  "Approved value" = approved_qty * unit_cost_gbp joined from gold.reorder_recommendations.
- KPI questions (net sales, gross margin, lost sales, fill rate, OTIF, burn rate, weeks of supply, turns, stockout
  probability, expected lost sales, forecast accuracy / actual vs projected, supplier on-time) should use the
  gold_semantic metric views with MEASURE(`<measure name>`) so definitions match the business glossary.
- Faction shorthand: SM = Space Marines, BA = Blood Angels, AdMech = Adeptus Mechanicus, AM / Guard = Astra Militarum,
  CSM = Chaos Space Marines, DG = Death Guard, TS = Thousand Sons, GK = Grey Knights, Nids = Tyranids, Crons = Necrons,
  SCE = Stormcast Eternals. Use the `Faction Abbrev` dimension or silver.dim_product.faction.
- Stock moves between DCs: use gold_semantic.stock_move_costs (what-if cost per unit by SKU, lane, mode and
  `Tariff Scenario`; default to 'Baseline' unless the user names a scenario) and gold_semantic.logistics_spend
  (historical transfer actuals). Total move cost = `Avg Fixed Cost Per Move GBP` + units x
  `Avg Variable Cost Per Unit GBP`. Net duty can be negative when US duty-paid stock is re-exported (drawback).
  Logistics and tariff data are simulated, illustrative rates.
- "Burn rate" = units shipped per week. "WOS" = weeks of supply = on hand / weekly burn rate.
- Monetary values are GBP. Report units as whole numbers and rates as percentages.
- "Last quarter" / "last month" are relative to the latest date in the data, not today's date.
"""

SAMPLE_QUESTIONS = [
    "Which A-class SKUs in Memphis are projected to stock out in the next 14 days?",
    "Show critical and high priority reorder recommendations with order value",
    "What was the fill rate by DC last quarter?",
    "Top 10 Citadel Contrast paints by units ordered in the last 90 days",
    "Which supplier has the worst on-time receipt rate into Sydney?",
    "How did the edition launch affect Warhammer 40,000 demand?",
    "Total recommended order value by supplier",
    "Which Combat Patrols have less than 14 days of supply?",
    "Compare OTIF for Black Friday week vs the rest of November 2025",
    "Forecast units for Space Marines products next 30 days by DC",
    "Gross margin % by game system over the last 12 months",
    "Weeks of supply and weekly burn rate for AdMech by DC",
    "Expected lost sales from stockout risk by DC",
    "Cheapest way to move 20 cases of Contrast paint from Sydney to Memphis, and the tariff impact",
    "How does the US 25% tariff scenario change the cost of moving 40k stock into Memphis?",
]


def cli(profile, method, path, body=None):
    cmd = ["databricks", "api", method, path, "--profile", profile]
    if body is not None:
        cmd += ["--json", json.dumps(body)]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else {}


def serialized_space(catalog):
    return {
        "version": 1,
        "config": {"sample_questions": [{"id": uuid.uuid4().hex, "question": [q]} for q in SAMPLE_QUESTIONS]},
        "data_sources": {"tables": [{"identifier": f"{catalog}.{t}"} for t in sorted(TABLES)]},
        "instructions": {"text_instructions": [{"id": uuid.uuid4().hex, "content": [INSTRUCTIONS]}]},
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default="fe-bar")
    p.add_argument("--warehouse-id", required=True)
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    p.add_argument("--space-id", help="update this existing space instead of creating one")
    a = p.parse_args()

    body = {"title": TITLE, "description": DESCRIPTION, "warehouse_id": a.warehouse_id,
            "serialized_space": json.dumps(serialized_space(a.catalog))}
    if a.space_id:
        resp = cli(a.profile, "patch", f"/api/2.0/genie/spaces/{a.space_id}", body)
    else:
        resp = cli(a.profile, "post", "/api/2.0/genie/spaces", body)
    space_id = resp.get("space_id", a.space_id)
    print(json.dumps({"space_id": space_id, "title": resp.get("title", TITLE)}, indent=2))
    print("Set GENIE_SPACE_ID in app/app.yaml to this value, then redeploy the app.")


if __name__ == "__main__":
    main()
