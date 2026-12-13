"""HITL trace recognition and business-flow chain reconstruction.

HITL is modeled as an ordered chain of interactions, not a single trace:
a sample may pause on one write batch, resume, and pause again on another.
Each interaction has a ``preview_trace_id`` (the trace containing the
interrupt) and, once resolved, a ``final_trace_id`` (the ``/resume`` trace).
The same trace can be the final of one interaction and the preview of the next.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

from .domain import HitlInfo, HitlState


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or "").strip().lower() in {"true", "1", "yes", "y"}


def _json_load(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _first_match(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text)
    return match.group(1) if match else None


def span_attr(trace: dict[str, Any] | None, key: str) -> str | None:
    if not trace:
        return None
    for span in trace.get("spans") or []:
        value = (span.get("attributes") or {}).get(key)
        if value not in (None, ""):
            if isinstance(value, list):
                return ",".join(str(item) for item in value)
            return str(value)
    return None


def _tool_calls_from_attrs(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    raw = _json_load(attrs.get("langsmith.metadata.tool_args"))
    calls: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = item.get("tool") or item.get("name")
            if name:
                calls.append(
                    {"name": str(name), "args": item.get("args") or {}}
                )
    if calls:
        return calls
    write_tools = _json_load(attrs.get("langsmith.metadata.write_tools"))
    if isinstance(write_tools, list):
        return [{"name": str(name), "args": {}} for name in write_tools]
    if isinstance(write_tools, str) and write_tools:
        return [{"name": write_tools, "args": {}}]
    return []


def _action_from_tools(tool_calls: list[dict[str, Any]]) -> str | None:
    for call in tool_calls:
        name = str(call.get("name") or "").lower()
        if "delete" in name:
            return "delete"
        if "update" in name:
            return "update"
        if "create" in name:
            return "create"
    return None


def extract_interrupts(trace: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return every LangGraph interrupt signal found in one trace."""

    if not trace:
        return []
    signals: list[dict[str, Any]] = []
    for span in trace.get("spans") or []:
        attrs = span.get("attributes") or {}
        if not _truthy(attrs.get("langsmith.metadata.hitl_required")):
            continue
        events = span.get("events") or []
        text = "\n".join(
            str((event.get("attributes") or {}).get("exception.message") or "")
            for event in events
            if isinstance(event, dict)
        )
        if "GraphInterrupt" not in text and "Interrupt(value" not in text:
            continue
        tool_calls = _tool_calls_from_attrs(attrs)
        signals.append(
            {
                "action": _first_match(r"'action':\s*'([^']+)'", text)
                or _action_from_tools(tool_calls),
                "tool_calls": tool_calls,
                "confirm_prompt": _first_match(
                    r"'confirm_prompt':\s*'([^']*)'", text
                ),
                "interrupt_id": _first_match(r"id='([^']+)'", text),
                "session_id": span_attr(
                    trace, "langsmith.metadata.session_id"
                ),
                "thread_id": span_attr(
                    trace, "langsmith.metadata.thread_id"
                ),
            }
        )
    return signals


def hitl_verdict(trace: dict[str, Any] | None) -> str | None:
    if not trace:
        return None
    for span in trace.get("spans") or []:
        attrs = span.get("attributes") or {}
        for key in (
            "langsmith.metadata.hitl_verdict",
            "langsmith.metadata.hitl.decision",
        ):
            value = attrs.get(key)
            if value not in (None, ""):
                return str(value)
    return None


def is_resume_trace(trace: dict[str, Any] | None) -> bool:
    if not trace:
        return False
    root = str(trace.get("root_span_name") or "")
    if "resume" in root.lower():
        return True
    for span in trace.get("spans") or []:
        attrs = span.get("attributes") or {}
        turn_kind = str(
            attrs.get("langsmith.metadata.turn_kind") or ""
        ).lower()
        if turn_kind == "resume":
            return True
    return hitl_verdict(trace) is not None


def hitl_from_driver(runtime_info: dict[str, Any]) -> HitlInfo | None:
    """Fallback interaction info from the driver's stdout JSON."""

    raw = runtime_info.get("hitl")
    if not isinstance(raw, dict):
        return None
    state = str(raw.get("state") or "").strip().lower()
    if state in {"", "none"}:
        return None
    rounds = raw.get("rounds")
    if isinstance(rounds, list) and rounds:
        latest = rounds[-1] if isinstance(rounds[-1], dict) else {}
        state = str(raw.get("state") or latest.get("state") or state)
    else:
        latest = {}
    if state in {"awaiting_confirmation", "pending", "deferred"}:
        mapped: HitlState = "awaiting_confirmation"
    elif state in {"approved", "cancelled", "expired"}:
        mapped = state  # type: ignore[assignment]
    else:
        mapped = "awaiting_confirmation"
    payload = raw.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("payload"), dict):
        payload = payload["payload"]
    if not isinstance(payload, dict):
        payload = latest.get("payload") if isinstance(latest, dict) else {}
    payload = payload if isinstance(payload, dict) else {}
    tool_calls = payload.get("tool_calls")
    if not isinstance(tool_calls, list):
        tool_calls = []
    interrupt_id = payload.get("id")
    return HitlInfo(
        state=mapped,
        action=payload.get("action"),
        tool_calls=tool_calls,
        confirm_prompt=payload.get("confirm_prompt"),
        interrupt_ids=[str(interrupt_id)] if interrupt_id else [],
        session_id=payload.get("session_id")
        or runtime_info.get("session_id"),
        thread_id=payload.get("thread_id") or runtime_info.get("thread_id"),
        received_at=time.time(),
    )


def _merge_signals(signals: list[dict[str, Any]]) -> dict[str, Any]:
    tool_calls: list[dict[str, Any]] = []
    seen_calls: set[str] = set()
    interrupt_ids: list[str] = []
    action = None
    confirm_prompt = None
    session_id = None
    thread_id = None
    for signal in signals:
        if action is None and signal.get("action"):
            action = signal["action"]
        if confirm_prompt is None and signal.get("confirm_prompt"):
            confirm_prompt = signal["confirm_prompt"]
        session_id = session_id or signal.get("session_id")
        thread_id = thread_id or signal.get("thread_id")
        interrupt_id = signal.get("interrupt_id")
        if interrupt_id and str(interrupt_id) not in interrupt_ids:
            interrupt_ids.append(str(interrupt_id))
        for call in signal.get("tool_calls") or []:
            key = json.dumps(call, sort_keys=True, ensure_ascii=False, default=str)
            if key not in seen_calls:
                seen_calls.add(key)
                tool_calls.append(call)
    return {
        "action": action,
        "tool_calls": tool_calls,
        "confirm_prompt": confirm_prompt,
        "interrupt_ids": interrupt_ids,
        "session_id": session_id,
        "thread_id": thread_id,
    }


def _trace_seconds(trace: dict[str, Any], *, end: bool = False) -> float:
    key = "end_time_unix_nano" if end else "start_time_unix_nano"
    value = trace.get(key)
    if value:
        return float(value) / 1e9
    return float(trace.get("received_at") or time.time())


def build_hitl_chain(traces: list[dict[str, Any]]) -> list[HitlInfo]:
    """Reconstruct the ordered HITL interactions from a sample's traces.

    Ordering uses trace start time (business time), so out-of-order OTLP
    arrival does not change the chain.  One trace can close the previous
    interaction and open the next one when a resume turn interrupts again.
    """

    ordered = sorted(
        traces,
        key=lambda trace: (
            int(trace.get("start_time_unix_nano") or 0),
            float(trace.get("received_at") or 0.0),
        ),
    )
    chain: list[HitlInfo] = []
    open_hitl: HitlInfo | None = None
    last_trace_id: str | None = None

    def append(interaction: HitlInfo) -> None:
        interaction.seq = len(chain) + 1
        chain.append(interaction)

    for trace in ordered:
        trace_id = str(trace.get("trace_id") or "")
        if not trace_id:
            continue
        signals = extract_interrupts(trace)
        verdict = hitl_verdict(trace)
        start = _trace_seconds(trace)
        end = _trace_seconds(trace, end=True)

        if verdict and open_hitl is not None:
            open_hitl.final_trace_id = trace_id
            open_hitl.state = (
                "cancelled"
                if verdict.strip().lower().startswith("cancel")
                else "approved"
            )
            open_hitl.decided_at = end
            append(open_hitl)
            open_hitl = None
        elif verdict and open_hitl is None:
            # A resume trace without its preview (lost/delayed interrupt
            # trace): link it to the immediately preceding flow trace.
            append(
                HitlInfo(
                    state=(
                        "cancelled"
                        if verdict.strip().lower().startswith("cancel")
                        else "approved"
                    ),
                    previous_trace_id=last_trace_id,
                    preview_trace_id=last_trace_id,
                    final_trace_id=trace_id,
                    inferred=True,
                    reason=(
                        "preview interrupt trace missing; linked to the "
                        "preceding flow trace"
                    ),
                    received_at=start,
                    decided_at=end,
                )
            )

        if signals:
            if open_hitl is not None:
                # Two previews without a resolution: keep the earlier one
                # pending instead of overwriting it.
                append(open_hitl)
                open_hitl = None
            merged = _merge_signals(signals)
            open_hitl = HitlInfo(
                state="awaiting_confirmation",
                action=merged["action"],
                tool_calls=merged["tool_calls"],
                confirm_prompt=merged["confirm_prompt"],
                previous_trace_id=last_trace_id,
                preview_trace_id=trace_id,
                interrupt_ids=merged["interrupt_ids"],
                session_id=merged["session_id"],
                thread_id=merged["thread_id"],
                received_at=start,
            )

        last_trace_id = trace_id

    if open_hitl is not None:
        append(open_hitl)

    for index, interaction in enumerate(chain, start=1):
        interaction.seq = index
    return chain


def latest_hitl(chain: list[HitlInfo]) -> HitlInfo | None:
    return chain[-1] if chain else None


def aggregate_hitl_state(chain: list[HitlInfo]) -> HitlState | None:
    if not chain:
        return None
    if any(item.state == "awaiting_confirmation" for item in chain):
        return "awaiting_confirmation"
    if any(item.state == "expired" for item in chain):
        return "expired"
    # The last decision describes where the business flow ended; an earlier
    # cancelled write may have been followed by a later approved one.
    return chain[-1].state
