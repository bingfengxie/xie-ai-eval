"""OpenTelemetry / OpenInference-aligned Trace model and AgentRunResult."""

from __future__ import annotations

import json
import time
from typing import Any

from pydantic import BaseModel, Field

from .hitl import HitlInfo
from .status import SampleStatus

# ---------------------------------------------------------------------------
# OpenInference span kinds (10 kinds standardised by the community)
# https://arize-ai.github.io/openinference/spec/semantic_conventions.html
# ---------------------------------------------------------------------------

SPAN_KINDS = {
    "LLM",
    "EMBEDDING",
    "CHAIN",
    "RETRIEVER",
    "RERANKER",
    "TOOL",
    "AGENT",
    "GUARDRAIL",
    "EVALUATOR",
    "PROMPT",
}


class TranscriptStep(BaseModel):
    """One step inside an Agent run. Aligns with an OpenTelemetry span."""

    step_id: str                                    # span_id (unique per step)
    parent_step_id: str | None = None               # parent_span_id (call-chain)
    kind: str                                       # OpenInference span kind
    name: str                                       # e.g. "gpt-4o-chat", "calculator"
    input: Any = None
    output: Any = None
    start_time: float = Field(default_factory=lambda: time.time() * 1e9)  # ns
    duration_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class Transcript(BaseModel):
    """Full execution trace for one sample run of one Agent.

    Spans arrive either from an OpenTelemetry collector or from an HTTP Agent
    response that returned intermediate steps.  This model converts them into
    a flat ``steps`` list plus the agent's final answer.
    """

    run_id: str = ""
    sample_id: str = ""
    agent_name: str = ""
    trace_id: str = ""
    steps: list[TranscriptStep] = Field(default_factory=list)
    final_answer: str | None = None
    raw_spans: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    # ------------------------------------------------------------------
    # Convenience methods
    # ------------------------------------------------------------------

    def add_step(
        self,
        kind: str,
        *,
        name: str,
        step_id: str | None = None,
        parent_step_id: str | None = None,
        input: Any = None,
        output: Any = None,
        duration_ms: float = 0.0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        error: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> TranscriptStep:
        sid = step_id or f"step-{len(self.steps)}-{id(self)}"
        step = TranscriptStep(
            step_id=sid,
            parent_step_id=parent_step_id,
            kind=kind,
            name=name,
            input=input,
            output=output,
            duration_ms=duration_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            error=error,
            attributes=attributes or {},
        )
        self.steps.append(step)
        return step

    def llm_steps(self) -> list[TranscriptStep]:
        return [s for s in self.steps if s.kind == "LLM"]

    def tool_steps(self) -> list[TranscriptStep]:
        return [s for s in self.steps if s.kind == "TOOL"]

    def total_tokens(self) -> int:
        return sum(s.total_tokens for s in self.steps)

    def total_cost(self) -> float:
        return sum(s.cost_usd for s in self.steps)

    # ------------------------------------------------------------------
    # Constructors from external data
    # ------------------------------------------------------------------

    @classmethod
    def from_otel_spans(
        cls,
        trace_id: str,
        spans: list[dict[str, Any]],
        *,
        run_id: str = "",
        sample_id: str = "",
        agent_name: str = "",
    ) -> Transcript:
        """Build a Transcript from raw OTel span dicts.

        Each span dict is expected to follow the OpenTelemetry collector's JSON
        wire format: has ``span_id``, ``parent_span_id``, ``attributes`` etc.
        We look for OpenInference semantic conventions inside ``attributes`` to
        derive ``kind``.
        """
        trace = cls(
            run_id=run_id,
            sample_id=sample_id,
            agent_name=agent_name,
            trace_id=trace_id,
            raw_spans=spans,
        )

        # Pass 1: build TranscriptStep per span
        for span in spans:
            attrs: dict[str, Any] = span.get("attributes", {}) or {}
            kind = _detect_kind(attrs)

            sid = span.get("span_id") or f"span-{len(trace.steps)}"
            psid = span.get("parent_span_id")

            # Timing: OTel encodes start_time_unix_nano & end_time_unix_nano
            start_ns = int(span.get("start_time_unix_nano") or 0)
            end_ns = int(span.get("end_time_unix_nano") or start_ns)
            duration_ms = (end_ns - start_ns) / 1e6

            prompt_tokens = _first_int(
                attrs,
                "gen_ai.prompt_tokens",
                "gen_ai.usage.input_tokens",
                "gen_ai.usage.prompt_tokens",
                "llm.token_count.prompt",
            )
            completion_tokens = _first_int(
                attrs,
                "gen_ai.completion_tokens",
                "gen_ai.usage.output_tokens",
                "gen_ai.usage.completion_tokens",
                "llm.token_count.completion",
            )

            step = TranscriptStep(
                step_id=sid,
                parent_step_id=psid or None,
                kind=kind,
                name=_span_name(span, attrs, kind),
                start_time=start_ns,
                duration_ms=duration_ms,
                input=_pick_input(attrs),
                output=_pick_output(attrs),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                error=span.get("status", {}).get("message") or None,
                attributes=attrs,
            )
            step.total_tokens = step.prompt_tokens + step.completion_tokens
            trace.steps.append(step)

        # Pass 2: extract final answer from last LLM / AGENT step output
        trace.final_answer = _derive_final_answer(trace.steps)

        return trace

    @classmethod
    def from_http_response(
        cls,
        trace_id: str,
        response: dict[str, Any],
        *,
        final_answer: str | None = None,
        steps_path: str | None = None,
        step_mapping: dict[str, Any] | None = None,
        run_id: str = "",
        sample_id: str = "",
        agent_name: str = "",
    ) -> Transcript:
        """Build a Transcript from an HTTP Agent response (e.g. Coze, Dify).

        ``steps_path`` is a dotted / JSONPath-style key into ``response`` under
        which intermediate steps sit.  ``step_mapping`` tells us how each
        step dict's fields map onto a TranscriptStep (kind, name, input, output,
        latency).  Both are optional — when omitted we produce a single step.
        """
        trace = cls(
            run_id=run_id,
            sample_id=sample_id,
            agent_name=agent_name,
            trace_id=trace_id,
            raw_spans=[],
        )

        sid_root = f"http-root-{trace_id[:8]}"
        root_step = TranscriptStep(
            step_id=sid_root,
            parent_step_id=None,
            kind="AGENT",
            name=agent_name or "http-agent",
            input=response.get("_request") if isinstance(response.get("_request"), dict) else None,
            output=final_answer,
        )
        trace.steps.append(root_step)

        # Optional: parse intermediate steps from response
        if steps_path and step_mapping:
            raw_steps = _jsonpath_get(response, steps_path)
            if isinstance(raw_steps, list):
                for idx, raw in enumerate(raw_steps):
                    if not isinstance(raw, dict):
                        continue
                    sid = f"step-{idx}-{trace_id[:8]}"
                    kind = _jsonpath_get(raw, step_mapping.get("step_type_path", "$.type"))
                    step = TranscriptStep(
                        step_id=sid,
                        parent_step_id=sid_root,
                        kind=str(kind).upper() if kind else "TOOL",
                        name=_jsonpath_get(raw, step_mapping.get("name_path", "$.name")),
                        input=_jsonpath_get(raw, step_mapping.get("input_path", "$.input")),
                        output=_jsonpath_get(raw, step_mapping.get("output_path", "$.output")),
                        duration_ms=float(_jsonpath_get(raw, step_mapping.get("latency_path", "$.duration_ms")) or 0),
                    )
                    trace.steps.append(step)

        trace.final_answer = final_answer
        return trace


# Temporary compatibility aliases (removed in the contract ticket).
TraceStep = TranscriptStep
TargetTrace = Transcript

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_KIND_ALIASES = {
    "FUNCTION": "TOOL",
    "FUNCTIONCALL": "TOOL",
    "TOOLCALL": "TOOL",
    "CHAT": "LLM",
    "COMPLETION": "LLM",
    "RUN": "CHAIN",
    "GRAPH": "CHAIN",
    "WORKFLOW": "CHAIN",
    "PIPELINE": "CHAIN",
}


def _detect_kind(attrs: dict[str, Any]) -> str:
    """Read the span kind from OpenInference, GenAI or LangSmith attributes."""

    raw = (
        attrs.get("openinference.span.kind")
        or attrs.get("gen_ai.span.kind")
        or attrs.get("span.kind")
        or attrs.get("langsmith.span.kind")
        or attrs.get("langsmith.run_type")
    )
    if raw is None:
        return "AGENT"
    kind = str(raw).upper().replace("_", "").replace("-", "").replace(" ", "")
    return _KIND_ALIASES.get(kind, kind or "AGENT")


def _span_name(span: dict[str, Any], attrs: dict[str, Any], kind: str) -> str:
    if kind == "TOOL":
        for key in ("gen_ai.tool.name", "tool.name", "langsmith.trace.name"):
            if attrs.get(key):
                return str(attrs[key])
    return str(
        span.get("name")
        or attrs.get("langsmith.trace.name")
        or attrs.get("gen_ai.operation.name")
        or kind
    )


def _first_int(attrs: dict[str, Any], *keys: str) -> int:
    for key in keys:
        value = attrs.get(key)
        if value is None:
            continue
        try:
            return int(value)
        except (TypeError, ValueError):
            continue
    return 0


def _maybe_json(value: Any) -> Any:
    """Parse JSON-encoded strings emitted by LangSmith / OTel exporters."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _pick_input(attrs: dict[str, Any]) -> Any:
    """Best-effort extraction of an LLM / tool step input from OTel attrs."""
    for key in (
        "gen_ai.prompt",
        "gen_ai.input",
        "llm.input_messages",
        "tool.input",
        "input",
    ):
        if key in attrs and attrs[key] is not None:
            return _maybe_json(attrs[key])
    return None


def _pick_output(attrs: dict[str, Any]) -> Any:
    for key in (
        "gen_ai.completion",
        "gen_ai.output",
        "llm.output_messages",
        "tool.output",
        "output",
    ):
        if key in attrs and attrs[key] is not None:
            return _maybe_json(attrs[key])
    return None


def _derive_final_answer(steps: list[TranscriptStep]) -> str | None:
    """Pick the agent's final textual answer from the last LLM / AGENT / CHAIN step."""

    for kinds in (("LLM",), ("AGENT",), ("CHAIN",)):
        candidates = [step for step in steps if step.kind in kinds]
        candidates.sort(key=lambda step: step.start_time)
        for step in reversed(candidates):
            text = _extract_text(step.output)
            if text:
                return text
    return None


def _extract_text(value: Any) -> str | None:
    value = _maybe_json(value)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, dict):
        for key in (
            "content",
            "text",
            "answer",
            "final_answer",
            "output",
            "result",
            "response",
        ):
            if key in value:
                text = _extract_text(value[key])
                if text:
                    return text
        choices = value.get("choices")
        if isinstance(choices, list):
            for choice in reversed(choices):
                if isinstance(choice, dict):
                    text = _extract_text(choice.get("message") or choice)
                    if text:
                        return text
        messages = value.get("messages")
        if isinstance(messages, list):
            text = _extract_from_messages(messages)
            if text:
                return text
        generations = value.get("generations")
        if isinstance(generations, list):
            for generation in reversed(generations):
                text = _extract_text(generation)
                if text:
                    return text
        return None
    if isinstance(value, list):
        text = _extract_from_messages(value)
        if text:
            return text
        for item in reversed(value):
            text = _extract_text(item)
            if text:
                return text
    return None


def _extract_from_messages(messages: list[Any]) -> str | None:
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or message.get("type") or "").lower()
        if role in {"assistant", "ai", "model"}:
            text = _extract_text(message.get("content", message))
            if text:
                return text
    for message in reversed(messages):
        if isinstance(message, dict):
            text = _extract_text(message.get("content", message))
            if text:
                return text
        elif isinstance(message, str):
            text = message.strip()
            if text:
                return text
    return None



def _jsonpath_get(obj: Any, path: str) -> Any:
    """Tiny JSONPath-lite supporting ``$.a.b[0].c`` syntax."""
    if not path or not path.startswith("$"):
        return obj
    cur = obj
    # strip leading "$"
    path = path[1:]
    i = 0
    while i < len(path) and cur is not None:
        ch = path[i]
        if ch == ".":
            i += 1
            end = i
            while end < len(path) and path[end] not in "[.":
                end += 1
            key = path[i:end]
            if isinstance(cur, dict):
                cur = cur.get(key)
            else:
                return None
            i = end
        elif ch == "[":
            bracket = path.find("]", i)
            if bracket < 0:
                return None
            idx_str = path[i + 1 : bracket]
            try:
                idx = int(idx_str)
            except ValueError:
                return None
            if isinstance(cur, list) and 0 <= idx < len(cur):
                cur = cur[idx]
            else:
                return None
            i = bracket + 1
        else:
            return None
    return cur


class AgentRunResult(BaseModel):
    """Outcome of running one sample through the system under test."""

    sample_id: str
    output: str = ""
    trace: Transcript = Field(default_factory=Transcript)
    status: SampleStatus = "success"
    error: str | None = None
    attempts: int = 1
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    # Latest interaction (convenience) plus the full ordered HITL chain.
    hitl: HitlInfo | None = None
    hitl_chain: list[HitlInfo] = Field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.status == "success"

# Temporary compatibility alias (removed in the contract ticket).
TargetResult = AgentRunResult
