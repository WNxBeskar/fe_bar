"""Lakebase Autoscaling connection pool for the hub. The app's service principal authenticates with a short-lived
OAuth token; the pool re-mints the token for every new connection so expiry never breaks a request."""

import os
from contextlib import contextmanager

import psycopg
from databricks.sdk import WorkspaceClient
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

ENDPOINT = os.getenv("LAKEBASE_ENDPOINT", "projects/gw-supply/branches/production/endpoints/primary")

_w = None
_pool = None


def workspace() -> WorkspaceClient:
    global _w
    if _w is None:
        _w = WorkspaceClient()
    return _w


class OAuthConnection(psycopg.Connection):
    """Mint a fresh Lakebase OAuth token for every new pooled connection."""

    @classmethod
    def connect(cls, conninfo="", **kwargs):
        kwargs["password"] = workspace().postgres.generate_database_credential(endpoint=ENDPOINT).token
        return super().connect(conninfo, **kwargs)


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        w = workspace()
        host = os.getenv("PGHOST") or w.postgres.get_endpoint(name=ENDPOINT).status.hosts.host
        _pool = ConnectionPool(
            connection_class=OAuthConnection, kwargs=dict(host=host, port=int(os.getenv("PGPORT", "5432")), dbname=os.getenv("PGDATABASE", "gw_ops"),
                        user=os.getenv("PGUSER") or w.config.client_id, sslmode=os.getenv("PGSSLMODE", "require"),
                        row_factory=dict_row),
            min_size=1, max_size=8, max_lifetime=40 * 60, open=True)
    return _pool


@contextmanager
def cursor(commit=False):
    """Yield a dict-row cursor; commit on success when commit=True, roll back on error."""
    with pool().connection() as conn:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()


def query(sql, params=None):
    with cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall()
