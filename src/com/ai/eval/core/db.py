"""PostgreSQL access helpers shared by all modules."""

from __future__ import annotations

import contextlib
import logging
import re
import time
from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..errors import StoreError
from .schema import FULL_SCHEMA, drop_tables_sql
from .settings import DEFAULT_DATABASE_URL

logger = logging.getLogger(__name__)

COMPLETION_TRIAL_STATES = (
    "completed",
    "timeout_failed",
    "hitl_pending",
    "hitl_timeout",
)


def now_ms() -> int:
    return int(time.time() * 1000)


def safe_dsn(dsn: str) -> str:
    return re.sub(r"(://[^:/@]+:)[^@]+@", r"\1***@", dsn)


def jsonb(value: Any) -> Jsonb:
    return Jsonb(value)


class Database:
    """Opens a short-lived connection per operation (thread-safe)."""

    def __init__(self, dsn: str = DEFAULT_DATABASE_URL) -> None:
        self.dsn = dsn

    @contextlib.contextmanager
    def connection(self) -> Iterator[psycopg.Connection]:
        conn = psycopg.connect(
            self.dsn,
            row_factory=dict_row,
            autocommit=True,
            application_name="xie-ai-eval",
        )
        try:
            yield conn
        finally:
            conn.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[psycopg.Connection]:
        conn = psycopg.connect(
            self.dsn,
            row_factory=dict_row,
            autocommit=False,
            application_name="xie-ai-eval",
        )
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        with self.connection() as conn:
            conn.execute(FULL_SCHEMA)

    def rebuild_schema(self) -> None:
        with self.connection() as conn:
            conn.execute(drop_tables_sql())
            conn.execute(FULL_SCHEMA)

    def execute(self, query: str, params: Any = None) -> None:
        with self.connection() as conn:
            conn.execute(query, params)

    def fetchone(self, query: str, params: Any = None) -> dict[str, Any] | None:
        with self.connection() as conn:
            return conn.execute(query, params).fetchone()

    def fetchall(self, query: str, params: Any = None) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return conn.execute(query, params).fetchall()


def init_database(dsn: str | None = None, *, rebuild: bool = False) -> str:
    """Create the database if needed and ensure the schema exists."""

    import os

    dsn = (
        dsn
        or os.environ.get("XIE_EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_DATABASE_URL
    )
    params = conninfo_to_dict(dsn)
    dbname = params.get("dbname") or "xie_eval"
    admin = make_conninfo(**{**params, "dbname": "postgres"})
    try:
        with psycopg.connect(admin, autocommit=True) as conn:
            exists = conn.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
            ).fetchone()
            if not exists:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
                logger.info("created PostgreSQL database %s", dbname)
    except psycopg.Error as exc:
        raise StoreError(
            f"cannot create PostgreSQL database {dbname!r} via "
            f"{safe_dsn(admin)}: {exc}"
        ) from exc

    database = Database(dsn)
    if rebuild:
        database.rebuild_schema()
    else:
        database.ensure_schema()
    logger.info("PostgreSQL schema ready in database %s", dbname)
    return dbname
