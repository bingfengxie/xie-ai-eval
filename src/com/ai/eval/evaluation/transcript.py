"""Build Transcript objects from stored spans and extract natural-trace inputs."""

from __future__ import annotations

import json
from typing import Any

from ..domain.trace import Transcript, TranscriptStep


def span_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    """Convert a stored span row into the shape Transcript.from_otel_spans expects."""
    return {
        "trace_id": row.get("trace_id") or "",
        "span_id": row.get("span_id") or "",
        "parent_span_id": row.get("parent_span_id"),
        "name": row.get("name") or "",
        "start_time_unix_nano": int(row.get("start_time_unix_nano") or 0),
        "end_time_unix_nano": int(row.get("end_time_unix_nano") or 0),
        "attributes": row.get("attributes") or {},
        "resource": row.get("resource") or {},
        "status": {
            "code": row.get("status_code") or 0,
            "message": row.get("status_message") or "",
        },
        "events": row.get("events") or [],
    }


def build_transcript(
    span_rows: list[dict[str, Any]],
    *,
    run_id: Any = "",
    trial_id: Any = "",
    agent_name: str = "",
) -> Transcript:
    ordered = sorted(
        span_rows,
        key=lambda row: (
            int(row.get("start_time_unix_nano") or 0),
            str(row.get("span_id") or ""),
        ),
    )
    spans = [span_row_to_dict(row) for row in ordered]
    trace_id = str(ordered[0].get("trace_id") or "") if ordered else ""
    return Transcript.from_otel_spans(
        trace_id,
        spans,
        run_id=str(run_id),
        trial_id=str(trial_id),
        agent_name=agent_name,
    )


def _decode_json(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _content_text(content: Any) -> str | None:
    content = _decode_json(content)
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        joined = "\n".join(part for part in parts if part.strip()).strip()
        return joined or None
    if isinstance(content, dict):
        for key in ("text", "content", "message"):
            if key in content:
                text = _content_text(content[key])
                if text:
                    return text
    return None


def _find_user_message(value: Any) -> str | None:
    value = _decode_json(value)
    if isinstance(value, list):
        for item in value:
            text = _find_user_message(item)
            if text:
                return text
        return None
    if isinstance(value, dict):
        role = str(value.get("role") or value.get("type") or "").lower()
        if role in {"user", "human"}:
            text = _content_text(value.get("content", value.get("text", value)))
            if text:
                return text
        for key in ("messages", "input", "inputs", "prompt"):
            if key in value:
                text = _find_user_message(value[key])
                if text:
                    return text
        return None
    if isinstance(value, str):
        return value.strip() or None
    return None


def extract_first_user_input(transcript: Transcript) -> str:
    """Best-effort extraction of the first user input from a transcript."""
    for step in sorted(transcript.steps, key=lambda s: s.start_time):
        if step.kind in {"LLM", "AGENT"} and step.input is not None:
            text = _find_user_message(step.input)
            if text:
                return text
    return ""


def step_to_dict(step: TranscriptStep) -> dict[str, Any]:
    return {
        "step_id": step.step_id,
        "parent_step_id": step.parent_step_id,
        "kind": step.kind,
        "name": step.name,
        "input": step.input,
        "output": step.output,
        "start_time": step.start_time,
        "duration_ms": step.duration_ms,
        "error": step.error,
        "prompt_tokens": step.prompt_tokens,
        "completion_tokens": step.completion_tokens,
        "total_tokens": step.total_tokens,
        "cost_usd": step.cost_usd,
        "attributes": step.attributes,
    }


def context_step(step: TranscriptStep) -> dict[str, Any]:
    """Shape passed to deterministic_tests scripts (design doc 8.2 #6)."""
    return {
        "step_id": step.step_id,
        "parent_step_id": step.parent_step_id,
        "kind": step.kind,
        "name": step.name,
        "input": step.input,
        "output": step.output,
        "duration_ms": step.duration_ms,
        "error": step.error,
        "prompt_tokens": step.prompt_tokens,
        "completion_tokens": step.completion_tokens,
        "total_tokens": step.total_tokens,
        "cost_usd": step.cost_usd,
    }
