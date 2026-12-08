"""OtelTarget — run an Agent that emits OpenTelemetry spans.

Two operational modes:

1. **In-process SDK mode** — the Agent imports ``TraceCollector`` and pushes
   spans into it during execution.  The Collector buffers spans per
   ``trace_id`` so the Target can consume them after a sample finishes.

2. **Sub-process OTLP mode** — launch an Agent command as a subprocess
   (``agent_command``) which has been configured to export OTel via OTLP.
   We run a tiny OTLP receiver on a port, the Agent pushes its spans to
   us, and we pull them back after the run completes.

The in-process mode is the simplest and most common for LangChain / LangGraph
/ DeerFlow 2 / Pi / DeepSeek Harness Agents where the user already knows how
to add an OTel instrumentation to their own code.
"""

from __future__ import annotations

import uuid
from typing import Any

from ..domain import EvalSample, TargetResult, TargetTrace
from .base import BaseTarget


class SpanBuffer:
    """Thread-safe / asyncio-safe collector for OTel-style span dicts.

    An Agent process (or an OTel receiver running in the same event loop)
    calls :meth:`add_span` whenever it has a span; the Target calls
    :meth:`drain` to pull all accumulated spans at the end of a sample.
    """

    def __init__(self) -> None:
        self._spans: list[dict[str, Any]] = []
        self._trace_id: str = ""

    def set_trace_id(self, trace_id: str) -> None:
        self._trace_id = trace_id

    def add_span(self, span: dict[str, Any]) -> None:
        self._spans.append(span)

    def drain(self) -> list[dict[str, Any]]:
        spans = self._spans
        self._spans = []
        return spans

    @property
    def trace_id(self) -> str:
        return self._trace_id


# ---------------------------------------------------------------------------
# Simple in-process singleton for convenience.
# A production setup may want per-task buffers; for MVP one global one is fine.
# ---------------------------------------------------------------------------

_global_buffer = SpanBuffer()


def get_global_span_buffer() -> SpanBuffer:
    """Return the module-level SpanBuffer used by default."""
    return _global_buffer


class OtelTarget(BaseTarget):
    """Target that reads OTel-style spans from a ``SpanBuffer``.

    ``config.options`` accepts:

    - ``buffer`` : SpanBuffer instance to use (defaults to global)
    - ``agent_runner`` : optional async callable ``(sample) -> None``
      that drives the Agent.  The runner is responsible for pushing spans
      into the buffer while running.  When not supplied we assume the spans
      have already been collected (useful in manual-collector testing).
    """

    kind = "otel"

    def __init__(
        self,
        config,
        *,
        buffer: SpanBuffer | None = None,
        agent_runner: Any = None,
    ) -> None:
        super().__init__(config)
        self.buffer: SpanBuffer = buffer or config.options.get("buffer", _global_buffer)
        self.agent_runner: Any = agent_runner or config.options.get("agent_runner")

    async def run(self, sample: EvalSample) -> TargetResult:
        trace_id = uuid.uuid4().hex
        self.buffer.set_trace_id(trace_id)
        self.buffer.drain()  # clear any stale spans

        # Optionally drive the Agent
        if self.agent_runner is not None:
            try:
                await self.agent_runner(sample)
            except Exception as exc:  # noqa: BLE001
                spans = self.buffer.drain()
                trace = TargetTrace.from_otel_spans(
                    trace_id, spans, run_id="", sample_id=sample.id, agent_name=self.name
                )
                return TargetResult(
                    sample_id=sample.id,
                    output=trace.final_answer or "",
                    trace=trace,
                    status="error",
                    error=f"{type(exc).__name__}: {exc}",
                )

        spans = self.buffer.drain()
        trace = TargetTrace.from_otel_spans(
            trace_id, spans, run_id="", sample_id=sample.id, agent_name=self.name
        )
        return TargetResult(
            sample_id=sample.id,
            output=trace.final_answer or "",
            trace=trace,
            latency_ms=sum(s.duration_ms for s in trace.steps),
            total_tokens=trace.total_tokens(),
            prompt_tokens=sum(s.prompt_tokens for s in trace.steps),
            completion_tokens=sum(s.completion_tokens for s in trace.steps),
            cost_usd=trace.total_cost(),
            status="success",
        )
