"""``init-db`` command."""

from __future__ import annotations

import argparse

from ...storage import init_postgres_database, resolve_dsn


def cmd_init_db(args: argparse.Namespace) -> int:
    dbname = init_postgres_database(resolve_dsn(getattr(args, "dsn", None)))
    print(f"PostgreSQL database ready: {dbname}")
    return 0
