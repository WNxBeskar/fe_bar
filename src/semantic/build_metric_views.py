"""Build the gold_semantic layer: a conformed product dimension and Unity Catalog metric views that define the
planning and commercial KPIs once, for Genie, AI/BI dashboards, the app and SQL users.

  sales_performance      order-line grain: net sales, gross margin, lost sales, fill rate, OTIF, weekly burn
  inventory_health       SKU x DC x day: on hand, weekly burn (trailing 4 wk), weeks of supply, turns, DIO, excess
  stockout_risk          SKU x DC latest: probability of stocking out within lead time, expected lost units / GBP
  forecast_accuracy      actual vs projected: backtest (with actuals) + forward forecast; WAPE, bias, P90 coverage
  supplier_performance   PO grain: on-time / in-full receipts, lead time vs quoted, open PO value
  stock_move_costs       SKU x lane x mode x tariff scenario: what-if cost per unit to move stock between DCs
                         (freight, handling, insurance, destination duty, drawback, fixed cost per move, transit)
  logistics_spend        historical inter-DC transfers: freight vs quote, handling, customs, duty paid, cost per unit
Plus conformed dims dim_product, dim_transfer_lane (current rate card) and dim_tariff (scenarios, effective dates).

Each view is sliceable by game system (range), product type, faction (with abbreviations such as SM, AdMech),
grand alliance, DC and region. Run as a job task, or import `statements(catalog)` to run the DDL elsewhere.
"""

import argparse

FX_TO_GBP = "CASE currency WHEN 'GBP' THEN 1.0 WHEN 'USD' THEN 0.79 WHEN 'EUR' THEN 0.85 WHEN 'AUD' THEN 0.52 END"

FACTIONS = {  # faction -> (abbreviation, grand alliance)
    "Space Marines": ("SM", "Imperium"), "Blood Angels": ("BA", "Imperium"),
    "Adeptus Mechanicus": ("AdMech", "Imperium"), "Astra Militarum": ("AM", "Imperium"),
    "Adepta Sororitas": ("Sisters", "Imperium"), "Adeptus Custodes": ("Custodes", "Imperium"),
    "Grey Knights": ("GK", "Imperium"), "Imperial Knights": ("IK", "Imperium"),
    "Chaos Space Marines": ("CSM", "Chaos"), "Death Guard": ("DG", "Chaos"), "Thousand Sons": ("TS", "Chaos"),
    "World Eaters": ("WE", "Chaos"),
    "Aeldari": ("Eldar", "Xenos"), "Drukhari": ("DE", "Xenos"), "Genestealer Cults": ("GSC", "Xenos"),
    "Leagues of Votann": ("Votann", "Xenos"), "Necrons": ("Crons", "Xenos"), "Orks": ("Orks", "Xenos"),
    "T'au Empire": ("Tau", "Xenos"), "Tyranids": ("Nids", "Xenos"),
    "Stormcast Eternals": ("SCE", "Order"), "Seraphon": ("Seraphon", "Order"),
    "Lumineth Realm-lords": ("LRL", "Order"), "Kharadron Overlords": ("KO", "Order"), "Sylvaneth": ("Sylvaneth", "Order"),
    "Skaven": ("Skaven", "Chaos"), "Slaves to Darkness": ("StD", "Chaos"),
    "Soulblight Gravelords": ("SBGL", "Death"), "Nighthaunt": ("NH", "Death"), "Flesh-eater Courts": ("FEC", "Death"),
    "Ossiarch Bonereapers": ("OBR", "Death"),
    "Orruk Warclans": ("Orruks", "Destruction"),
}

# Product dimensions shared by every metric view (join alias `j_product`)
PRODUCT_DIMS = """
  - name: Game System
    expr: j_product.game_system
    comment: Product range, e.g. Warhammer 40,000, Age of Sigmar, Kill Team, Citadel Colour
    synonyms: [range, product range, category, system]
  - name: Product Type
    expr: j_product.product_type
    comment: Subcategory, e.g. Combat Patrol, Units, Spearhead, Contrast, Layer
    synonyms: [subcategory, sub range]
  - name: Faction
    expr: j_product.faction_name
    comment: Army faction; 'Non-faction' for paints, tools, books and generic boxes
    synonyms: [army, codex]
  - name: Faction Abbrev
    expr: j_product.faction_abbrev
    comment: Common shorthand, e.g. SM = Space Marines, AdMech = Adeptus Mechanicus, CSM = Chaos Space Marines
    synonyms: [faction code, army code]
  - name: Grand Alliance
    expr: j_product.grand_alliance
    comment: Imperium / Chaos / Xenos (40k-era) or Order / Chaos / Death / Destruction (Age of Sigmar)
    synonyms: [alliance, super faction]
  - name: Product
    expr: j_product.product_name
  - name: SKU
    expr: source.sku
  - name: Lifecycle Status
    expr: j_product.lifecycle_status
  - name: Limited Edition
    expr: j_product.is_limited_edition
"""

DC_DIMS = """
  - name: DC
    expr: j_dc.dc_name
    synonyms: [distribution centre, warehouse, site]
  - name: DC Region
    expr: j_dc.region
    synonyms: [region, market]
"""


def time_dims(col, label):
    return f"""
  - name: {label} Date
    expr: {col}
  - name: {label} Week
    expr: DATE_TRUNC('WEEK', {col})
    comment: Week starting Monday
  - name: {label} Month
    expr: DATE_TRUNC('MONTH', {col})
  - name: {label} Quarter
    expr: DATE_TRUNC('QUARTER', {col})
  - name: {label} Year
    expr: YEAR({col})
"""


def metric_view(name, comment, source, joins, dims, measures):
    return f"""CREATE OR REPLACE VIEW {name}
WITH METRICS LANGUAGE YAML
AS $$
version: 1.1
comment: "{comment}"
source: |
{indent(source)}
joins:{joins}
dimensions:{dims}
measures:{measures}
$$"""


def indent(sql, n=2):
    return "\n".join(" " * n + line for line in sql.strip("\n").splitlines())


def joins(c, *extra, base_joins=("product", "dc")):
    base = {
        "product": f"""
  - name: j_product
    source: {c}.gold_semantic.dim_product
    on: source.sku = j_product.sku""",
        "dc": f"""
  - name: j_dc
    source: {c}.silver.dim_dc
    on: source.dc_id = j_dc.dc_id""",
        "abc": f"""
  - name: j_abc
    source: {c}.gold.abc_xyz_classification
    on: source.sku = j_abc.sku AND source.dc_id = j_abc.dc_id""",
        "customer": f"""
  - name: j_customer
    source: {c}.silver.dim_customer
    on: source.customer_id = j_customer.customer_id""",
        "supplier": f"""
  - name: j_supplier
    source: {c}.silver.dim_supplier
    on: source.supplier_id = j_supplier.supplier_id""",
        "origin_dc": f"""
  - name: j_origin_dc
    source: {c}.silver.dim_dc
    on: source.origin_dc_id = j_origin_dc.dc_id""",
        "dest_dc": f"""
  - name: j_dest_dc
    source: {c}.silver.dim_dc
    on: source.dest_dc_id = j_dest_dc.dc_id""",
    }
    return "".join(base[k] for k in (*base_joins, *extra))


ABC_DIMS = """
  - name: ABC Class
    expr: COALESCE(j_abc.abc_class, 'C')
    comment: A = top 80% of trailing-365-day revenue in the DC, B = next 15%, C = rest
  - name: XYZ Class
    expr: COALESCE(j_abc.xyz_class, 'Z')
    comment: Demand variability; X = weekly CV < 0.5, Y < 1.0, Z otherwise
"""


def dim_product(c):
    cases = "\n".join(f"        WHEN '{f.replace(chr(39), chr(39) * 2)}' THEN '{a}'" for f, (a, _) in FACTIONS.items())
    alliances = "\n".join(f"        WHEN '{f.replace(chr(39), chr(39) * 2)}' THEN '{g}'" for f, (_, g) in FACTIONS.items())
    return f"""CREATE OR REPLACE VIEW {c}.gold_semantic.dim_product
COMMENT 'Current product attributes (SCD2 current rows) with game system, faction abbreviation and grand alliance'
AS SELECT sku, product_name, category AS game_system, subcategory AS product_type,
       COALESCE(faction, 'Non-faction') AS faction_name,
       CASE faction
{cases}
        ELSE 'Non-faction' END AS faction_abbrev,
       CASE faction
{alliances}
        ELSE 'Non-faction' END AS grand_alliance,
       supplier_id, case_pack, is_limited_edition, lifecycle_status, launch_date, gbp_list_price, unit_cost_gbp
FROM {c}.silver.dim_product WHERE __END_AT IS NULL"""


def sales_performance(c):
    source = f"""
SELECT l.order_line_id, l.order_id, l.order_date, l.customer_id, l.dc_id, l.sku, l.channel, l.is_preorder,
       l.qty_ordered, COALESCE(s.qty_shipped, 0) AS qty_shipped,
       GREATEST(l.qty_ordered - COALESCE(s.qty_shipped, 0), 0) AS qty_short,
       l.unit_price * ({FX_TO_GBP.replace('currency', 'l.currency')}) AS unit_price_gbp,
       s.ship_date, s.promised_delivery_date, s.actual_delivery_date
FROM {c}.silver.fct_order_line l
LEFT JOIN (SELECT order_line_id, SUM(qty_shipped) AS qty_shipped, MIN(ship_date) AS ship_date,
                  MAX(promised_delivery_date) AS promised_delivery_date,
                  MAX(actual_delivery_date) AS actual_delivery_date
           FROM {c}.silver.fct_shipment GROUP BY order_line_id) s
  ON s.order_line_id = l.order_line_id"""
    dims = time_dims("source.order_date", "Order") + DC_DIMS + PRODUCT_DIMS + ABC_DIMS + """
  - name: Channel
    expr: source.channel
    comment: Trade (stockists, Warhammer stores) or Direct (webstore)
  - name: Customer Type
    expr: j_customer.customer_type
  - name: Customer Country
    expr: j_customer.country
  - name: Pre-order
    expr: source.is_preorder
"""
    measures = """
  - name: Order Lines
    expr: COUNT(1)
  - name: Orders
    expr: COUNT(DISTINCT source.order_id)
  - name: Active Customers
    expr: COUNT(DISTINCT source.customer_id)
  - name: Units Ordered
    expr: SUM(source.qty_ordered)
    synonyms: [demand units]
  - name: Units Shipped
    expr: SUM(source.qty_shipped)
    synonyms: [units sold, consumption]
  - name: Units Lost
    expr: SUM(source.qty_short)
    comment: Units ordered but not shipped (stockout-censored demand)
    synonyms: [units short, lost units]
  - name: Demand Value GBP
    expr: SUM(source.qty_ordered * source.unit_price_gbp)
    comment: Value of all units ordered at trade selling price, converted to GBP
    format: {type: currency, currency_code: GBP}
  - name: Net Sales GBP
    expr: SUM(source.qty_shipped * source.unit_price_gbp)
    comment: Revenue on shipped units at trade selling price, GBP
    synonyms: [revenue, sales, turnover]
    format: {type: currency, currency_code: GBP}
  - name: Lost Sales GBP
    expr: SUM(source.qty_short * source.unit_price_gbp)
    comment: Revenue lost to unfilled demand (units lost x selling price)
    synonyms: [lost revenue, missed sales]
    format: {type: currency, currency_code: GBP}
  - name: Lost Sales Pct
    expr: SUM(source.qty_short * source.unit_price_gbp) / NULLIF(SUM(source.qty_ordered * source.unit_price_gbp), 0)
    format: {type: percentage}
  - name: COGS GBP
    expr: SUM(source.qty_shipped * j_product.unit_cost_gbp)
    comment: Cost of goods sold at current standard unit cost
    synonyms: [cost of sales]
    format: {type: currency, currency_code: GBP}
  - name: Gross Margin GBP
    expr: MEASURE(`Net Sales GBP`) - MEASURE(`COGS GBP`)
    synonyms: [gross profit, GM]
    format: {type: currency, currency_code: GBP}
  - name: Gross Margin Pct
    expr: (MEASURE(`Net Sales GBP`) - MEASURE(`COGS GBP`)) / NULLIF(MEASURE(`Net Sales GBP`), 0)
    synonyms: [GM %, margin rate]
    format: {type: percentage}
  - name: Average Selling Price GBP
    expr: MEASURE(`Net Sales GBP`) / NULLIF(SUM(source.qty_shipped), 0)
    synonyms: [ASP]
    format: {type: currency, currency_code: GBP}
  - name: Average Order Value GBP
    expr: MEASURE(`Net Sales GBP`) / NULLIF(COUNT(DISTINCT source.order_id), 0)
    synonyms: [AOV]
    format: {type: currency, currency_code: GBP}
  - name: Unit Fill Rate
    expr: SUM(source.qty_shipped) / NULLIF(SUM(source.qty_ordered), 0)
    synonyms: [fill rate, service level]
    format: {type: percentage}
  - name: Line Fill Rate
    expr: AVG(CASE WHEN source.qty_shipped >= source.qty_ordered THEN 1.0 ELSE 0.0 END)
    comment: Share of order lines shipped in full
    format: {type: percentage}
  - name: OTIF Rate
    expr: AVG(CASE WHEN source.qty_shipped >= source.qty_ordered
                    AND source.actual_delivery_date <= source.promised_delivery_date THEN 1.0 ELSE 0.0 END)
    comment: Order lines delivered on time and in full
    synonyms: [OTIF, on time in full]
    format: {type: percentage}
  - name: On-Time Delivery Rate
    expr: AVG(CASE WHEN source.actual_delivery_date IS NULL THEN NULL
                   WHEN source.actual_delivery_date <= source.promised_delivery_date THEN 1.0 ELSE 0.0 END)
    comment: Share of shipped lines delivered by the promised date
    format: {type: percentage}
  - name: Avg Days Order to Ship
    expr: AVG(DATEDIFF(source.ship_date, source.order_date))
  - name: Weekly Burn Rate Units
    expr: SUM(source.qty_shipped) / NULLIF(COUNT(DISTINCT DATE_TRUNC('WEEK', source.order_date)), 0)
    comment: Average units shipped (stock consumed) per week over the selected period
    synonyms: [burn rate, weekly consumption, run rate]
  - name: Weekly Net Sales Run Rate GBP
    expr: MEASURE(`Net Sales GBP`) / NULLIF(COUNT(DISTINCT DATE_TRUNC('WEEK', source.order_date)), 0)
    format: {type: currency, currency_code: GBP}
  - name: Pre-order Unit Share
    expr: SUM(CASE WHEN source.is_preorder THEN source.qty_ordered ELSE 0 END) / NULLIF(SUM(source.qty_ordered), 0)
    format: {type: percentage}
  - name: Active SKUs
    expr: COUNT(DISTINCT source.sku)
"""
    return metric_view(f"{c}.gold_semantic.sales_performance",
                       "Sales, gross margin, lost sales and service performance at order-line grain (GBP)",
                       source, joins(c, "abc", "customer"), dims, measures)


def inventory_health(c):
    source = f"""
SELECT *, snapshot_date = MAX(snapshot_date) OVER () AS is_latest_snapshot
FROM {c}.gold.inventory_burn_daily"""
    dims = time_dims("source.snapshot_date", "Snapshot") + DC_DIMS + PRODUCT_DIMS + ABC_DIMS + """
  - name: Is Latest Snapshot
    expr: source.is_latest_snapshot
    comment: Filter to true for current stock position
  - name: Weeks of Supply Band
    expr: CASE WHEN source.qty_on_hand <= 0 THEN '0 - out of stock'
               WHEN source.burn_rate_weekly <= 0 THEN 'No recent demand'
               WHEN source.qty_on_hand / source.burn_rate_weekly < 2 THEN '< 2 weeks'
               WHEN source.qty_on_hand / source.burn_rate_weekly < 8 THEN '2-8 weeks'
               WHEN source.qty_on_hand / source.burn_rate_weekly < 17 THEN '8-17 weeks'
               ELSE '17+ weeks (excess)' END
"""
    measures = """
  - name: Snapshot Days
    expr: COUNT(DISTINCT source.snapshot_date)
  - name: SKU DC Lines
    expr: COUNT(DISTINCT CONCAT(source.sku, source.dc_id))
  - name: Avg On Hand Units
    expr: SUM(source.qty_on_hand) / NULLIF(COUNT(DISTINCT source.snapshot_date), 0)
    comment: Average daily stock on hand; equals on-hand units when filtered to one snapshot date
    synonyms: [stock on hand, SOH, inventory units]
  - name: Avg On Hand Value GBP
    expr: SUM(source.on_hand_value_gbp) / NULLIF(COUNT(DISTINCT source.snapshot_date), 0)
    comment: Average daily inventory value at standard cost
    synonyms: [inventory value, stock value]
    format: {type: currency, currency_code: GBP}
  - name: Weekly Burn Rate Units
    expr: SUM(source.burn_rate_weekly) / NULLIF(COUNT(DISTINCT source.snapshot_date), 0)
    comment: Units consumed per week (trailing 4-week average of shipments)
    synonyms: [burn rate, weekly consumption, depletion rate]
  - name: Weeks of Supply
    expr: SUM(source.qty_on_hand) / NULLIF(SUM(source.burn_rate_weekly), 0)
    comment: Stock on hand divided by weekly burn rate
    synonyms: [WOS, weeks of cover, cover]
  - name: Stockout SKU Day Rate
    expr: AVG(CASE WHEN source.qty_on_hand <= 0 THEN 1.0 ELSE 0.0 END)
    comment: Share of SKU x DC x days with zero stock
    synonyms: [out of stock rate, OOS rate]
    format: {type: percentage}
  - name: Inventory Turns Annualised
    expr: SUM(source.cogs_gbp) * 365 / NULLIF(SUM(source.on_hand_value_gbp), 0)
    synonyms: [stock turns, turns]
  - name: Days Inventory Outstanding
    expr: SUM(source.on_hand_value_gbp) / NULLIF(SUM(source.cogs_gbp), 0)
    synonyms: [DIO, days of inventory]
  - name: Excess Stock Value GBP
    expr: SUM(CASE WHEN source.burn_rate_weekly > 0 AND source.qty_on_hand > 17 * source.burn_rate_weekly
                   THEN (source.qty_on_hand - 17 * source.burn_rate_weekly) * source.unit_cost_gbp
                   WHEN source.burn_rate_weekly <= 0 THEN source.on_hand_value_gbp ELSE 0 END)
          / NULLIF(COUNT(DISTINCT source.snapshot_date), 0)
    comment: Stock value above 17 weeks (~120 days) of cover, plus all stock with no demand in the last 4 weeks
    synonyms: [overstock, excess inventory]
    format: {type: currency, currency_code: GBP}
  - name: COGS GBP
    expr: SUM(source.cogs_gbp)
    format: {type: currency, currency_code: GBP}
"""
    return metric_view(f"{c}.gold_semantic.inventory_health",
                       "Stock, weekly burn rate, weeks of supply, turns and excess per SKU x DC x day",
                       source, joins(c, "abc"), dims, measures)


def stockout_risk(c):
    # P(lead-time demand > inventory position) with lead-time demand ~ Normal(d*LT, sqrt(LT*sd_d^2 + d^2*sd_LT^2)).
    # Phi(z) uses the logistic approximation 1 / (1 + exp(-(0.07056 z^3 + 1.5976 z))), max error ~1.4e-4.
    # Expected shortage = sigma * (phi(z) - z * (1 - Phi(z))), the standard normal loss function.
    source = f"""
WITH asp AS (
  SELECT sku, dc_id, revenue_365d_gbp / NULLIF(units_365d, 0) AS asp_gbp FROM {c}.gold.abc_xyz_classification
),
base AS (
  SELECT r.*, COALESCE(a.asp_gbp, r.unit_cost_gbp * 2) AS asp_gbp,
         r.forecast_daily_demand * r.lead_time_days AS lt_demand_mean,
         SQRT(r.lead_time_days * POW(r.demand_sd_daily, 2)
              + POW(r.forecast_daily_demand, 2) * POW(r.lead_time_sd_days, 2)) AS lt_demand_sd
  FROM {c}.gold.reorder_recommendations r LEFT JOIN asp a ON a.sku = r.sku AND a.dc_id = r.dc_id
),
z AS (
  SELECT *, LEAST(GREATEST((inventory_position - lt_demand_mean) / NULLIF(lt_demand_sd, 0), -8), 8) AS z FROM base
),
p AS (
  SELECT *, 1 / (1 + EXP(-(0.07056 * POW(z, 3) + 1.5976 * z))) AS phi_cdf,
         EXP(-POW(z, 2) / 2) / SQRT(2 * PI()) AS phi_pdf FROM z
)
SELECT sku, dc_id, as_of_date, priority, abc_class, xyz_class, supplier_id, qty_on_hand, qty_open_po,
       inventory_position, forecast_daily_demand, lead_time_days, safety_stock, reorder_point, recommended_qty,
       projected_stockout_date, unit_cost_gbp, asp_gbp, lt_demand_mean, lt_demand_sd,
       CASE WHEN lt_demand_sd IS NULL OR lt_demand_sd = 0
            THEN CASE WHEN lt_demand_mean > inventory_position THEN 1.0 ELSE 0.0 END
            ELSE 1 - phi_cdf END AS stockout_probability,
       CASE WHEN lt_demand_sd IS NULL OR lt_demand_sd = 0 THEN GREATEST(lt_demand_mean - inventory_position, 0)
            ELSE lt_demand_sd * (phi_pdf - z * (1 - phi_cdf)) END AS expected_short_units
FROM p"""
    dims = DC_DIMS + PRODUCT_DIMS + """
  - name: As Of Date
    expr: source.as_of_date
  - name: Priority
    expr: source.priority
    comment: Reorder priority from the replenishment model (Critical > High > Medium > Low)
  - name: ABC Class
    expr: source.abc_class
  - name: XYZ Class
    expr: source.xyz_class
  - name: Supplier
    expr: j_supplier.supplier_name
  - name: Stockout Risk Band
    expr: CASE WHEN source.stockout_probability >= 0.75 THEN '1 Very high (75%+)'
               WHEN source.stockout_probability >= 0.5 THEN '2 High (50-75%)'
               WHEN source.stockout_probability >= 0.2 THEN '3 Medium (20-50%)'
               ELSE '4 Low (<20%)' END
    synonyms: [risk band, risk level]
  - name: Projected Stockout Week
    expr: DATE_TRUNC('WEEK', source.projected_stockout_date)
    comment: Week on-hand stock runs out on the forecast if no inbound arrives
"""
    measures = """
  - name: SKU DC Lines
    expr: COUNT(1)
  - name: Avg Stockout Probability
    expr: AVG(source.stockout_probability)
    comment: Mean probability that demand over the replenishment lead time exceeds inventory position (on hand + on order), i.e. the risk if no further order is placed now
    synonyms: [stockout risk, chance of stockout, probability of stockout]
    format: {type: percentage}
  - name: Demand Weighted Stockout Probability
    expr: SUM(source.stockout_probability * source.lt_demand_mean) / NULLIF(SUM(source.lt_demand_mean), 0)
    format: {type: percentage}
  - name: Lines At High Risk
    expr: SUM(CASE WHEN source.stockout_probability >= 0.5 THEN 1 ELSE 0 END)
    comment: SKU x DC lines with at least a 50% chance of stocking out within lead time
  - name: Expected Lost Units
    expr: SUM(source.expected_short_units)
    comment: Expected units of demand not met within the lead time if no further order is placed now
  - name: Expected Lost Sales GBP
    expr: SUM(source.expected_short_units * source.asp_gbp)
    comment: Expected units short within lead time (no further order) x trailing-year average selling price; the value of acting on the reorder recommendation
    synonyms: [lost sales at risk, revenue at risk, expected lost revenue]
    format: {type: currency, currency_code: GBP}
  - name: Lead Time Demand Value GBP
    expr: SUM(source.lt_demand_mean * source.asp_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Forward Weeks of Supply
    expr: SUM(source.inventory_position) / NULLIF(SUM(source.forecast_daily_demand) * 7, 0)
    comment: Inventory position divided by forecast weekly demand
    synonyms: [forward cover, projected WOS]
  - name: Recommended Order Value GBP
    expr: SUM(source.recommended_qty * source.unit_cost_gbp)
    format: {type: currency, currency_code: GBP}
"""
    return metric_view(f"{c}.gold_semantic.stockout_risk",
                       "Forward stockout risk per SKU x DC if no further order is placed: probability of stocking out within lead time and expected lost sales",
                       source, joins(c, "supplier"), dims, measures)


def forecast_accuracy(c):
    source = f"""
WITH asp AS (
  SELECT sku, dc_id, revenue_365d_gbp / NULLIF(units_365d, 0) AS asp_gbp FROM {c}.gold.abc_xyz_classification
),
f AS (
  SELECT 'Backtest' AS record_type, sku, dc_id, forecast_origin, forecast_date, horizon_days,
         actual_units, forecast_units, forecast_p90, naive_units
  FROM {c}.gold.forecast_backtest
  UNION ALL
  SELECT 'Forward', f.sku, f.dc_id, f.forecast_origin, f.forecast_date, f.horizon_days,
         d.units_ordered, f.forecast_units, f.forecast_p90, NULL
  FROM {c}.gold.demand_forecast f
  LEFT JOIN {c}.gold.daily_demand_sku_dc d
    ON d.sku = f.sku AND d.dc_id = f.dc_id AND d.order_date = f.forecast_date
)
SELECT f.*, a.asp_gbp FROM f LEFT JOIN asp a ON a.sku = f.sku AND a.dc_id = f.dc_id"""
    dims = time_dims("source.forecast_date", "Target") + DC_DIMS + PRODUCT_DIMS + ABC_DIMS + """
  - name: Record Type
    expr: source.record_type
    comment: Backtest = held-out history with actuals; Forward = live forecast (actuals fill in as days pass)
  - name: Forecast Origin
    expr: source.forecast_origin
  - name: Horizon Bucket
    expr: CASE WHEN source.horizon_days <= 7 THEN '01-07 days' WHEN source.horizon_days <= 14 THEN '08-14 days'
               WHEN source.horizon_days <= 28 THEN '15-28 days' WHEN source.horizon_days <= 56 THEN '29-56 days'
               ELSE '57-90 days' END
"""
    measures = """
  - name: Actual Units
    expr: SUM(source.actual_units)
    synonyms: [actuals, actual demand]
  - name: Forecast Units
    expr: SUM(source.forecast_units)
    synonyms: [projected units, projection, forecast]
  - name: Forecast P90 Units
    expr: SUM(source.forecast_p90)
  - name: Forecast Units With Actuals
    expr: SUM(CASE WHEN source.actual_units IS NOT NULL THEN source.forecast_units END)
    comment: Forecast restricted to days that already have actuals, for like-for-like comparison
  - name: Actual vs Forecast Units
    expr: SUM(source.actual_units) - SUM(CASE WHEN source.actual_units IS NOT NULL THEN source.forecast_units END)
    synonyms: [variance, forecast variance]
  - name: WAPE
    expr: SUM(ABS(source.actual_units - source.forecast_units)) / NULLIF(SUM(source.actual_units), 0)
    comment: Weighted absolute percentage error at daily SKU x DC grain
    format: {type: percentage}
  - name: Forecast Accuracy
    expr: 1 - SUM(ABS(source.actual_units - source.forecast_units)) / NULLIF(SUM(source.actual_units), 0)
    synonyms: [accuracy, 1 - WAPE]
    format: {type: percentage}
  - name: Naive WAPE
    expr: SUM(ABS(source.actual_units - source.naive_units)) / NULLIF(SUM(CASE WHEN source.naive_units IS NOT NULL THEN source.actual_units END), 0)
    comment: WAPE of the trailing 28-day mean baseline (backtest only)
    format: {type: percentage}
  - name: Forecast Bias
    expr: SUM(CASE WHEN source.actual_units IS NOT NULL THEN source.forecast_units END) / NULLIF(SUM(source.actual_units), 0) - 1
    comment: Positive = over-forecasting
    format: {type: percentage}
  - name: P90 Coverage
    expr: AVG(CASE WHEN source.actual_units IS NULL THEN NULL WHEN source.actual_units <= source.forecast_p90 THEN 1.0 ELSE 0.0 END)
    comment: Share of days where actual demand was at or below the P90 forecast (target ~90%)
    format: {type: percentage}
  - name: Actual Demand Value GBP
    expr: SUM(source.actual_units * source.asp_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Forecast Demand Value GBP
    expr: SUM(source.forecast_units * source.asp_gbp)
    synonyms: [projected revenue, forecast revenue]
    format: {type: currency, currency_code: GBP}
"""
    return metric_view(f"{c}.gold_semantic.forecast_accuracy",
                       "Actual vs projected demand: backtest and forward forecasts with WAPE, bias and P90 coverage",
                       source, joins(c, "abc"), dims, measures)


def supplier_performance(c):
    source = f"""
SELECT po.po_id, po.supplier_id, po.dc_id, po.sku, po.po_type, po.qty_ordered, po.unit_cost_gbp, po.order_date,
       po.promised_date, COALESCE(r.qty_received, 0) AS qty_received, r.first_receipt_date, r.final_receipt_date,
       DATEDIFF(r.final_receipt_date, po.order_date) AS lead_time_days,
       GREATEST(po.qty_ordered - COALESCE(r.qty_received, 0), 0) AS qty_open
FROM {c}.silver.fct_purchase_order po
LEFT JOIN (SELECT po_id, SUM(qty_received) AS qty_received, MIN(receipt_date) AS first_receipt_date,
                  MAX(receipt_date) AS final_receipt_date
           FROM {c}.silver.fct_po_receipt GROUP BY po_id) r ON r.po_id = po.po_id"""
    dims = time_dims("source.order_date", "PO") + DC_DIMS + PRODUCT_DIMS + """
  - name: Supplier
    expr: j_supplier.supplier_name
    synonyms: [vendor]
  - name: PO Type
    expr: source.po_type
"""
    measures = """
  - name: Purchase Orders
    expr: COUNT(1)
  - name: PO Units Ordered
    expr: SUM(source.qty_ordered)
  - name: PO Units Received
    expr: SUM(source.qty_received)
  - name: PO Value GBP
    expr: SUM(source.qty_ordered * source.unit_cost_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Open PO Units
    expr: SUM(source.qty_open)
    synonyms: [on order, inbound units]
  - name: Open PO Value GBP
    expr: SUM(source.qty_open * source.unit_cost_gbp)
    format: {type: currency, currency_code: GBP}
  - name: On-Time Receipt Rate
    expr: AVG(CASE WHEN source.final_receipt_date IS NULL THEN NULL
                   WHEN source.final_receipt_date <= source.promised_date THEN 1.0 ELSE 0.0 END)
    synonyms: [supplier on time, OTD]
    format: {type: percentage}
  - name: In-Full Receipt Rate
    expr: AVG(CASE WHEN source.final_receipt_date IS NULL THEN NULL
                   WHEN source.qty_received >= source.qty_ordered THEN 1.0 ELSE 0.0 END)
    format: {type: percentage}
  - name: Supplier OTIF Rate
    expr: AVG(CASE WHEN source.final_receipt_date IS NULL THEN NULL
                   WHEN source.qty_received >= source.qty_ordered AND source.final_receipt_date <= source.promised_date
                   THEN 1.0 ELSE 0.0 END)
    format: {type: percentage}
  - name: Avg Lead Time Days
    expr: AVG(source.lead_time_days)
    synonyms: [lead time]
  - name: P90 Lead Time Days
    expr: PERCENTILE_APPROX(source.lead_time_days, 0.9)
  - name: Avg Quoted Lead Time Days
    expr: AVG(j_supplier.quoted_lead_time_days)
  - name: Lead Time Variance vs Quoted Days
    expr: AVG(source.lead_time_days - j_supplier.quoted_lead_time_days)
    comment: Positive = suppliers deliver slower than quoted
"""
    return metric_view(f"{c}.gold_semantic.supplier_performance",
                       "Supplier delivery performance at purchase-order grain: on-time, in-full, lead time vs quoted",
                       source, joins(c, "supplier"), dims, measures)


MOVE_DIMS = """
  - name: Origin DC
    expr: j_origin_dc.dc_name
    synonyms: [from DC, ship from, source DC]
  - name: Destination DC
    expr: j_dest_dc.dc_name
    synonyms: [to DC, ship to, target DC]
  - name: Lane
    expr: CONCAT(source.origin_dc_id, ' > ', source.dest_dc_id)
  - name: Mode
    expr: source.mode
    comment: Road, Sea, Air or Courier
    synonyms: [transport mode, freight mode]
"""


def dim_transfer_lane(c):
    return f"""CREATE OR REPLACE VIEW {c}.gold_semantic.dim_transfer_lane
COMMENT 'Current inter-DC freight rate card per lane x mode with DC names and customs territories (simulated rates)'
AS SELECT l.lane_id, l.rate_card_version, l.origin_dc_id, o.dc_name AS origin_dc_name,
       CASE o.country WHEN 'NL' THEN 'EU' ELSE o.country END AS origin_territory,
       l.dest_dc_id, d.dc_name AS dest_dc_name, CASE d.country WHEN 'NL' THEN 'EU' ELSE d.country END AS dest_territory,
       l.mode, l.transit_days_mean, l.transit_days_sd, l.cost_per_kg_gbp, l.fixed_cost_per_move_gbp, l.min_charge_gbp,
       l.handling_out_per_unit_gbp, l.handling_in_per_unit_gbp, l.customs_fee_per_move_gbp, l.insurance_pct_of_value,
       l.co2_kg_per_kg, l.valid_from
FROM {c}.silver.dim_transfer_lane l
JOIN {c}.silver.dim_dc o ON o.dc_id = l.origin_dc_id
JOIN {c}.silver.dim_dc d ON d.dc_id = l.dest_dc_id
WHERE l.valid_to >= DATE'2099-01-01'"""


def dim_tariff(c):
    return f"""CREATE OR REPLACE VIEW {c}.gold_semantic.dim_tariff
COMMENT 'Tariff dimension: duty on UK-origin goods by destination territory x shipped-from territory x HS heading x scenario, all effective-dated versions (simulated, illustrative rates)'
AS SELECT t.*, t.effective_to >= DATE'2099-01-01' AS is_current,
       h.categories AS game_systems
FROM {c}.silver.dim_tariff t
LEFT JOIN (SELECT hs_code, ARRAY_JOIN(COLLECT_LIST(category), ', ') AS categories
           FROM {c}.silver.dim_hs_classification GROUP BY hs_code) h ON h.hs_code = t.hs_code"""


def stock_move_costs(c):
    source = f"SELECT * FROM {c}.gold.stock_move_cost_matrix"
    dims = MOVE_DIMS + PRODUCT_DIMS + """
  - name: Tariff Scenario
    expr: source.scenario
    comment: Baseline, US additional 25%, US tariff removed, UK-EU preference lapses
    synonyms: [scenario, what if]
  - name: Origin Territory
    expr: source.origin_territory
  - name: Destination Territory
    expr: source.dest_territory
  - name: HS Code
    expr: source.hs_code
    synonyms: [tariff code, commodity code]
  - name: Duty Basis
    expr: source.duty_basis
  - name: Dest Duty Rate
    expr: source.dest_duty_rate
  - name: Transit Days
    expr: source.transit_days_mean
"""
    measures = """
  - name: Move Options
    expr: COUNT(1)
  - name: Avg Variable Cost Per Unit GBP
    expr: AVG(source.variable_cost_per_unit_gbp)
    comment: Freight + handling + insurance + net duty per unit moved (excludes fixed cost per move)
    format: {type: currency, currency_code: GBP}
  - name: Avg Freight Per Unit GBP
    expr: AVG(source.freight_per_unit_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Avg Handling Per Unit GBP
    expr: AVG(source.handling_per_unit_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Avg Destination Duty Per Unit GBP
    expr: AVG(source.dest_duty_per_unit_gbp)
    synonyms: [tariff per unit, duty per unit]
    format: {type: currency, currency_code: GBP}
  - name: Avg Drawback Per Unit GBP
    expr: AVG(source.drawback_per_unit_gbp)
    comment: Duty already paid entering the origin that is recovered on re-export (US drawback 99%)
    format: {type: currency, currency_code: GBP}
  - name: Avg Net Duty Per Unit GBP
    expr: AVG(source.net_duty_per_unit_gbp)
    synonyms: [net tariff impact]
    format: {type: currency, currency_code: GBP}
  - name: Effective Net Duty Rate
    expr: SUM(source.net_duty_per_unit_gbp) / NULLIF(SUM(source.unit_cost_gbp), 0)
    comment: Net duty as a share of goods value (customs value = standard cost)
    synonyms: [tariff rate, effective tariff]
    format: {type: percentage}
  - name: Avg Fixed Cost Per Move GBP
    expr: AVG(source.fixed_cost_per_move_total_gbp)
    comment: Fixed freight charge + customs brokerage per move
    format: {type: currency, currency_code: GBP}
  - name: Avg Cost Per Unit Ref Move GBP
    expr: AVG(source.cost_per_unit_ref_move_gbp)
    comment: All-in cost per unit for a typical move size by mode (Courier 3, Air 15, Road 60, Sea 150 cases)
    synonyms: [landed cost per unit, move cost per unit]
    format: {type: currency, currency_code: GBP}
  - name: Avg Landed Cost Uplift Pct
    expr: AVG(source.landed_cost_uplift_pct_ref_move)
    comment: Move cost per unit (typical move size) as a share of unit cost
    format: {type: percentage}
  - name: Avg Transit Days
    expr: AVG(source.transit_days_mean)
  - name: Avg CO2 Kg Per Unit
    expr: AVG(source.co2_kg_per_unit)
"""
    return metric_view(f"{c}.gold_semantic.stock_move_costs",
                       "What-if cost to move stock between DCs per SKU, lane, mode and tariff scenario: freight, handling, duty, drawback, transit",
                       source, joins(c, "origin_dc", "dest_dc", base_joins=("product",)), dims, measures)


def logistics_spend(c):
    source = f"SELECT * FROM {c}.silver.fct_stock_transfer"
    dims = time_dims("source.ship_date", "Ship") + MOVE_DIMS + PRODUCT_DIMS + """
  - name: Transfer Reason
    expr: source.reason
  - name: Rate Card Version
    expr: source.rate_card_version
"""
    measures = """
  - name: Transfers
    expr: COUNT(1)
  - name: Units Moved
    expr: SUM(source.units)
  - name: Weight Kg
    expr: SUM(source.weight_kg)
  - name: Freight Spend GBP
    expr: SUM(source.actual_freight_gbp)
    synonyms: [freight cost, shipping cost]
    format: {type: currency, currency_code: GBP}
  - name: Quoted Freight GBP
    expr: SUM(source.quoted_freight_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Freight Variance vs Quote Pct
    expr: SUM(source.actual_freight_gbp) / NULLIF(SUM(source.quoted_freight_gbp), 0) - 1
    comment: Accessorials and surcharges above the rate card
    format: {type: percentage}
  - name: Handling Cost GBP
    expr: SUM(source.handling_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Customs Fees GBP
    expr: SUM(source.customs_fee_gbp)
    format: {type: currency, currency_code: GBP}
  - name: Duty Paid GBP
    expr: SUM(source.duty_paid_gbp)
    synonyms: [tariffs paid, import duty]
    format: {type: currency, currency_code: GBP}
  - name: Total Logistics Cost GBP
    expr: SUM(COALESCE(source.actual_freight_gbp, 0) + COALESCE(source.handling_gbp, 0)
              + COALESCE(source.customs_fee_gbp, 0) + COALESCE(source.insurance_gbp, 0)
              + COALESCE(source.duty_paid_gbp, 0))
    synonyms: [transfer cost, total move cost]
    format: {type: currency, currency_code: GBP}
  - name: Logistics Cost Per Unit GBP
    expr: MEASURE(`Total Logistics Cost GBP`) / NULLIF(SUM(source.units), 0)
    format: {type: currency, currency_code: GBP}
  - name: Freight Cost Per Kg GBP
    expr: SUM(source.actual_freight_gbp) / NULLIF(SUM(source.weight_kg), 0)
    format: {type: currency, currency_code: GBP}
  - name: Logistics Cost Pct of Goods Value
    expr: MEASURE(`Total Logistics Cost GBP`) / NULLIF(SUM(source.units * j_product.unit_cost_gbp), 0)
    format: {type: percentage}
  - name: On-Time Transfer Rate
    expr: AVG(CASE WHEN source.delivered_date <= source.promised_date THEN 1.0 ELSE 0.0 END)
    format: {type: percentage}
  - name: Avg Transit Days
    expr: AVG(source.actual_transit_days)
"""
    return metric_view(f"{c}.gold_semantic.logistics_spend",
                       "Historical inter-DC stock transfer costs: freight vs quote, handling, customs, duty paid, cost per unit, transit performance",
                       source, joins(c, "origin_dc", "dest_dc", base_joins=("product",)), dims, measures)


def statements(c):
    return {
        "schema": f"CREATE SCHEMA IF NOT EXISTS {c}.gold_semantic",
        "dim_product": dim_product(c),
        "sales_performance": sales_performance(c),
        "inventory_health": inventory_health(c),
        "stockout_risk": stockout_risk(c),
        "forecast_accuracy": forecast_accuracy(c),
        "supplier_performance": supplier_performance(c),
        "dim_transfer_lane": dim_transfer_lane(c),
        "dim_tariff": dim_tariff(c),
        "stock_move_costs": stock_move_costs(c),
        "logistics_spend": logistics_spend(c),
    }


SMOKE_TESTS = {
    "sales_by_game_system": """
        SELECT `Game System`, MEASURE(`Net Sales GBP`) AS net_sales_gbp, MEASURE(`Gross Margin Pct`) AS gm_pct,
               MEASURE(`Lost Sales GBP`) AS lost_sales_gbp, MEASURE(`Unit Fill Rate`) AS fill_rate,
               MEASURE(`Weekly Burn Rate Units`) AS weekly_burn_units
        FROM {c}.gold_semantic.sales_performance WHERE `Order Date` >= '2025-11-01'
        GROUP BY ALL ORDER BY net_sales_gbp DESC""",
    "sales_by_faction_40k": """
        SELECT `Faction Abbrev`, `Grand Alliance`, MEASURE(`Net Sales GBP`) AS net_sales_gbp,
               MEASURE(`Gross Margin GBP`) AS gross_margin_gbp, MEASURE(`OTIF Rate`) AS otif
        FROM {c}.gold_semantic.sales_performance
        WHERE `Game System` = 'Warhammer 40,000' AND `Order Date` >= '2025-11-01'
        GROUP BY ALL ORDER BY net_sales_gbp DESC""",
    "inventory_latest_by_dc": """
        SELECT DC, MEASURE(`Avg On Hand Value GBP`) AS on_hand_value_gbp, MEASURE(`Weekly Burn Rate Units`) AS weekly_burn,
               MEASURE(`Weeks of Supply`) AS wos, MEASURE(`Excess Stock Value GBP`) AS excess_gbp,
               MEASURE(`Stockout SKU Day Rate`) AS oos_rate
        FROM {c}.gold_semantic.inventory_health WHERE `Is Latest Snapshot` GROUP BY ALL ORDER BY DC""",
    "inventory_turns_trailing_year": """
        SELECT `Game System`, MEASURE(`Inventory Turns Annualised`) AS turns, MEASURE(`Days Inventory Outstanding`) AS dio,
               MEASURE(`Weeks of Supply`) AS avg_wos
        FROM {c}.gold_semantic.inventory_health WHERE `Snapshot Date` >= '2025-11-01' GROUP BY ALL ORDER BY turns DESC""",
    "stockout_risk_by_band": """
        SELECT `Stockout Risk Band`, MEASURE(`SKU DC Lines`) AS lines, MEASURE(`Avg Stockout Probability`) AS avg_prob,
               MEASURE(`Expected Lost Units`) AS exp_lost_units, MEASURE(`Expected Lost Sales GBP`) AS exp_lost_sales_gbp
        FROM {c}.gold_semantic.stockout_risk GROUP BY ALL ORDER BY 1""",
    "stockout_risk_by_dc": """
        SELECT DC, MEASURE(`Lines At High Risk`) AS high_risk_lines, MEASURE(`Expected Lost Sales GBP`) AS exp_lost_sales_gbp,
               MEASURE(`Forward Weeks of Supply`) AS fwd_wos
        FROM {c}.gold_semantic.stockout_risk GROUP BY ALL ORDER BY exp_lost_sales_gbp DESC""",
    "forecast_actual_vs_projected_weekly": """
        SELECT `Target Week`, MEASURE(`Actual Units`) AS actual, MEASURE(`Forecast Units`) AS forecast,
               MEASURE(`WAPE`) AS wape, MEASURE(`Forecast Bias`) AS bias, MEASURE(`P90 Coverage`) AS p90_cov
        FROM {c}.gold_semantic.forecast_accuracy WHERE `Record Type` = 'Backtest' GROUP BY ALL ORDER BY 1""",
    "forecast_accuracy_by_horizon": """
        SELECT `Horizon Bucket`, MEASURE(`WAPE`) AS wape, MEASURE(`Naive WAPE`) AS naive_wape,
               MEASURE(`Forecast Accuracy`) AS accuracy
        FROM {c}.gold_semantic.forecast_accuracy WHERE `Record Type` = 'Backtest' GROUP BY ALL ORDER BY 1""",
    "supplier_scorecard": """
        SELECT Supplier, MEASURE(`Purchase Orders`) AS pos, MEASURE(`On-Time Receipt Rate`) AS on_time,
               MEASURE(`Supplier OTIF Rate`) AS otif, MEASURE(`Avg Lead Time Days`) AS lead_time,
               MEASURE(`Lead Time Variance vs Quoted Days`) AS lt_vs_quoted, MEASURE(`Open PO Value GBP`) AS open_po_gbp
        FROM {c}.gold_semantic.supplier_performance GROUP BY ALL ORDER BY on_time""",
    "move_cost_by_lane_mode_baseline": """
        SELECT Lane, Mode, MEASURE(`Avg Transit Days`) AS transit_days,
               MEASURE(`Avg Freight Per Unit GBP`) AS freight_unit, MEASURE(`Avg Net Duty Per Unit GBP`) AS net_duty_unit,
               MEASURE(`Avg Cost Per Unit Ref Move GBP`) AS cost_unit_ref_move,
               MEASURE(`Avg Landed Cost Uplift Pct`) AS uplift_pct
        FROM {c}.gold_semantic.stock_move_costs WHERE `Tariff Scenario` = 'Baseline'
        GROUP BY ALL ORDER BY Lane, cost_unit_ref_move""",
    "tariff_scenarios_into_memphis": """
        SELECT `Tariff Scenario`, `Origin DC`, MEASURE(`Effective Net Duty Rate`) AS net_duty_rate,
               MEASURE(`Avg Net Duty Per Unit GBP`) AS net_duty_unit
        FROM {c}.gold_semantic.stock_move_costs
        WHERE `Destination DC` = 'Memphis Distribution Centre' AND Mode = 'Sea' AND `Game System` = 'Warhammer 40,000'
        GROUP BY ALL ORDER BY 1, 2""",
    "logistics_spend_by_lane": """
        SELECT Lane, MEASURE(`Transfers`) AS transfers, MEASURE(`Units Moved`) AS units,
               MEASURE(`Total Logistics Cost GBP`) AS total_cost, MEASURE(`Duty Paid GBP`) AS duty_paid,
               MEASURE(`Logistics Cost Per Unit GBP`) AS cost_per_unit,
               MEASURE(`Freight Variance vs Quote Pct`) AS freight_vs_quote, MEASURE(`On-Time Transfer Rate`) AS on_time
        FROM {c}.gold_semantic.logistics_spend GROUP BY ALL ORDER BY total_cost DESC""",
    "speculative_move_admech_sydney_to_nottingham": """
        WITH excess AS (
          SELECT SKU, Product, MEASURE(`Avg On Hand Units`) AS syd_on_hand, MEASURE(`Weekly Burn Rate Units`) AS syd_burn
          FROM {c}.gold_semantic.inventory_health
          WHERE `Is Latest Snapshot` AND DC = 'Sydney Distribution Centre' AND `Faction Abbrev` = 'AdMech' GROUP BY ALL),
        need AS (
          SELECT SKU, MEASURE(`Avg Stockout Probability`) AS not_stockout_prob,
                 MEASURE(`Expected Lost Sales GBP`) AS not_exp_lost_sales
          FROM {c}.gold_semantic.stockout_risk
          WHERE DC = 'Nottingham Distribution Centre' AND `Faction Abbrev` = 'AdMech' GROUP BY ALL),
        cost AS (
          SELECT SKU, Mode, MEASURE(`Avg Variable Cost Per Unit GBP`) AS var_cost_unit,
                 MEASURE(`Avg Fixed Cost Per Move GBP`) AS fixed_cost, MEASURE(`Avg Transit Days`) AS transit_days
          FROM {c}.gold_semantic.stock_move_costs
          WHERE `Origin DC` = 'Sydney Distribution Centre' AND `Destination DC` = 'Nottingham Distribution Centre'
            AND `Tariff Scenario` = 'Baseline' AND `Faction Abbrev` = 'AdMech' GROUP BY ALL)
        SELECT e.SKU, e.Product, ROUND(e.syd_on_hand / NULLIF(e.syd_burn, 0), 1) AS syd_wos,
               GREATEST(FLOOR(e.syd_on_hand - 8 * e.syd_burn), 0) AS movable_units_above_8_wks,
               ROUND(n.not_stockout_prob, 3) AS not_stockout_prob, ROUND(n.not_exp_lost_sales) AS not_exp_lost_sales_gbp,
               c.Mode, ROUND(c.transit_days) AS transit_days,
               ROUND(c.fixed_cost + GREATEST(FLOOR(e.syd_on_hand - 8 * e.syd_burn), 0) * c.var_cost_unit) AS move_cost_gbp
        FROM excess e JOIN need n USING (SKU) JOIN cost c USING (SKU)
        WHERE GREATEST(FLOOR(e.syd_on_hand - 8 * e.syd_burn), 0) > 0
        ORDER BY not_exp_lost_sales_gbp DESC, move_cost_gbp""",
}


def main():
    from pyspark.sql import SparkSession

    p = argparse.ArgumentParser()
    p.add_argument("--catalog", default="fe_bar_tinsley_catalog")
    c = p.parse_args().catalog
    spark = SparkSession.builder.getOrCreate()
    for name, ddl in statements(c).items():
        spark.sql(ddl)
        print(f"Created {name}")
    for name, q in SMOKE_TESTS.items():
        print(f"\n== {name}")
        spark.sql(q.format(c=c)).show(30, truncate=False)


if __name__ == "__main__":
    main()
