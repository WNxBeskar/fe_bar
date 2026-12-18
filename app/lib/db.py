"""SQL warehouse + Genie helpers. Auth comes from the app's service principal (env injected by Databricks Apps)."""

import os

import pandas as pd
import streamlit as st
from databricks import sql
from databricks.sdk import WorkspaceClient
from databricks.sdk.core import Config

CATALOG = os.getenv("GW_CATALOG", "fe_bar_tinsley_catalog")
GOLD, SILVER = f"{CATALOG}.gold", f"{CATALOG}.silver"
GENIE_SPACE_ID = os.getenv("GENIE_SPACE_ID", "")

# Fixed DC -> colour (reference categorical slots 1-4); colour follows the DC, never its rank
DC_NAMES = {"DC-MEM": "Memphis", "DC-NOT": "Nottingham", "DC-EUR": "Rotterdam", "DC-SYD": "Sydney"}
DC_COLORS = {"Memphis": "#2a78d6", "Nottingham": "#eb6834", "Rotterdam": "#1baf7a", "Sydney": "#eda100"}
PRIORITY_ICON = {"Critical": "🔴 Critical", "High": "🟠 High", "Medium": "🟡 Medium", "Low": "🟢 Low"}

_cfg = Config()


@st.cache_resource
def _connection():
    return sql.connect(
        server_hostname=_cfg.host,
        http_path=f"/sql/1.0/warehouses/{os.environ['DATABRICKS_WAREHOUSE_ID']}",
        credentials_provider=lambda: _cfg.authenticate,
    )


def _run(statement, params, fetch):
    for attempt in range(2):
        try:
            with _connection().cursor() as cur:
                cur.execute(statement, params or {})
                return cur.fetchall_arrow().to_pandas() if fetch else None
        except Exception:
            if attempt:
                raise
            _connection.clear()  # stale session (token refresh / warehouse restart): reconnect once


def query(statement: str, params: dict | None = None) -> pd.DataFrame:
    return _run(statement, params, fetch=True)


@st.cache_data(ttl=600, show_spinner=False)
def cached_query(statement: str, params: tuple = ()) -> pd.DataFrame:
    return query(statement, dict(params))


def execute(statement: str, params: dict | None = None) -> None:
    _run(statement, params, fetch=False)


@st.cache_resource
def workspace() -> WorkspaceClient:
    return WorkspaceClient()


def with_dc_name(df: pd.DataFrame, col: str = "dc_id") -> pd.DataFrame:
    return df.assign(dc=df[col].map(DC_NAMES).fillna(df[col]))
