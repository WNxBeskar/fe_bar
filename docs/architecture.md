# Architecture

An end-to-end supply chain planning prototype for an illustrative miniatures and paints distributor with four DCs
(Memphis, Nottingham, Rotterdam, Sydney). The journey runs from synthetic raw files to governed data, ML, operational
serving, natural-language query and two business apps. It is all one Databricks Asset Bundle (`databricks.yml` +
`resources/`), running on serverless compute.

## System context

```mermaid
flowchart TB
  planner([Supply planner]):::person
  exec([Executive sponsor]):::person
  steward([Data steward]):::person
  subgraph DBX[Databricks workspace - fe-bar]
    hub[gw-supply-hub<br/>Databricks App]
    rp[gw-reorder-planner<br/>Databricks App]
    dash[AI/BI dashboard<br/>GW Supply Chain Overview]
    genie[Genie space<br/>GW Supply Chain Planner]
    lake[(Lakehouse<br/>Unity Catalog)]
    lb[(Lakebase Autoscaling<br/>Postgres)]
    llm[[Model serving<br/>databricks-claude-sonnet-5-5]]
  end
  planner -->|review risks, approve moves and factory orders| hub
  planner -->|approve reorder lines| rp
  exec -->|state of the supply chain| hub
  exec --> dash
  steward -->|quarantine, lineage, grants| lake
  hub --> lb
  hub --> llm
  hub --> genie
  rp --> lb
  rp --> lake
  dash --> lake
  genie --> lake
  lake <-->|synced tables / landing job| lb
  classDef person fill:#fcfcfb,stroke:#2a78d6
```

## Components and data flow

```mermaid
flowchart LR
  subgraph ingest[1 Ingest - Lakeflow]
    gen[generators<br/>synthetic data + bad rows] --> vol[(UC Volume<br/>raw_landing)]
    vol --> pipe[Lakeflow pipeline<br/>bronze to silver to gold<br/>+ quarantine]
  end
  subgraph govern[2 Govern - Unity Catalog]
    uc[(catalog fe_bar_tinsley_catalog<br/>bronze, silver, gold, quarantine,<br/>gold_semantic, serving, lakebase, ml)]
    grants[schema grants, comments,<br/>lineage, model registry]
  end
  subgraph intel[3 Intelligence - ML and semantic]
    ml[LightGBM forecast<br/>@champion] --> reo[reorder policy<br/>SS / ROP / EOQ]
    mv[metric views<br/>gold_semantic]
  end
  subgraph serve[4 Operational serving - Lakebase]
    sv[serving.* Delta] -->|snapshot sync| lbs[(lakebase.* synced)]
    hubt[(hub.* / app.*<br/>OLTP)]
  end
  subgraph consume[5 Consume]
    genie[Genie space]
    dash[AI/BI dashboard]
    rp[Reorder planner app]
    hub[Supply chain hub app<br/>+ assistant]
  end
  pipe --> uc
  uc --> ml
  uc --> mv
  reo --> uc
  mv --> sv
  uc --> sv
  lbs --> hub
  lbs --> rp
  hub <--> hubt
  rp <--> hubt
  hubt -->|land_approvals| uc
  mv --> genie
  mv --> dash
  genie --> hub
```

| Stage | Databricks product | Where |
|---|---|---|
| Ingest | Lakeflow Spark Declarative Pipelines, Auto Loader, UC Volumes | [pipelines.md](pipelines.md) |
| Govern | Unity Catalog: grants, lineage, quarantine, metric views, model registry | [governance.md](governance.md), [semantic_layer.md](semantic_layer.md) |
| Intelligence | MLflow + UC model registry, serverless jobs | [jobs.md](jobs.md) |
| Operational serving | Lakebase Autoscaling (scale to zero), synced tables | [lakebase.md](lakebase.md) |
| Natural language | Genie space (bundle-managed), assistant on Claude via model serving | [hub.md](hub.md) |
| Business apps | Databricks Apps (Streamlit reorder planner, FastAPI supply chain hub), AI/BI dashboard | [hub.md](hub.md) |

## What the bundle deploys

```mermaid
flowchart TB
  B[databricks.yml<br/>target dev, profile fe-bar] --> S[8 schemas + grants + volume]
  B --> P[pipeline gw_medallion]
  B --> J[jobs: mock data, logistics,<br/>forecast and reorder, access setup]
  B --> L[Lakebase: postgres_project gw-supply,<br/>postgres_database gw_ops,<br/>11 postgres_synced_tables]
  B --> G[genie_space supply_chain]
  B --> D[dashboard supply_chain_overview]
  B --> A1[app gw-reorder-planner<br/>resources: warehouse, postgres, genie]
  B --> A2[app gw-supply-hub<br/>resources: postgres, serving endpoint, genie]
```

## Identity and access

```mermaid
flowchart LR
  user([Signed-in user]) -->|X-Forwarded-Email| app[Databricks App]
  app -->|service principal OAuth| pg[(Lakebase gw_ops)]
  app -->|service principal| uc[(Unity Catalog<br/>USE CATALOG + schema SELECT)]
  app -->|CAN_RUN| genie[Genie space]
  app -->|CAN_QUERY| llm[serving endpoint]
  pg -. records the user as<br/>proposed_by / approved_by .- user
```

Each app connects as its **own service principal**. The signed-in user's identity is recorded on every write and audit
row; it isn't used to authorise data access. See [governance.md](governance.md).
