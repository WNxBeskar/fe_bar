"""Build notebooks/architecture_and_docs.py, a Databricks source-format notebook, from docs/*.md, so the notebook and
the Markdown docs never drift. Cells with Mermaid diagrams become %md-sandbox cells that render them with mermaid.js. The notebook ends with live check
cells (lineage, quarantine, Lakebase sync, model) to run in the workspace.

  python3 scripts/build_docs_notebook.py
"""

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ["architecture", "pipelines", "jobs", "semantic_layer", "lakebase", "hub", "governance", "operations"]
OUT = ROOT / "notebooks" / "architecture_and_docs.py"
SEP = "\n\n# COMMAND ----------\n\n"

INTRO = """# GW supply chain on Databricks: architecture and documentation

Generated from `docs/*.md` by `scripts/build_docs_notebook.py`; edit the Markdown and rebuild. Sections:
""" + "\n".join(f"- {d.replace('_', ' ').title()}" for d in DOCS) + """

The last section has **live checks**: set the `catalog` widget and run them against the workspace."""

LIVE = [
    ("md", "## Live checks\n\nRun these on serverless or a SQL warehouse. They read the same objects the docs describe."),
    ("py", 'dbutils.widgets.text("catalog", "fe_bar_tinsley_catalog")\ncatalog = dbutils.widgets.get("catalog")'),
    ("md", "### Table lineage into silver, gold, gold_semantic and serving (Unity Catalog)"),
    ("py", """display(spark.sql(f\"\"\"
SELECT source_table_full_name, target_table_full_name, collect_set(entity_type) AS via, max(event_time) AS last_seen
FROM system.access.table_lineage
WHERE target_table_catalog = '{catalog}' AND source_table_catalog = '{catalog}'
  AND target_table_schema IN ('silver', 'gold', 'gold_semantic', 'serving')
  AND event_time > current_timestamp() - INTERVAL 7 DAYS
GROUP BY ALL ORDER BY target_table_full_name, source_table_full_name\"\"\"))"""),
    ("md", "### Quarantine: rows held back per feed and rule"),
    ("py", """tables = [r.tableName for r in spark.sql(f"SHOW TABLES IN {catalog}.quarantine").collect()]
display(spark.sql(" UNION ALL ".join(
    f"SELECT '{t}' AS entity, rule, COUNT(*) AS rows FROM {catalog}.quarantine.{t} "
    f"LATERAL VIEW explode(_failed_rules) r AS rule GROUP BY rule" for t in tables) + " ORDER BY entity, rows DESC"))"""),
    ("md", "### Lakebase: serving Delta tables vs their synced Postgres copies (UC online views)"),
    ("py", """rows = []
for t in [r.tableName for r in spark.sql(f"SHOW TABLES IN {catalog}.serving").collect()]:
    delta = spark.table(f"{catalog}.serving.{t}").count()
    try:
        synced = spark.table(f"{catalog}.lakebase.{t}").count()
    except Exception as e:  # the online view needs Lakebase awake; it scales to zero when idle
        synced = None
    rows.append((t, delta, synced, delta == synced))
display(spark.createDataFrame(rows, "table string, delta_rows long, lakebase_rows long, match boolean"))"""),
    ("md", "### Metric views: one governed definition"),
    ("py", """display(spark.sql(f\"\"\"
SELECT `Game System`, MEASURE(`Net Sales GBP`) AS net_sales, MEASURE(`Gross Margin Pct`) AS gm_pct,
       MEASURE(`Lost Sales GBP`) AS lost_sales, MEASURE(`Weekly Burn Rate Units`) AS weekly_burn
FROM {catalog}.gold_semantic.sales_performance GROUP BY ALL ORDER BY net_sales DESC\"\"\"))"""),
    ("md", "### Model registry: the champion demand forecaster"),
    ("py", """from mlflow import MlflowClient
import mlflow
mlflow.set_registry_uri("databricks-uc")
mv = MlflowClient().get_model_version_by_alias(f"{catalog}.ml.demand_forecaster", "champion")
print(f"{catalog}.ml.demand_forecaster v{mv.version} (run {mv.run_id})")"""),
]


def md_cells(text):
    """Split a doc at its ## headings into Markdown cells."""
    parts = re.split(r"\n(?=## )", text.strip())
    return [p.strip() for p in parts if p.strip()]


MERMAID_JS = """<script type="module">
import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
mermaid.initialize({ startOnLoad: false });
await mermaid.run();
</script>"""


def mermaid_html(body):
    """Databricks %md cells don't render ```mermaid fences: use a %md-sandbox cell with <pre class="mermaid"> blocks
    and load Mermaid in the cell (GitHub renders the fences in docs/*.md directly)."""
    body = re.sub(r"```mermaid\n(.*?)```", lambda m: f'<pre class="mermaid">\n{m.group(1)}</pre>', body, flags=re.S)
    return body.rstrip() + "\n\n" + MERMAID_JS


def cell(kind, body):
    if kind == "py":
        return body
    if kind == "md" and "```mermaid" in body:
        kind, body = "md-sandbox", mermaid_html(body)
    prefix = {"md": "%md", "md-sandbox": "%md-sandbox", "sql": "%sql"}[kind]
    lines = [prefix] + body.splitlines()
    return "\n".join("# MAGIC " + line if line else "# MAGIC" for line in lines)


def main():
    cells = [cell("md", INTRO)]
    for d in DOCS:
        text = (ROOT / "docs" / f"{d}.md").read_text()
        # relative links to other docs don't resolve inside a notebook: show the repo path instead
        text = re.sub(r"\[([^\]]+)\]\((?!http|#)([^)]+\.md)\)",
                      lambda m: f"`{os.path.normpath(os.path.join('docs', m.group(2)))}`", text)
        cells += [cell("md", c) for c in md_cells(text)]
    cells += [cell(k, b) for k, b in LIVE]
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("# Databricks notebook source\n" + SEP.join(cells) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(cells)} cells")


if __name__ == "__main__":
    main()
