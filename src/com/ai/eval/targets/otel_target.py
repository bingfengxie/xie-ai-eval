"""OtelTarget — run an Agent that emits OpenTelemetry spans.

Three operational modes:

1. **In-process SDK mode** (``mode: buffer``, default) — the Agent imports
   ``SpanBuffer`` and pushes span dicts into it during execution.  The Target
   consumes them after a sample finishes.

2. **Collector mode** (``mode: collector``) — standard OTLP/HTTP spans arrive
   at the platform's receiver, are persisted, and are then correlated back to
   the sample.  The Target can optionally start the receiver and launch an
   agent command that exports OTLP to it.

The in-process mode remains the simplest path for tests and embedded agents;
collector mode is what real OTLP-instrumented agents (act-agent, LangChain,
LangGraph, ...) use.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

from ..domain import EvalSample, TargetResult, TargetTrace
from ..logging_setup import set_trace_id
from .base import BaseTarget

logger = logging.getLogger(__name__)

_DEFAULT_FALLBACK_ATTRIBUTES = [
    "session_id",
    "thread_id",
    "request_id",
    "langsmith.metadata.session_id",
    "langsmith.metadata.thread_id",
    "langsmith.metadata.request_id",
]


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
    """Target that reads OTel-style spans from a buffer or OTLP collector.

    ``config.options`` accepts:

    - ``mode`` : ``buffer`` (default) or ``collector``
    - ``buffer`` : SpanBuffer instance to use (defaults to global)

    Collector mode additionally accepts:

    - ``receiver`` : host/port/paths/auth/auto_start settings
    - ``correlation`` : how traces map to samples
    - ``agent_command`` / ``agent_cwd`` / ``agent_env`` : optional trigger
    - ``wait_timeout_s`` / ``poll_interval_s``

    Collector mode requires the platform's PostgreSQL store, attached through
    ``build_target(..., store=...)`` or the private ``_store`` option.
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
        options = config.options
        self.mode = str(options.get("mode", "buffer")).strip().lower()
        self.service_name = str(options.get("service_name") or "")
        self.buffer: SpanBuffer = buffer or options.get("buffer", _global_buffer)
        self.agent_runner: Any = agent_runner or options.get("agent_runner")
        self.run_id: str = ""

        receiver_cfg: dict[str, Any] = options.get("receiver") or {}
        correlation_cfg: dict[str, Any] = options.get("correlation") or {}
        self._receiver_cfg = receiver_cfg
        self._sample_id_attribute = str(
            correlation_cfg.get("sample_id_attribute") or "xie_eval.sample_id"
        )
        self._fallback_attributes: list[str] = list(
            correlation_cfg.get("fallback_attributes")
            or _DEFAULT_FALLBACK_ATTRIBUTES
        )
        self._fallback_after_s = max(
            0.0, float(correlation_cfg.get("fallback_after_s", 5.0))
        )
        self._settle_s = max(0.0, float(correlation_cfg.get("settle_s", 0.0)))
        self._metadata_keys: list[str] = list(
            correlation_cfg.get("metadata_keys")
            or ["trace_id", "session_id", "thread_id", "request_id"]
        )
        self._correlation_mode = str(
            correlation_cfg.get("mode", "attribute")
        ).strip().lower()
        self._wait_for_status = str(
            correlation_cfg.get("wait_for_status", "any")
        ).strip().lower()
        self._allow_claim_fallback = bool(
            correlation_cfg.get("allow_claim_fallback", False)
        )
        self.agent_command = options.get("agent_command")
        self.agent_cwd = options.get("agent_cwd")
        self.agent_env: dict[str, str] = dict(options.get("agent_env") or {})
        self.wait_timeout_s = float(options.get("wait_timeout_s", 120.0))
        self.poll_interval_s = float(options.get("poll_interval_s", 0.25))
        self.endpoint = str(options.get("endpoint") or "")

        self.store: Any = options.get("_store")
        self._receiver: Any = None
        self._receiver_checked = False
        self._receiver_lock = asyncio.Lock()
        self._address_in_use = False

    # ------------------------------------------------------------------
    # Store attachment
    # ------------------------------------------------------------------

    def attach_store(self, store: Any) -> None:
        self.store = store

    # ------------------------------------------------------------------
    # Buffer mode
    # ------------------------------------------------------------------

    async def run(self, sample: EvalSample) -> TargetResult:
        if self.mode == "collector":
            return await self._run_collector(sample)
        return await self._run_buffer(sample)

    async def _run_buffer(self, sample: EvalSample) -> TargetResult:
        trace_id = uuid.uuid4().hex
        set_trace_id(trace_id)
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

    # ------------------------------------------------------------------
    # Collector mode
    # ------------------------------------------------------------------

    async def _run_collector(self, sample: EvalSample) -> TargetResult:
        if self.store is None or not hasattr(self.store, "get_otel_trace"):
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error=(
                    "otel collector mode requires the platform PostgreSQL store; "
                    "run through EvalPlatform or pass store= to build_target"
                ),
                trace=TargetTrace(),
            )

        await self._ensure_receiver()

        started_at = asyncio.get_running_loop().time()
        wall_started = time.time()
        # When we launch the agent ourselves, any trace received before this
        # point belongs to an earlier run (sample ids are stable across runs)
        # and must never be matched to the current sample.
        trace_since = wall_started if self.agent_command else None
        runtime_info: dict[str, Any] = {}
        agent_error: str | None = None
        agent_finished_at: float | None = None
        logger.info(
            "otlp collector waiting run_id=%s sample_id=%s service=%s "
            "timeout_s=%.1f settle_s=%.1f sample_id_attribute=%s "
            "fallback_attributes=%s wait_for_status=%s",
            self.run_id,
            sample.id,
            self.service_name or "-",
            self.wait_timeout_s,
            self._settle_s,
            self._sample_id_attribute,
            ",".join(self._fallback_attributes) or "-",
            self._wait_for_status,
        )
        if self.agent_command:
            try:
                runtime_info = await self._run_agent_command(sample)
            except Exception as exc:
                agent_error = f"{type(exc).__name__}: {exc}"
                logger.exception(
                    "agent command failed run_id=%s sample_id=%s error=%s",
                    self.run_id,
                    sample.id,
                    agent_error,
                )
            finally:
                agent_finished_at = time.time()

        agent_finished = (
            not self.agent_command
            or agent_error is not None
            or runtime_info.get("_returncode") is not None
        )
        explicit_trace_id = (
            runtime_info.get("trace_id")
            or sample.metadata.get("trace_id")
            or sample.metadata.get("otel_trace_id")
        )
        primary_candidates = self._primary_candidates(sample)
        fallback_candidates = self._fallback_candidates(sample, runtime_info)
        deadline = started_at + self.wait_timeout_s
        trace: dict[str, Any] | None = None
        # A multi-turn agent (for example act-agent's HITL preview -> /resume)
        # exports more than one trace carrying the same sample id.  Without a
        # settle window the first (preview) trace is claimed while it still
        # looks successful, and the real trace from the final turn arrives
        # after evaluation started.  Wait until the selected trace has not
        # received a new span batch for ``settle_s`` before claiming it.
        settle_enabled = (
            self._settle_s > 0
            and not explicit_trace_id
            and self._correlation_mode == "attribute"
        )
        pending: dict[str, Any] | None = None
        pending_unacceptable_since: float | None = None

        while True:
            now = asyncio.get_running_loop().time()
            trace = await self._lookup_trace(
                explicit_trace_id,
                primary_candidates,
                fallback_candidates,
                started_at,
                sample,
                claim=not settle_enabled,
                since=trace_since,
            )
            if trace is not None and settle_enabled:
                trace_id = str(trace["trace_id"])
                set_trace_id(trace_id)
                received_at = float(trace.get("received_at") or 0.0)
                # The exporter flushes spans asynchronously: the last batch can
                # arrive after the agent command returns.  The quiet window
                # therefore starts no earlier than the agent command completion.
                quiet_origin = max(received_at, agent_finished_at or 0.0)
                quiet_s = time.time() - quiet_origin
                if quiet_s < self._settle_s:
                    changed = (
                        pending is None
                        or pending.get("trace_id") != trace_id
                        or pending.get("quiet_origin") != quiet_origin
                    )
                    pending = {
                        "trace_id": trace_id,
                        "received_at": received_at,
                        "quiet_origin": quiet_origin,
                        "status": trace.get("status"),
                        "root": trace.get("root_span_name"),
                        "spans": trace.get("span_count"),
                        "matched_by": trace.get("_matched_by"),
                    }
                    if changed:
                        logger.info(
                            "otlp trace candidate found, waiting for quiet window "
                            "run_id=%s sample_id=%s trace_id=%s root=%s spans=%s "
                            "status=%s matched_by=%s settle_s=%.1f quiet_s=%.2f",
                            self.run_id,
                            sample.id,
                            trace_id,
                            trace.get("root_span_name") or "-",
                            trace.get("span_count"),
                            trace.get("status"),
                            trace.get("_matched_by") or "-",
                            self._settle_s,
                            quiet_s,
                        )
                    trace = None
                else:
                    claimed = await self._claim_if_free(trace, sample)
                    if claimed is None:
                        logger.warning(
                            "otlp trace candidate was claimed by another run "
                            "run_id=%s sample_id=%s trace_id=%s",
                            self.run_id,
                            sample.id,
                            trace_id,
                        )
                        trace = None
                    else:
                        claimed["_matched_by"] = trace.get("_matched_by")
                        trace = claimed
                        logger.info(
                            "otlp trace settled and claimed run_id=%s sample_id=%s "
                            "trace_id=%s root=%s spans=%s status=%s quiet_s=%.2f",
                            self.run_id,
                            sample.id,
                            trace_id,
                            trace.get("root_span_name") or "-",
                            trace.get("span_count"),
                            trace.get("status"),
                            quiet_s,
                        )
            if trace is None and pending is not None and agent_finished:
                # A trace matched but more exported spans changed it to an
                # unacceptable status (e.g. HITL preview -> error).  If the
                # agent has finished and no later successful trace shows up
                # within the fallback grace period, fail fast instead of
                # blocking until the full wait timeout.
                current = await asyncio.to_thread(
                    self.store.get_otel_trace, pending["trace_id"]
                )
                if current is not None and not self._acceptable(current):
                    if pending_unacceptable_since is None:
                        pending_unacceptable_since = now
                    elif (
                        now - pending_unacceptable_since
                        >= self._fallback_after_s
                    ):
                        logger.error(
                            "matched trace became unacceptable and no later trace "
                            "arrived run_id=%s sample_id=%s trace_id=%s status=%s "
                            "waited_s=%.1f",
                            self.run_id,
                            sample.id,
                            pending["trace_id"],
                            current.get("status"),
                            now - pending_unacceptable_since,
                        )
                        break
                else:
                    pending_unacceptable_since = None
            if trace is not None:
                break
            if now >= deadline:
                break
            await asyncio.sleep(self.poll_interval_s)

        if trace is not None:
            set_trace_id(str(trace["trace_id"]))

        if trace is None:
            recent: list[dict[str, Any]] = []
            try:
                recent = await asyncio.to_thread(
                    self.store.list_otel_traces,
                    limit=20,
                    service_name=self.service_name or None,
                    since=wall_started,
                )
            except Exception:
                logger.exception(
                    "failed to inspect OTLP traces after correlation timeout "
                    "run_id=%s sample_id=%s",
                    self.run_id,
                    sample.id,
                )
            elapsed = asyncio.get_running_loop().time() - started_at
            agent_detail = agent_error or (runtime_info.get("_stderr") or "").strip()
            if pending is not None:
                # A candidate matched but never left the quiet window (or was
                # claimed elsewhere).  Report its *current* state so the log
                # distinguishes "not received" from "received but not settled".
                try:
                    current = await asyncio.to_thread(
                        self.store.get_otel_trace, pending["trace_id"]
                    )
                except Exception:  # noqa: BLE001 - diagnostics must not mask timeout
                    current = None
                if current is not None:
                    pending["status"] = current.get("status")
                    pending["spans"] = current.get("span_count")
                    pending["root"] = current.get("root_span_name")
                quiet_s = time.time() - float(
                    pending.get("quiet_origin") or pending["received_at"]
                )
                logger.error(
                    "otlp trace correlation timed out after candidate match "
                    "run_id=%s sample_id=%s service=%s trace_id=%s root=%s "
                    "spans=%s status=%s settle_s=%.1f quiet_s=%.2f elapsed_s=%.1f "
                    "matched_by=%s agent_error=%s",
                    self.run_id,
                    sample.id,
                    self.service_name or "-",
                    pending["trace_id"],
                    pending.get("root") or "-",
                    pending.get("spans"),
                    pending.get("status"),
                    self._settle_s,
                    quiet_s,
                    elapsed,
                    pending.get("matched_by") or "-",
                    agent_detail[-500:] if agent_detail else "-",
                )
                error_message = (
                    f"OTLP trace {pending['trace_id']} matched sample "
                    f"{sample.id!r} but was not accepted within {elapsed:.1f}s "
                    f"(settle_s={self._settle_s:.1f}, quiet_for={quiet_s:.2f}s, "
                    f"status={pending.get('status')!r}, root={pending.get('root')!r}, "
                    f"spans={pending.get('spans')})"
                )
                if agent_detail:
                    error_message += f"; agent command: {agent_detail[-500:]}"
            elif recent:
                received = ", ".join(
                    f"{item.get('trace_id')}({item.get('status')},"
                    f"{item.get('root_span_name')})"
                    for item in recent[:8]
                )
                logger.error(
                    "otlp trace correlation failed run_id=%s sample_id=%s "
                    "service=%s new_traces=%d candidates=%s fallback=%s "
                    "wait_for_status=%s elapsed_s=%.1f trace_ids=[%s] agent_error=%s",
                    self.run_id,
                    sample.id,
                    self.service_name or "-",
                    len(recent),
                    primary_candidates,
                    fallback_candidates,
                    self._wait_for_status,
                    elapsed,
                    received,
                    agent_detail[-500:] if agent_detail else "-",
                )
                error_message = (
                    f"received {len(recent)} OTLP trace(s) within {elapsed:.1f}s "
                    f"but none matched sample {sample.id!r} "
                    f"(candidates={primary_candidates!r}, "
                    f"fallback={fallback_candidates!r}, "
                    f"wait_for_status={self._wait_for_status}, "
                    f"trace_ids=[{received}])"
                )
                if agent_detail:
                    error_message += f"; agent command: {agent_detail[-500:]}"
            else:
                logger.error(
                    "otlp trace not received run_id=%s sample_id=%s service=%s "
                    "timeout_s=%.1f elapsed_s=%.1f agent_returncode=%s "
                    "agent_error=%s stderr=%s",
                    self.run_id,
                    sample.id,
                    self.service_name or "-",
                    self.wait_timeout_s,
                    elapsed,
                    runtime_info.get("_returncode"),
                    agent_error or "-",
                    (runtime_info.get("_stderr") or "").strip()[-500:] or "-",
                )
                error_message = (
                    f"no OTLP trace received for sample {sample.id!r} within "
                    f"{self.wait_timeout_s:.1f}s; agent_returncode="
                    f"{runtime_info.get('_returncode')}"
                )
                if agent_detail:
                    error_message += f"; agent command: {agent_detail[-500:]}"
            return TargetResult(
                sample_id=sample.id,
                status="timeout",
                error=error_message,
                trace=TargetTrace(),
            )

        trace_model = TargetTrace.from_otel_spans(
            str(trace["trace_id"]),
            trace.get("spans") or [],
            run_id=self.run_id,
            sample_id=sample.id,
            agent_name=self.name,
        )
        logger.info(
            "otlp trace correlated run_id=%s sample_id=%s trace_id=%s "
            "service=%s spans=%d status=%s duration_ms=%.1f matched_by=%s",
            self.run_id,
            sample.id,
            trace["trace_id"],
            trace.get("service_name") or "-",
            trace.get("span_count") or 0,
            trace.get("status"),
            float(trace.get("duration_ms") or 0.0),
            trace.get("_matched_by") or "-",
        )
        trace_model.metadata.update(
            {
                "service_name": trace.get("service_name"),
                "received_at": trace.get("received_at"),
                "span_count": trace.get("span_count"),
            }
        )
        prompt_tokens = sum(step.prompt_tokens for step in trace_model.steps)
        completion_tokens = sum(step.completion_tokens for step in trace_model.steps)
        status = "error" if trace.get("status") == "error" else "success"
        error: str | None = None
        if status == "error":
            error = (
                f"OTLP trace {trace['trace_id']} reported status=error "
                f"(root={trace.get('root_span_name')!r}, "
                f"spans={trace.get('span_count')}, matched_by="
                f"{trace.get('_matched_by') or '-'})"
            )
            logger.warning(
                "correlated trace reports error run_id=%s sample_id=%s "
                "trace_id=%s root=%s spans=%s matched_by=%s",
                self.run_id,
                sample.id,
                trace["trace_id"],
                trace.get("root_span_name") or "-",
                trace.get("span_count"),
                trace.get("_matched_by") or "-",
            )
        return TargetResult(
            sample_id=sample.id,
            output=trace_model.final_answer or "",
            trace=trace_model,
            status=status,
            error=error,
            latency_ms=float(trace.get("duration_ms") or 0.0),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=trace_model.total_cost(),
        )

    def _primary_candidates(self, sample: EvalSample) -> dict[str, str]:
        value = str(sample.id).strip()
        if not value:
            return {}
        return {self._sample_id_attribute: value}

    def _fallback_candidates(
        self, sample: EvalSample, runtime_info: dict[str, Any]
    ) -> dict[str, str]:
        values: set[str] = set()
        for key in self._metadata_keys:
            for source in (sample.metadata, runtime_info):
                value = source.get(key)
                if value is not None and not isinstance(value, (dict, list)):
                    text = str(value).strip()
                    if text:
                        values.add(text)
        return {
            attribute: value
            for attribute in self._fallback_attributes
            for value in values
        }

    async def _lookup_trace(
        self,
        explicit_trace_id: str | None,
        primary_candidates: dict[str, str],
        fallback_candidates: dict[str, str],
        started_at: float,
        sample: EvalSample,
        *,
        claim: bool = True,
        since: float | None = None,
    ) -> dict[str, Any] | None:
        store = self.store
        if explicit_trace_id:
            trace = await asyncio.to_thread(store.get_otel_trace, str(explicit_trace_id))
            if self._acceptable(trace):
                if claim:
                    await asyncio.to_thread(
                        store.claim_otel_trace,
                        str(explicit_trace_id),
                        run_id=self.run_id,
                        sample_id=sample.id,
                    )
                trace["_matched_by"] = "explicit_trace_id"
                return trace
            return None

        if self._correlation_mode == "claim":
            trace = await asyncio.to_thread(
                store.claim_next_otel_trace,
                run_id=self.run_id,
                sample_id=sample.id,
                service_name=self.service_name or None,
                since=since,
            )
            if trace is not None:
                trace["_matched_by"] = "claim"
            return trace

        if self._correlation_mode == "attribute":
            # Phase 1: exact sample id.  If a trace with this sample id exists
            # but is not acceptable yet (e.g. the HITL preview trace is marked
            # error), keep waiting for the later /resume trace instead of
            # falling back and risking a stale session match.
            primary_trace = await self._find_trace(primary_candidates, since=since)
            if primary_trace is not None:
                if not self._acceptable(primary_trace):
                    return None
                if not claim:
                    primary_trace["_matched_by"] = "sample_id"
                    return primary_trace
                claimed = await self._claim_if_free(primary_trace, sample)
                if claimed is not None:
                    claimed["_matched_by"] = "sample_id"
                return claimed

            # Phase 2: only after a grace period, fall back to session/thread.
            elapsed = asyncio.get_running_loop().time() - started_at
            if elapsed >= self._fallback_after_s:
                fallback_trace = await self._find_trace(
                    fallback_candidates, since=since
                )
                if fallback_trace is not None and self._acceptable(fallback_trace):
                    if not claim:
                        fallback_trace["_matched_by"] = "session_fallback"
                        return fallback_trace
                    claimed = await self._claim_if_free(fallback_trace, sample)
                    if claimed is not None:
                        claimed["_matched_by"] = "session_fallback"
                    return claimed

        if self._allow_claim_fallback:
            trace = await asyncio.to_thread(
                store.claim_next_otel_trace,
                run_id=self.run_id,
                sample_id=sample.id,
                service_name=self.service_name or None,
                since=since,
            )
            if trace is not None:
                trace["_matched_by"] = "claim_fallback"
            return trace
        return None

    async def _find_trace(
        self,
        candidates: dict[str, str],
        *,
        since: float | None = None,
    ) -> dict[str, Any] | None:
        if not candidates:
            return None
        return await asyncio.to_thread(
            self.store.find_otel_trace,
            candidates,
            service_name=self.service_name or None,
            run_id=self.run_id,
            status="ok" if self._wait_for_status == "ok" else None,
            since=since,
        )

    async def _claim_if_free(
        self, trace: dict[str, Any], sample: EvalSample
    ) -> dict[str, Any] | None:
        claimed = await asyncio.to_thread(
            self.store.claim_otel_trace,
            str(trace["trace_id"]),
            run_id=self.run_id,
            sample_id=sample.id,
        )
        if claimed or trace.get("claimed_by_run") in {None, "", self.run_id}:
            return trace
        return None

    def _acceptable(self, trace: dict[str, Any] | None) -> bool:
        if trace is None:
            return False
        return not (
            self._wait_for_status == "ok" and trace.get("status") != "ok"
        )

    async def _ensure_receiver(self) -> None:
        if self._receiver_checked or self._receiver is not None:
            return
        async with self._receiver_lock:
            if self._receiver_checked or self._receiver is not None:
                return
            self._receiver_checked = True
            if not self._receiver_cfg.get("auto_start", True):
                return
            from ..otlp import OtlpReceiver

            receiver = OtlpReceiver(
                self.store,
                host=str(self._receiver_cfg.get("host", "127.0.0.1")),
                port=int(self._receiver_cfg.get("port", 4318)),
                paths=self._receiver_cfg.get("paths"),
                auth_token=self._receiver_cfg.get("auth_token"),
                auth_header=str(self._receiver_cfg.get("auth_header", "authorization")),
                auth_scheme=str(self._receiver_cfg.get("auth_scheme", "Bearer")),
                max_body_bytes=int(
                    self._receiver_cfg.get("max_body_bytes", 32 * 1024 * 1024)
                ),
            )
            try:
                receiver.start()
            except OSError as exc:
                # An external receiver may already own the port; we still read
                # from the shared database, so this is not fatal.
                self._address_in_use = True
                logger.info(
                    "OTLP receiver not started (%s); assuming an external receiver", exc
                )
                self._receiver = None
                return
            self._receiver = receiver

    async def _run_agent_command(self, sample: EvalSample) -> dict[str, Any]:
        environment = os.environ.copy()
        environment.update(self.agent_env)
        environment.update(
            {
                "XIE_EVAL_SAMPLE_ID": sample.id,
                "XIE_EVAL_SAMPLE_INPUT": sample.input,
                "XIE_EVAL_SAMPLE_METADATA": json.dumps(
                    sample.metadata, ensure_ascii=False, default=str
                ),
                "XIE_EVAL_RUN_ID": self.run_id,
                "OTEL_SERVICE_NAME": self.service_name or self.name,
            }
        )
        endpoint = self._traces_endpoint()
        if endpoint:
            environment["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = endpoint
            base = endpoint.removesuffix("/v1/traces")
            environment.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", base)

        if isinstance(self.agent_command, list):
            command_repr = " ".join(str(part) for part in self.agent_command)
            process = await asyncio.create_subprocess_exec(
                *[str(part) for part in self.agent_command],
                cwd=self.agent_cwd or None,
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        else:
            command_repr = str(self.agent_command)
            process = await asyncio.create_subprocess_shell(
                command_repr,
                cwd=self.agent_cwd or None,
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

        command_started = time.time()
        logger.info(
            "agent command started run_id=%s sample_id=%s command=%s cwd=%s",
            self.run_id,
            sample.id,
            command_repr,
            self.agent_cwd or ".",
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=self.wait_timeout_s
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            logger.error(
                "agent command timed out run_id=%s sample_id=%s timeout_s=%.1f",
                self.run_id,
                sample.id,
                self.wait_timeout_s,
            )
            raise TimeoutError(
                f"agent command timed out after {self.wait_timeout_s:.1f}s"
            ) from None

        info = _parse_stdout_json(stdout)
        info["_stdout"] = stdout.decode("utf-8", errors="replace")
        info["_stderr"] = stderr.decode("utf-8", errors="replace")
        info["_returncode"] = process.returncode
        logger.info(
            "agent command finished run_id=%s sample_id=%s returncode=%s "
            "duration_s=%.2f session_id=%s thread_id=%s trace_id=%s stderr=%s",
            self.run_id,
            sample.id,
            process.returncode,
            time.time() - command_started,
            info.get("session_id") or "-",
            info.get("thread_id") or "-",
            info.get("trace_id") or "-",
            info["_stderr"].strip()[-500:] or "-",
        )
        if process.returncode:
            logger.error(
                "agent command exited with %s run_id=%s sample_id=%s stderr=%s",
                process.returncode,
                self.run_id,
                sample.id,
                info["_stderr"][-500:],
            )
        return info

    def _traces_endpoint(self) -> str:
        if self.endpoint:
            endpoint = self.endpoint.rstrip("/")
            return endpoint if endpoint.endswith("/traces") else endpoint + "/v1/traces"
        if self._receiver is not None:
            return self._receiver.base_url + "/v1/traces"
        if self._address_in_use:
            host = str(self._receiver_cfg.get("host", "127.0.0.1"))
            host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
            port = int(self._receiver_cfg.get("port", 4318))
            return f"http://{host}:{port}/v1/traces"
        return ""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        if self._receiver is not None:
            self._receiver.stop()
            self._receiver = None


def _parse_stdout_json(stdout: bytes) -> dict[str, Any]:
    """Read the last JSON object printed by an agent driver command."""
    text = stdout.decode("utf-8", errors="replace")
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return {}
