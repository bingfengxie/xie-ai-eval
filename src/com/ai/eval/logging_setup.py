"""Runtime logging configuration.

Logs are written under the project ``logs/`` directory by default, rotate at
midnight (daily) and keep at most 14 daily files.  Configuration comes from
environment variables:

``XIE_EVAL_LOG_LEVEL``
    ``DEBUG`` / ``INFO`` / ``WARNING`` / ``ERROR`` (default ``INFO``).
``XIE_EVAL_LOG_DIR``
    Target directory (default ``<project>/logs``).
``XIE_EVAL_LOG_BACKUP_DAYS``
    Number of rotated daily files to keep, clamped to ``1..14`` (default
    ``14``).

Every record is prefixed with the business ids that are active in the current
execution context::

    2026-12-11 10:00:00 INFO [com.ai.eval.run.service]【run_id=...】 ...

``run_id`` is bound by the invocation and scheduler paths while a run/trial is
processed, ``trace_id`` while an OTLP trace is routed/stored.  Log levels carry
operation meaning: ``INFO`` records core business operations, ``WARNING``
records rejected inputs and target/grader failures, and ``ERROR`` (via
:func:`alarm`) records system alarms and unexpected exceptions.
"""

from __future__ import annotations

import contextvars
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import Token
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

LOGGER_NAME = "com.ai.eval"
LOG_FILENAME = "xie-eval.log"
MAX_BACKUP_DAYS = 14
_HANDLER_MARK = "_xie_eval_handler"

_run_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "xie_eval_run_id", default=None
)
_trace_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "xie_eval_trace_id", default=None
)


# ---------------------------------------------------------------------------
# Execution-context ids
# ---------------------------------------------------------------------------


def set_run_id(run_id: str | None) -> Token:
    """Bind the current run id to this execution context."""

    return _run_id_var.set(run_id or None)


def reset_run_id(token: Token) -> None:
    _run_id_var.reset(token)


def set_trace_id(trace_id: str | None) -> Token:
    """Bind the current OTLP trace id to this execution context."""

    return _trace_id_var.set(trace_id or None)


def reset_trace_id(token: Token) -> None:
    _trace_id_var.reset(token)


def current_run_id() -> str | None:
    return _run_id_var.get()


def current_trace_id() -> str | None:
    return _trace_id_var.get()


@contextmanager
def run_log_context(run_id: str | None) -> Iterator[None]:
    token = set_run_id(run_id)
    try:
        yield
    finally:
        reset_run_id(token)


@contextmanager
def trace_log_context(trace_id: str | None) -> Iterator[None]:
    token = set_trace_id(trace_id)
    try:
        yield
    finally:
        reset_trace_id(token)


# ---------------------------------------------------------------------------
# Formatter / filter
# ---------------------------------------------------------------------------


class LogContextFilter(logging.Filter):
    """Attach the active run/trace ids to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "run_id", None):
            record.run_id = _run_id_var.get()
        if not getattr(record, "trace_id", None):
            record.trace_id = _trace_id_var.get()
        return True


class LogContextFormatter(logging.Formatter):
    """Render ``【trace_id=... run_id=...】`` between package and message."""

    def format(self, record: logging.LogRecord) -> str:
        parts: list[str] = []
        trace_id = getattr(record, "trace_id", None)
        run_id = getattr(record, "run_id", None)
        if trace_id:
            parts.append(f"trace_id={trace_id}")
        if run_id:
            parts.append(f"run_id={run_id}")
        record.log_context = f"【{' '.join(parts)}】" if parts else ""
        return super().format(record)


def default_log_dir() -> Path:
    """Return the project ``logs/`` directory, falling back to the cwd."""

    project_root = Path(__file__).resolve().parents[4]
    if (project_root / "pyproject.toml").exists():
        return project_root / "logs"
    return Path.cwd() / "logs"


def configure_logging(
    *,
    level: str | None = None,
    log_dir: str | Path | None = None,
) -> Path:
    """Configure the package logger and return the log directory.

    Safe to call more than once: previously installed handlers created by this
    function are replaced instead of duplicated.
    """

    resolved_level = (level or os.environ.get("XIE_EVAL_LOG_LEVEL") or "INFO").upper()
    resolved_dir = Path(
        log_dir or os.environ.get("XIE_EVAL_LOG_DIR") or default_log_dir()
    ).expanduser()
    resolved_dir.mkdir(parents=True, exist_ok=True)

    try:
        backup_days = int(os.environ.get("XIE_EVAL_LOG_BACKUP_DAYS", str(MAX_BACKUP_DAYS)))
    except ValueError:
        backup_days = MAX_BACKUP_DAYS
    backup_days = max(1, min(MAX_BACKUP_DAYS, backup_days))

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(resolved_level)
    logger.propagate = False
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)
            handler.close()

    handler = TimedRotatingFileHandler(
        resolved_dir / LOG_FILENAME,
        when="midnight",
        interval=1,
        backupCount=backup_days,
        encoding="utf-8",
    )
    setattr(handler, _HANDLER_MARK, True)
    handler.addFilter(LogContextFilter())
    handler.setFormatter(
        LogContextFormatter(
            "%(asctime)s %(levelname)s [%(name)s]%(log_context)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(handler)
    return resolved_dir


def alarm(
    message: str,
    *args: object,
    logger: logging.Logger | None = None,
    exc_info: bool = False,
) -> None:
    """Record a system alarm at ``ERROR`` level (prefix ``ALARM``)."""

    (logger or logging.getLogger(LOGGER_NAME)).error(
        "ALARM " + message, *args, exc_info=exc_info
    )
