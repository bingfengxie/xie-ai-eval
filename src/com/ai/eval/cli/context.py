"""Shared CLI helpers for storage construction."""

from __future__ import annotations

import argparse

from ..application import EvalPlatform
from ..storage import PostgresStore, RunStore, resolve_dsn


def store_from_args(args: argparse.Namespace) -> RunStore:
    return PostgresStore(resolve_dsn(getattr(args, "dsn", None)))


def platform_from_args(args: argparse.Namespace) -> EvalPlatform:
    return EvalPlatform(dsn=getattr(args, "dsn", None))
