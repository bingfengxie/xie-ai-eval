from __future__ import annotations

import logging

from com.ai.eval.logging_setup import (
    LogContextFilter,
    LogContextFormatter,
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
        "sample processed",
        None,
        None,
    )


def test_formatter_includes_trace_and_run_ids() -> None:
    with run_log_context("run-1"), trace_log_context("trace-1"):
        text = _render(_record())
    assert text == (
        "INFO [com.ai.eval.execution.engine]"
        "【trace_id=trace-1 run_id=run-1】 sample processed"
    )


def test_formatter_omits_missing_ids() -> None:
    assert _render(_record()) == (
        "INFO [com.ai.eval.execution.engine] sample processed"
    )
    with run_log_context("run-2"):
        text = _render(_record())
    assert text == "INFO [com.ai.eval.execution.engine]【run_id=run-2】 sample processed"


def test_context_is_reset_after_scope() -> None:
    with run_log_context("run-3"):
        with trace_log_context("trace-3"):
            assert current_run_id() == "run-3"
            assert current_trace_id() == "trace-3"
        assert current_trace_id() is None
    assert current_run_id() is None
