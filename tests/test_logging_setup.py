from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler

from com.ai.eval.logging_setup import (
    LOGGER_NAME,
    MAX_BACKUP_DAYS,
    LogContextFilter,
    LogContextFormatter,
    alarm,
    configure_logging,
    current_run_id,
    current_trace_id,
    run_log_context,
    trace_log_context,
)


def _render(record: logging.LogRecord) -> str:
    LogContextFilter().filter(record)
    formatter = LogContextFormatter(
        "%(levelname)s [%(name)s]%(log_context)s %(message)s"
    )
    return formatter.format(record)


def _record() -> logging.LogRecord:
    return logging.LogRecord(
        "com.ai.eval.execution.engine",
        logging.INFO,
        __file__,
        1,
        "trial processed",
        None,
        None,
    )


def test_formatter_includes_trace_and_run_ids() -> None:
    with run_log_context("run-1"), trace_log_context("trace-1"):
        text = _render(_record())
    assert text == (
        "INFO [com.ai.eval.execution.engine]"
        "【trace_id=trace-1 run_id=run-1】 trial processed"
    )


def test_formatter_omits_missing_ids() -> None:
    assert _render(_record()) == (
        "INFO [com.ai.eval.execution.engine] trial processed"
    )
    with run_log_context("run-2"):
        text = _render(_record())
    assert text == "INFO [com.ai.eval.execution.engine]【run_id=run-2】 trial processed"


def test_context_is_reset_after_scope() -> None:
    with run_log_context("run-3"):
        with trace_log_context("trace-3"):
            assert current_run_id() == "run-3"
            assert current_trace_id() == "trace-3"
        assert current_trace_id() is None
    assert current_run_id() is None


def test_configure_logging_daily_rotation_with_14_day_retention(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("XIE_EVAL_LOG_LEVEL", raising=False)
    monkeypatch.setenv("XIE_EVAL_LOG_BACKUP_DAYS", "99")
    log_dir = configure_logging(log_dir=tmp_path)
    try:
        logger = logging.getLogger(LOGGER_NAME)
        handlers = [
            handler
            for handler in logger.handlers
            if isinstance(handler, TimedRotatingFileHandler)
        ]
        assert len(handlers) == 1
        handler = handlers[0]
        assert handler.when == "MIDNIGHT"
        assert handler.interval == 86400
        assert handler.backupCount == MAX_BACKUP_DAYS == 14

        with run_log_context("run-9"):
            logging.getLogger("com.ai.eval.test").info("operation recorded")
        for h in handlers:
            h.flush()
        content = (log_dir / "xie-eval.log").read_text(encoding="utf-8")
        assert "INFO [com.ai.eval.test]【run_id=run-9】 operation recorded" in content

        # Calling configure_logging again replaces the handler instead of duplicating it.
        configure_logging(log_dir=tmp_path)
        assert (
            len(
                [
                    handler
                    for handler in logger.handlers
                    if isinstance(handler, TimedRotatingFileHandler)
                ]
            )
            == 1
        )
    finally:
        for handler in list(logging.getLogger(LOGGER_NAME).handlers):
            logging.getLogger(LOGGER_NAME).removeHandler(handler)
            handler.close()


def test_alarm_logs_error_level(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XIE_EVAL_LOG_BACKUP_DAYS", "0")
    log_dir = configure_logging(level="ERROR", log_dir=tmp_path)
    try:
        logger = logging.getLogger(LOGGER_NAME)
        handler = next(
            h for h in logger.handlers if isinstance(h, TimedRotatingFileHandler)
        )
        assert handler.backupCount == 1
        alarm("scheduler exploded")
        handler.flush()
        content = (log_dir / "xie-eval.log").read_text(encoding="utf-8")
        assert "ERROR [com.ai.eval]" in content
        assert "ALARM scheduler exploded" in content
    finally:
        for handler in list(logging.getLogger(LOGGER_NAME).handlers):
            logging.getLogger(LOGGER_NAME).removeHandler(handler)
            handler.close()
