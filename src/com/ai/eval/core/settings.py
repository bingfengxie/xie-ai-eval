"""Service-level configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql://act:act@127.0.0.1:5432/xie_eval"


def _int_env(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return value if value >= minimum else minimum


def _float_env(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except ValueError:
        return default
    return value if value >= minimum else minimum


def _bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


@dataclass
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    host: str = "127.0.0.1"
    port: int = 8000
    invoke_workers: int = 8
    deterministic_timeout_s: float = 60.0
    max_body_bytes: int = 32 * 1024 * 1024
    # Scheduler intervals (seconds) for tasks 1..4.
    task1_interval_s: float = 60.0
    task2_interval_s: float = 300.0
    task3_interval_s: float = 60.0
    task4_interval_s: float = 300.0
    scheduler_enabled: bool = True
    # User switch: allow creating schema on first start.  Default off; once
    # the tables exist startup never runs DDL again regardless of this flag.
    db_init_enabled: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=(
                os.environ.get("XIE_EVAL_DATABASE_URL")
                or os.environ.get("DATABASE_URL")
                or DEFAULT_DATABASE_URL
            ),
            host=os.environ.get("XIE_EVAL_HOST", "127.0.0.1"),
            port=_int_env("XIE_EVAL_PORT", 8000),
            invoke_workers=_int_env("XIE_EVAL_INVOKE_WORKERS", 8),
            deterministic_timeout_s=_float_env(
                "XIE_EVAL_DETERMINISTIC_TIMEOUT_S", 60.0, minimum=0.1
            ),
            max_body_bytes=_int_env(
                "XIE_EVAL_MAX_BODY_BYTES", 32 * 1024 * 1024, minimum=1024
            ),
            task1_interval_s=_float_env("XIE_EVAL_TASK1_INTERVAL_S", 30.0, minimum=0.01),
            task2_interval_s=_float_env("XIE_EVAL_TASK2_INTERVAL_S", 120.0, minimum=0.01),
            task3_interval_s=_float_env("XIE_EVAL_TASK3_INTERVAL_S", 30.0, minimum=0.01),
            task4_interval_s=_float_env("XIE_EVAL_TASK4_INTERVAL_S", 120.0, minimum=0.01),
            scheduler_enabled=_bool_env("XIE_EVAL_SCHEDULER_ENABLED", True),
            db_init_enabled=_bool_env("XIE_EVAL_DB_INIT_ENABLED", False),
        )
