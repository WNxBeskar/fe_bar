"""Connect to the Lakebase Autoscaling endpoint with a short-lived OAuth credential (jobs and scripts)."""

import psycopg
from databricks.sdk import WorkspaceClient

ENDPOINT = "projects/gw-supply/branches/production/endpoints/primary"
DATABASE = "gw_ops"


def connect(w: WorkspaceClient, endpoint: str = ENDPOINT, database: str = DATABASE, **kw) -> psycopg.Connection:
    host = w.postgres.get_endpoint(name=endpoint).status.hosts.host
    token = w.postgres.generate_database_credential(endpoint=endpoint).token
    return psycopg.connect(host=host, dbname=database, user=w.current_user.me().user_name, password=token,
                           sslmode="require", **kw)
