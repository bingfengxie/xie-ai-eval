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
from .schema import FULL_SCHEMA, TABLES, drop_tables_sql
from .settings import DEFAULT_DATABASE_URL

logger = logging.getLogger(__name__)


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

    def missing_tables(self) -> list[str]:
        """Return schema tables that do not exist yet (empty when initialized)."""
        rows = self.fetchall(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
            (list(TABLES),),
        )
        present = {row["table_name"] for row in rows}
        return [table for table in TABLES if table not in present]

    def is_initialized(self) -> bool:
        return not self.missing_tables()

    def ensure_schema(self) -> None:
        """Create all tables/triggers/indexes (idempotent DDL, never drops data)."""
        with self.connection() as conn:
            conn.execute(FULL_SCHEMA)

    def ensure_initialized(self, *, allow_init: bool) -> bool:
        """Initialize the schema only when it is missing.

        Returns ``True`` when DDL actually ran (first start).  Once all tables
        exist, subsequent starts skip initialization entirely.  When the schema
        is missing and the user switch ``allow_init`` is off, raise instead of
        creating tables implicitly.
        """
        missing = self.missing_tables()
        if not missing:
            return False
        if not allow_init:
            raise StoreError(
                "database schema is not initialized (missing tables: "
                f"{', '.join(missing)}); set XIE_EVAL_DB_INIT_ENABLED=1 on the "
                "first start to initialize it, or run `make init-db`"
            )
        with self.connection() as conn:
            conn.execute(FULL_SCHEMA)
        return True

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
        logger.info("PostgreSQL schema rebuilt in database %s", dbname)
    elif database.is_initialized():
        logger.info(
            "PostgreSQL schema already initialized in database %s, skipped", dbname
        )
    else:
        database.ensure_schema()
        logger.info("PostgreSQL schema initialized in database %s", dbname)
    return dbname
