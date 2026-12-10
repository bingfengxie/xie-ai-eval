"""Runtime logging configuration.

Logs are written under the project ``logs/`` directory by default and rotate
daily.  The level and directory can be configured through CLI flags or
environment variables:

``XIE_EVAL_LOG_LEVEL``
    ``DEBUG`` / ``INFO`` / ``WARNING`` / ``ERROR`` (default ``INFO``).
``XIE_EVAL_LOG_DIR``
    Target directory (default ``<project>/logs``).
``XIE_EVAL_LOG_BACKUP_DAYS``
    Number of rotated daily files to keep (default ``14``).
"""

from __future__ import annotations

import logging
import os
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

LOGGER_NAME = "com.ai.eval"
LOG_FILENAME = "xie-eval.log"
_HANDLER_MARK = "_xie_eval_handler"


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
        backup_days = max(
            1, int(os.environ.get("XIE_EVAL_LOG_BACKUP_DAYS", "14"))
        )
    except ValueError:
        backup_days = 14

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
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(handler)
    return resolved_dir
