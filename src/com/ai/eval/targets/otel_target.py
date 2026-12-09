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
import uuid
from typing import Any

from ..domain import EvalSample, TargetResult, TargetTrace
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

    - ``db_path`` / ``receiver.db_path`` : SQLite database with received spans
    - ``receiver`` : host/port/paths/auth/auto_start settings
    - ``correlation`` : how traces map to samples
    - ``agent_command`` / ``agent_cwd`` / ``agent_env`` : optional trigger
    - ``wait_timeout_s`` / ``poll_interval_s``

    ``agent_runner`` (programmatic) is still supported in buffer mode.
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
        self._owns_store = False
        self._receiver: Any = None
        self._receiver_checked = False
        self._receiver_lock = asyncio.Lock()
        self._address_in_use = False
        if self.mode == "collector" and self.store is None:
            db_path = options.get("db_path") or receiver_cfg.get("db_path")
            if db_path:
                from ..storage import SQLiteStore

                self.store = SQLiteStore(db_path)
                self._owns_store = True

    # ------------------------------------------------------------------
    # Store attachment
    # ------------------------------------------------------------------

    def attach_store(self, store: Any) -> None:
        # Respect an explicit otel.db_path / receiver.db_path: the receiver
        # writes there, so the query side must use that database as well.
        if self.store is not None:
            return
        self.store = store
        self._owns_store = False

    # ------------------------------------------------------------------
    # Buffer mode
    # ------------------------------------------------------------------

    async def run(self, sample: EvalSample) -> TargetResult:
        if self.mode == "collector":
            return await self._run_collector(sample)
        return await self._run_buffer(sample)

    async def _run_buffer(self, sample: EvalSample) -> TargetResult:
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

    # ------------------------------------------------------------------
    # Collector mode
    # ------------------------------------------------------------------

    async def _run_collector(self, sample: EvalSample) -> TargetResult:
        if self.store is None or not hasattr(self.store, "get_otel_trace"):
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error=(
                    "otel collector mode requires a trace store; set otel.db_path "
                    "or run through EvalPlatform"
                ),
                trace=TargetTrace(),
            )

        await self._ensure_receiver()

        started_at = asyncio.get_running_loop().time()
        runtime_info: dict[str, Any] = {}
        agent_error: str | None = None
        if self.agent_command:
            try:
                runtime_info = await self._run_agent_command(sample)
            except Exception as exc:  # noqa: BLE001 - surfaced if no trace arrives
                agent_error = f"{type(exc).__name__}: {exc}"

        explicit_trace_id = (
            runtime_info.get("trace_id")
            or sample.metadata.get("trace_id")
            or sample.metadata.get("otel_trace_id")
        )
        primary_candidates = self._primary_candidates(sample)
        fallback_candidates = self._fallback_candidates(sample, runtime_info)
        deadline = started_at + self.wait_timeout_s
        trace: dict[str, Any] | None = None

        while True:
            trace = await self._lookup_trace(
                explicit_trace_id,
                primary_candidates,
                fallback_candidates,
                started_at,
                sample,
            )
            if trace is not None:
                break
            if asyncio.get_running_loop().time() >= deadline:
                break
            await asyncio.sleep(self.poll_interval_s)

        if trace is None:
            detail = agent_error or (runtime_info.get("_stderr") or "").strip()
            return TargetResult(
                sample_id=sample.id,
                status="timeout",
                error=(
                    f"no OTLP trace received for sample {sample.id!r} within "
                    f"{self.wait_timeout_s:.1f}s"
                    + (f"; agent command: {detail[-500:]}" if detail else "")
                ),
                trace=TargetTrace(),
            )

        trace_model = TargetTrace.from_otel_spans(
            str(trace["trace_id"]),
            trace.get("spans") or [],
            run_id=self.run_id,
            sample_id=sample.id,
            agent_name=self.name,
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
        return TargetResult(
            sample_id=sample.id,
            output=trace_model.final_answer or "",
            trace=trace_model,
            status=status,
            error=None if status == "success" else "trace reported an error",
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
    ) -> dict[str, Any] | None:
        store = self.store
        if explicit_trace_id:
            trace = await asyncio.to_thread(store.get_otel_trace, str(explicit_trace_id))
            if self._acceptable(trace):
                await asyncio.to_thread(
                    store.claim_otel_trace,
                    str(explicit_trace_id),
                    run_id=self.run_id,
                    sample_id=sample.id,
                )
                return trace
            return None

        if self._correlation_mode == "claim":
            return await asyncio.to_thread(
                store.claim_next_otel_trace,
                run_id=self.run_id,
                sample_id=sample.id,
                service_name=self.service_name or None,
            )

        if self._correlation_mode == "attribute":
            # Phase 1: exact sample id.  If a trace with this sample id exists
            # but is not acceptable yet (e.g. the HITL preview trace is marked
            # error), keep waiting for the later /resume trace instead of
            # falling back and risking a stale session match.
            primary_trace = await self._find_trace(primary_candidates)
            if primary_trace is not None:
                if not self._acceptable(primary_trace):
                    return None
                return await self._claim_if_free(primary_trace, sample)

            # Phase 2: only after a grace period, fall back to session/thread.
            elapsed = asyncio.get_running_loop().time() - started_at
            if elapsed >= self._fallback_after_s:
                fallback_trace = await self._find_trace(fallback_candidates)
                if fallback_trace is not None and self._acceptable(fallback_trace):
                    return await self._claim_if_free(fallback_trace, sample)

        if self._allow_claim_fallback:
            return await asyncio.to_thread(
                store.claim_next_otel_trace,
                run_id=self.run_id,
                sample_id=sample.id,
                service_name=self.service_name or None,
            )
        return None

    async def _find_trace(
        self, candidates: dict[str, str]
    ) -> dict[str, Any] | None:
        if not candidates:
            return None
        return await asyncio.to_thread(
            self.store.find_otel_trace,
            candidates,
            service_name=self.service_name or None,
            run_id=self.run_id,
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
        if self.store is not None and getattr(self.store, "path", None):
            environment["XIE_EVAL_DB_PATH"] = str(self.store.path)
        endpoint = self._traces_endpoint()
        if endpoint:
            environment["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] = endpoint
            base = endpoint.removesuffix("/v1/traces")
            environment.setdefault("OTEL_EXPORTER_OTLP_ENDPOINT", base)

        if isinstance(self.agent_command, list):
            process = await asyncio.create_subprocess_exec(
                *[str(part) for part in self.agent_command],
                cwd=self.agent_cwd or None,
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        else:
            process = await asyncio.create_subprocess_shell(
                str(self.agent_command),
                cwd=self.agent_cwd or None,
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=self.wait_timeout_s
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise TimeoutError(
                f"agent command timed out after {self.wait_timeout_s:.1f}s"
            ) from None

        info = _parse_stdout_json(stdout)
        info["_stdout"] = stdout.decode("utf-8", errors="replace")
        info["_stderr"] = stderr.decode("utf-8", errors="replace")
        info["_returncode"] = process.returncode
        if process.returncode:
            logger.warning(
                "agent command exited with %s: %s",
                process.returncode,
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
        if self._owns_store and self.store is not None:
            self.store.close()
            self.store = None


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
