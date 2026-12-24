"""Compatibility shim: use ``com.ai.eval.agent_harness.otel_harness``."""

from com.ai.eval.agent_harness.otel_harness import (
    OtelAgentHarness,
    OtelTarget,
    SpanBuffer,
    get_global_span_buffer,
    result_from_trace,
)

__all__ = [
    "OtelAgentHarness",
    "OtelTarget",
    "SpanBuffer",
    "get_global_span_buffer",
    "result_from_trace",
]
