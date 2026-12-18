# Documentation

| Doc | What it covers |
|---|---|
| [architecture.md](architecture.md) | System context, components and data flow, what the bundle deploys, identity |
| [pipelines.md](pipelines.md) | Lakeflow medallion, the quarantine pattern, silver rules, gold views, **lineage generated from Unity Catalog** |
| [jobs.md](jobs.md) | Every job's task DAG, what each task writes, run order |
| [semantic_layer.md](semantic_layer.md) | `gold_semantic` metric views, Genie space, AI/BI dashboard |
| [lakebase.md](lakebase.md) | Lakebase Autoscaling (scale to zero), Postgres schemas, sync and write-back |
| [hub.md](hub.md) | Supply chain hub: planning engine, recommender rule, human-in-the-loop approval, assistant |
| [governance.md](governance.md) | UC layout and grants, data quality, approval controls, data and secrets |
| [operations.md](operations.md) | Deploy and run, generated artefacts, evidence, cost controls, troubleshooting |
| [../hub/API.md](../hub/API.md) | Hub REST API contract |

The diagrams are Mermaid. GitHub renders them, and so do Databricks notebook Markdown cells: the same docs are in
`notebooks/architecture_and_docs.py`, a Databricks source notebook built by `scripts/build_docs_notebook.py`.
Standalone diagram sources are in `diagrams/`.
