"""PostgreSQL connection and idempotent schema setup."""

from pathlib import Path

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row

from app.core.config import settings

_schema = "public"


def connect(*, autocommit=False, bounded=False):
    options = f"-c search_path={_schema}"
    if bounded:
        options += " -c lock_timeout=1500 -c statement_timeout=4000"
    return psycopg.connect(
        options=options,
        dbname=settings.pg_database,
        host=settings.pg_host,
        port=settings.pg_port,
        user=settings.pg_user,
        password=settings.pg_password,
        row_factory=dict_row,
        autocommit=autocommit,
        prepare_threshold=None,
        connect_timeout=5,
    )


def setup():
    with connect(autocommit=True) as conn:
        # Serialize startup migrations across uvicorn workers.
        conn.execute("SELECT pg_advisory_lock(73455611)")
        with conn.transaction():
            conn.execute(
                Path(__file__).with_name("schema.sql").read_text(encoding="utf8")
            )
        PostgresSaver(conn).setup()


if __name__ == "__main__":
    setup()
