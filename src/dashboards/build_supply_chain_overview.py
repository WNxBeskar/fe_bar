"""Generate the AI/BI dashboard `dashboards/supply_chain_overview.lvdash.json` from the gold_semantic metric views.

Every KPI comes from a metric view via MEASURE(), so the dashboard, Genie and the app share one definition.
DC colours are fixed per DC (categorical slots 1-4: Memphis blue, Nottingham orange, Rotterdam aqua, Sydney
yellow) and never follow rank. Run after changing a dataset, then `databricks bundle deploy`:

  python3 src/dashboards/build_supply_chain_overview.py [--catalog fe_bar_tinsley_catalog]
"""

import argparse
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "dashboards" / "supply_chain_overview.lvdash.json"

DC_COLORS = {"Memphis": "#2a78d6", "Nottingham": "#eb6834", "Rotterdam": "#1baf7a", "Sydney": "#eda100"}
SERIES = ["#2a78d6", "#eb6834"]  # slot 1, slot 2 for two-series charts
DC_SHORT = ("CASE DC WHEN 'Memphis Distribution Centre' THEN 'Memphis' WHEN 'Nottingham Distribution Centre' "
            "THEN 'Nottingham' WHEN 'Rotterdam EU Hub' THEN 'Rotterdam' WHEN 'Sydney Distribution Centre' "
            "THEN 'Sydney' END")

GBP = {"type": "number-currency", "currencyCode": "GBP", "abbreviation": "compact",
       "decimalPlaces": {"type": "max", "places": 1}}
PCT = {"type": "number-percent", "decimalPlaces": {"type": "max", "places": 1}}
NUM = {"type": "number-plain", "abbreviation": "compact", "decimalPlaces": {"type": "max", "places": 1}}


def datasets(c):
    s = f"{c}.gold_semantic"
    last_12m = f"`Order Date` > (SELECT DATE_SUB(MAX(order_date), 365) FROM {c}.silver.fct_order_line)"
    last_52w = f"`Order Week` > (SELECT DATE_SUB(MAX(order_date), 364) FROM {c}.silver.fct_order_line)"
    return {
        "kpi_sales": ("Sales KPIs, last 12 months", f"""
SELECT MEASURE(`Net Sales GBP`) AS net_sales, MEASURE(`Gross Margin Pct`) AS gm_pct,
       MEASURE(`Unit Fill Rate`) AS fill_rate, MEASURE(`OTIF Rate`) AS otif,
       MEASURE(`Lost Sales GBP`) AS lost_sales
FROM {s}.sales_performance WHERE {last_12m}"""),
        "kpi_stock": ("Stock and risk KPIs, latest", f"""
SELECT i.wos, i.on_hand_value, r.exp_lost_sales, r.high_risk_lines
FROM (SELECT MEASURE(`Weeks of Supply`) AS wos, MEASURE(`Avg On Hand Value GBP`) AS on_hand_value
      FROM {s}.inventory_health WHERE `Is Latest Snapshot`) i
CROSS JOIN (SELECT MEASURE(`Expected Lost Sales GBP`) AS exp_lost_sales,
                   MEASURE(`Lines At High Risk`) AS high_risk_lines FROM {s}.stockout_risk) r"""),
        "weekly_by_dc": ("Weekly sales and fill rate by DC, last 52 weeks", f"""
SELECT `Order Week` AS week, {DC_SHORT} AS dc, MEASURE(`Net Sales GBP`) AS net_sales,
       MEASURE(`Unit Fill Rate`) AS fill_rate
FROM {s}.sales_performance WHERE {last_52w} GROUP BY ALL"""),
        "by_game_system": ("Sales, margin and lost sales by game system, last 12 months", f"""
SELECT `Game System` AS game_system, MEASURE(`Net Sales GBP`) AS net_sales,
       MEASURE(`Gross Margin Pct`) AS gm_pct, MEASURE(`Lost Sales GBP`) AS lost_sales
FROM {s}.sales_performance WHERE {last_12m} GROUP BY ALL"""),
        "stock_by_dc": ("Stock cover and excess by DC, latest", f"""
SELECT {DC_SHORT} AS dc, MEASURE(`Weeks of Supply`) AS wos, MEASURE(`Excess Stock Value GBP`) AS excess_value,
       MEASURE(`Stockout SKU Day Rate`) AS oos_rate
FROM {s}.inventory_health WHERE `Is Latest Snapshot` GROUP BY ALL"""),
        "risk_by_dc": ("Stockout risk by DC", f"""
SELECT {DC_SHORT} AS dc, MEASURE(`Expected Lost Sales GBP`) AS exp_lost_sales,
       MEASURE(`Lines At High Risk`) AS high_risk_lines
FROM {s}.stockout_risk GROUP BY ALL"""),
        "risk_top": ("Top stockout risks", f"""
SELECT {DC_SHORT} AS dc, SKU AS sku, Product AS product, `Faction Abbrev` AS faction, Priority AS priority,
       MEASURE(`Avg Stockout Probability`) AS stockout_probability,
       MEASURE(`Expected Lost Sales GBP`) AS expected_lost_sales,
       MEASURE(`Forward Weeks of Supply`) AS forward_wos,
       MEASURE(`Recommended Order Value GBP`) AS recommended_order_value
FROM {s}.stockout_risk GROUP BY ALL ORDER BY expected_lost_sales DESC LIMIT 25"""),
        "forecast_weekly": ("Actual vs forecast units, backtest", f"""
SELECT `Target Week` AS week, 'Actual' AS series, MEASURE(`Actual Units`) AS units
FROM {s}.forecast_accuracy WHERE `Record Type` = 'Backtest' GROUP BY ALL
UNION ALL
SELECT `Target Week`, 'Forecast', MEASURE(`Forecast Units`)
FROM {s}.forecast_accuracy WHERE `Record Type` = 'Backtest' GROUP BY ALL"""),
        "kpi_supply": ("Supplier, logistics and data quality KPIs", f"""
SELECT sp.otif, sp.lt_vs_quoted, lg.logistics_cost, lg.duty_paid, fa.accuracy, q.quarantined
FROM (SELECT MEASURE(`Supplier OTIF Rate`) AS otif, MEASURE(`Lead Time Variance vs Quoted Days`) AS lt_vs_quoted
      FROM {s}.supplier_performance) sp
CROSS JOIN (SELECT MEASURE(`Total Logistics Cost GBP`) AS logistics_cost, MEASURE(`Duty Paid GBP`) AS duty_paid
            FROM {s}.logistics_spend) lg
CROSS JOIN (SELECT MEASURE(`Forecast Accuracy`) AS accuracy FROM {s}.forecast_accuracy
            WHERE `Record Type` = 'Backtest') fa
CROSS JOIN (SELECT {' + '.join(f'(SELECT COUNT(*) FROM {c}.quarantine.{t})' for t in QUARANTINE)} AS quarantined) q"""),
        "supplier": ("Supplier scorecard", f"""
SELECT Supplier AS supplier, MEASURE(`Supplier OTIF Rate`) AS otif, MEASURE(`Avg Lead Time Days`) AS lead_time,
       MEASURE(`Lead Time Variance vs Quoted Days`) AS lt_vs_quoted, MEASURE(`Open PO Value GBP`) AS open_po_value
FROM {s}.supplier_performance GROUP BY ALL"""),
        "logistics_lane": ("Logistics cost by lane", f"""
SELECT Lane AS lane, MEASURE(`Total Logistics Cost GBP`) AS logistics_cost, MEASURE(`Duty Paid GBP`) AS duty_paid,
       MEASURE(`Logistics Cost Per Unit GBP`) AS cost_per_unit
FROM {s}.logistics_spend GROUP BY ALL"""),
        "tariff_scenarios": ("Net duty into Memphis by tariff scenario (sea, Warhammer 40,000)", f"""
SELECT `Tariff Scenario` AS scenario, MEASURE(`Effective Net Duty Rate`) AS net_duty_rate,
       MEASURE(`Avg Net Duty Per Unit GBP`) AS net_duty_per_unit
FROM {s}.stock_move_costs
WHERE `Destination DC` = 'Memphis Distribution Centre' AND `Origin DC` = 'Nottingham Distribution Centre'
  AND Mode = 'Sea' AND `Game System` = 'Warhammer 40,000'
GROUP BY ALL"""),
        "quarantine": ("Quarantined records by feed", " UNION ALL ".join(
            f"SELECT '{t}' AS feed, COUNT(*) AS quarantined_rows FROM {c}.quarantine.{t}" for t in QUARANTINE)),
    }


QUARANTINE = ["dim_product", "dim_customer", "fct_order_line", "fct_shipment", "fct_inventory_daily",
              "fct_purchase_order", "fct_po_receipt", "dim_transfer_lane", "dim_tariff", "fct_stock_transfer"]


def field(name, fmt=None, display=None, **enc):
    e = {"fieldName": name, "displayName": display or name.replace("_", " ").capitalize(), **enc}
    if fmt:
        e["format"] = fmt
    return e


def widget(wid, ds, fields, spec, pos):
    return {"widget": {"name": wid,
                       "queries": [{"name": "main_query", "query": {
                           "datasetName": ds, "disaggregated": True,
                           "fields": [{"name": f, "expression": f"`{f}`"} for f in fields]}}],
                       "spec": spec},
            "position": dict(zip(("x", "y", "width", "height"), pos))}


def counter(wid, ds, col, title, fmt, pos):
    return widget(wid, ds, [col], {"version": 2, "widgetType": "counter",
                                   "encodings": {"value": field(col, fmt, title)},
                                   "frame": {"showTitle": True, "title": title}}, pos)


def dc_color(name="dc"):
    return field(name, display="DC", scale={"type": "categorical", "mappings": [
        {"value": k, "color": v} for k, v in DC_COLORS.items()]})


def chart(kind, wid, ds, x, y, title, pos, color=None, x_type="quantitative", y_type="quantitative",
          x_fmt=None, y_fmt=None, x_name=None, y_name=None, desc=None):
    enc = {"x": field(x, x_fmt, x_name, scale={"type": x_type}),
           "y": field(y, y_fmt, y_name, scale={"type": y_type})}
    fields = [x, y]
    if color:
        enc["color"] = color
        fields.append(color["fieldName"])
    frame = {"showTitle": True, "title": title}
    if desc:
        frame |= {"showDescription": True, "description": desc}
    return widget(wid, ds, fields, {"version": 3, "widgetType": kind, "encodings": enc, "frame": frame}, pos)


def table(wid, ds, cols, title, pos):
    return widget(wid, ds, [c for c, *_ in cols], {
        "version": 1, "widgetType": "table",
        "encodings": {"columns": [
            {"fieldName": c, "displayName": d, "type": t, "displayAs": "number" if t != "string" else "string",
             **({"numberFormat": nf} if nf else {}), "visible": True, "order": i, "alignContent": a}
            for i, (c, d, t, nf, a) in enumerate(cols)]},
        "invisibleColumns": [], "allowHTMLByDefault": False, "itemsPerPage": 25, "condensed": True,
        "withRowNumber": False,
        "frame": {"showTitle": True, "title": title}}, pos)


def text(wid, lines, pos):
    return {"widget": {"name": wid, "multilineTextboxSpec": {"lines": lines}},
            "position": dict(zip(("x", "y", "width", "height"), pos))}


def pages():
    dc_axis = dict(x_type="categorical", x_name="DC")
    overview = [
        text("title", ["## Games Workshop distribution: supply chain overview",
                       "Synthetic data. KPIs from `gold_semantic` metric views: sales over the last 12 months, stock "
                       "and risk at the latest snapshot. Risk = chance of stocking out within lead time if no "
                       "further order is placed."], (0, 0, 6, 2)),
        counter("k_sales", "kpi_sales", "net_sales", "Net sales (12m)", GBP, (0, 2, 1, 3)),
        counter("k_gm", "kpi_sales", "gm_pct", "Gross margin", PCT, (1, 2, 1, 3)),
        counter("k_fill", "kpi_sales", "fill_rate", "Unit fill rate", PCT, (2, 2, 1, 3)),
        counter("k_otif", "kpi_sales", "otif", "OTIF", PCT, (3, 2, 1, 3)),
        counter("k_lost", "kpi_sales", "lost_sales", "Lost sales (12m)", GBP, (4, 2, 1, 3)),
        counter("k_wos", "kpi_stock", "wos", "Weeks of supply", NUM, (5, 2, 1, 3)),
        chart("line", "c_sales_wk", "weekly_by_dc", "week", "net_sales", "Weekly net sales by DC", (0, 5, 3, 6),
              color=dc_color(), x_type="temporal", y_fmt=GBP, x_name="Week", y_name="Net sales"),
        chart("line", "c_fill_wk", "weekly_by_dc", "week", "fill_rate", "Weekly unit fill rate by DC", (3, 5, 3, 6),
              color=dc_color(), x_type="temporal", y_fmt=PCT, x_name="Week", y_name="Fill rate"),
        chart("bar", "c_gs_sales", "by_game_system", "net_sales", "game_system", "Net sales by game system (12m)",
              (0, 11, 2, 6), y_type="categorical", x_fmt=GBP, x_name="Net sales", y_name="Game system"),
        chart("bar", "c_gs_gm", "by_game_system", "gm_pct", "game_system", "Gross margin by game system (12m)",
              (2, 11, 2, 6), y_type="categorical", x_fmt=PCT, x_name="Gross margin", y_name="Game system"),
        chart("bar", "c_gs_lost", "by_game_system", "lost_sales", "game_system", "Lost sales by game system (12m)",
              (4, 11, 2, 6), y_type="categorical", x_fmt=GBP, x_name="Lost sales", y_name="Game system"),
        chart("bar", "c_wos_dc", "stock_by_dc", "dc", "wos", "Weeks of supply by DC (latest)", (0, 17, 2, 6),
              color=dc_color(), y_fmt=NUM, y_name="Weeks of supply", **dc_axis),
        chart("bar", "c_risk_dc", "risk_by_dc", "dc", "exp_lost_sales", "Expected lost sales at risk by DC",
              (2, 17, 2, 6), color=dc_color(), y_fmt=GBP, y_name="Expected lost sales", **dc_axis,
              desc="If no further order is placed now"),
        chart("bar", "c_excess_dc", "stock_by_dc", "dc", "excess_value", "Excess stock value by DC (>17 wks cover)",
              (4, 17, 2, 6), color=dc_color(), y_fmt=GBP, y_name="Excess value", **dc_axis),
        counter("k_risk", "kpi_stock", "exp_lost_sales", "Expected lost sales at risk", GBP, (0, 23, 1, 3)),
        counter("k_hi", "kpi_stock", "high_risk_lines", "SKU x DC lines at high risk", NUM, (0, 26, 1, 3)),
        counter("k_inv", "kpi_stock", "on_hand_value", "Inventory value (cost)", GBP, (0, 29, 1, 3)),
        table("t_risk", "risk_top", [
            ("dc", "DC", "string", None, "left"), ("sku", "SKU", "string", None, "left"),
            ("product", "Product", "string", None, "left"), ("faction", "Faction", "string", None, "left"),
            ("priority", "Priority", "string", None, "left"),
            ("stockout_probability", "Stockout probability", "float", "0.0%", "right"),
            ("expected_lost_sales", "Expected lost sales £", "float", "£#,##0", "right"),
            ("forward_wos", "Forward WOS", "float", "0.0", "right"),
            ("recommended_order_value", "Recommended order £", "float", "£#,##0", "right"),
        ], "Top 25 stockout risks (SKU x DC)", (1, 23, 5, 9)),
    ]
    supply = [
        text("title2", ["## Supply, logistics and data quality",
                        "Supplier delivery, forecast accuracy, inter-DC transfer costs and tariff scenarios "
                        "(simulated, illustrative rates), and records held in the quarantine schema."], (0, 0, 6, 2)),
        counter("k_sotif", "kpi_supply", "otif", "Supplier OTIF", PCT, (0, 2, 1, 3)),
        counter("k_lt", "kpi_supply", "lt_vs_quoted", "Lead time vs quoted (days)", NUM, (1, 2, 1, 3)),
        counter("k_acc", "kpi_supply", "accuracy", "Forecast accuracy (SKU x DC daily)", PCT, (2, 2, 1, 3)),
        counter("k_log", "kpi_supply", "logistics_cost", "Transfer cost (2 yrs)", GBP, (3, 2, 1, 3)),
        counter("k_duty", "kpi_supply", "duty_paid", "Duty paid on transfers", GBP, (4, 2, 1, 3)),
        counter("k_q", "kpi_supply", "quarantined", "Quarantined records", NUM, (5, 2, 1, 3)),
        chart("line", "c_fc", "forecast_weekly", "week", "units", "Actual vs forecast units per week (backtest)",
              (0, 5, 3, 6), x_type="temporal", y_fmt=NUM, x_name="Week", y_name="Units",
              color=field("series", display="Series", scale={"type": "categorical", "mappings": [
                  {"value": "Actual", "color": SERIES[0]}, {"value": "Forecast", "color": SERIES[1]}]})),
        chart("bar", "c_sup", "supplier", "otif", "supplier", "Supplier OTIF receipt rate", (3, 5, 3, 6),
              y_type="categorical", x_fmt=PCT, x_name="OTIF", y_name="Supplier"),
        chart("bar", "c_lane", "logistics_lane", "logistics_cost", "lane", "Transfer cost by lane (2 yrs)",
              (0, 11, 3, 7), y_type="categorical", x_fmt=GBP, x_name="Total logistics cost", y_name="Lane"),
        chart("bar", "c_tariff", "tariff_scenarios", "scenario", "net_duty_per_unit",
              "Net duty per unit into Memphis by tariff scenario", (3, 11, 3, 7), x_type="categorical",
              y_fmt=GBP, x_name="Scenario", y_name="Net duty per unit",
              desc="Nottingham to Memphis by sea, Warhammer 40,000"),
        chart("bar", "c_q", "quarantine", "quarantined_rows", "feed", "Quarantined records by feed", (0, 18, 6, 6),
              y_type="categorical", x_fmt=NUM, x_name="Records", y_name="Feed"),
    ]
    return [{"name": "overview", "displayName": "Network overview", "pageType": "PAGE_TYPE_CANVAS", "layout": overview},
            {"name": "supply", "displayName": "Supply, logistics & data quality", "pageType": "PAGE_TYPE_CANVAS",
             "layout": supply}]


def build(catalog):
    return {"datasets": [{"name": k, "displayName": d, "queryLines": [line + "\n" for line in q.strip().splitlines()]}
                         for k, (d, q) in datasets(catalog).items()],
            "pages": pages()}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    a = p.parse_args()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(build(a.catalog), indent=2) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
