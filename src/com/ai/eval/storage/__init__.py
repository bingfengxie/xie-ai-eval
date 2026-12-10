"""PostgreSQL persistence adapters.

The platform uses a single PostgreSQL backend.  The connection string is read
from ``XIE_EVAL_DATABASE_URL`` (or the standard ``DATABASE_URL``) unless one is
passed explicitly.
"""

from __future__ import annotations

import os

from .contract import RunStore
from .postgres import DEFAULT_POSTGRES_DSN, PostgresStore, init_postgres_database

__all__ = [
    "DEFAULT_POSTGRES_DSN",
    "PostgresStore",
    "RunStore",
    "init_postgres_database",
    "resolve_dsn",
]


def resolve_dsn(dsn: str | None = None) -> str:
    """Resolve the PostgreSQL connection string from arguments/env/default."""

    return (
        dsn
        or os.environ.get("XIE_EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_POSTGRES_DSN
    )
