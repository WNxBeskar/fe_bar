"""Lakebase (Postgres) helpers for the operational path: low-latency reads of synced reorder recommendations
and transactional writes of planner decisions. The app's service principal logs in to the Lakebase Autoscaling
endpoint with a short-lived OAuth token minted by the SDK; PG* env vars are injected by the app's `postgres`
resource (the endpoint scales to zero when idle, so the first query after a pause takes a few seconds)."""

import os
import time
from decimal import Decimal

import pandas as pd
import psycopg
import streamlit as st

from lib.db import workspace

ENDPOINT = os.getenv("LAKEBASE_ENDPOINT", "projects/gw-supply/branches/production/endpoints/primary")
TOKEN_TTL_S = 45 * 60  # credentials last 60 min; reconnect well before that


def _conninfo() -> dict:
    w = workspace()
    host = os.getenv("PGHOST") or w.postgres.get_endpoint(name=ENDPOINT).status.hosts.host
    token = w.postgres.generate_database_credential(endpoint=ENDPOINT).token
    return dict(host=host, port=int(os.getenv("PGPORT", "5432")), dbname=os.getenv("PGDATABASE", "gw_ops"),
                user=os.getenv("PGUSER") or w.config.client_id, password=token,
                sslmode=os.getenv("PGSSLMODE", "require"))


@st.cache_resource(ttl=TOKEN_TTL_S)
def _connection() -> psycopg.Connection:
    return psycopg.connect(**_conninfo(), autocommit=True)


def _run(statement, params, fetch):
    for attempt in range(2):
        try:
            with _connection().cursor() as cur:
                t0 = time.perf_counter()
                cur.execute(statement, params or {})
                if not fetch:
                    return None
                df = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
                df.attrs["latency_ms"] = (time.perf_counter() - t0) * 1000
                for col in df.columns[df.dtypes == object]:
                    if df[col].map(lambda v: isinstance(v, Decimal)).any():
                        df[col] = df[col].astype(float)
                return df
        except psycopg.OperationalError:
            if attempt:
                raise
            _connection.clear()  # expired token or dropped connection: reconnect once


def pg_query(statement: str, params: dict | None = None) -> pd.DataFrame:
    return _run(statement, params, fetch=True)


def pg_execute(statement: str, params: dict | None = None) -> None:
    _run(statement, params, fetch=False)
