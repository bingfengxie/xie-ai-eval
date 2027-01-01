"""Shared fixtures/builders for tests."""

from __future__ import annotations

import copy
import itertools
from typing import Any

from com.ai.eval.core.db import Database
from com.ai.eval.run import service as run_service
from com.ai.eval.suite import service as suite_service

_counter = itertools.count(1)


def unique_code(prefix: str = "sys") -> str:
    return f"{prefix}-{next(_counter)}"


def make_system(db: Database, code: str | None = None, **overrides: Any) -> dict[str, Any]:
    payload = {
        "code": code or unique_code(),
        "description": "test system",
        "state": "enabled",
        "base_url": "http://127.0.0.1:8088",
        "tenant": "default",
        "username": "admin",
        "password": "secret",
        "timeout_s": 30,
    }
    payload.update(overrides)
    return suite_service.create_target_system(db, payload)


def simple_task(
    task_id: str = "t1",
    *,
    kinds: list[str] | None = None,
    input_text: str = "do something {{run_id}}",
    confirmation: list[str] | str | None = None,
    graders: dict[str, Any] | None = None,
) -> dict[str, Any]:
    task: dict[str, Any] = {
        "id": task_id,
        "kinds": kinds or ["capability"],
        "input": input_text,
        "graders": graders
        or {
            "scoring": {"mode": "binary"},
            "items": [
                {"type": "response_check", "weight": 1, "checks": [{"path": "$.ok", "value": True}]}
            ],
        },
    }
    if confirmation is not None:
        task["confirmation"] = confirmation
    return task


def create_task(
    db: Database,
    system_code: str,
    task: dict[str, Any] | None = None,
    *,
    files: dict[str, str] | None = None,
    task_id: str | None = None,
    graders: dict[str, Any] | None = None,
    input_text: str | None = None,
    confirmation: list[str] | str | None = None,
) -> dict[str, Any]:
    import json

    payload = copy.deepcopy(
        task
        or simple_task(
            task_id or "t1",
            graders=graders,
            input_text=input_text or "do something {{run_id}}",
            confirmation=confirmation,
        )
    )
    if task_id is not None:
        payload["id"] = task_id
    return suite_service.upload_tasks(
        db, system_code, [json.dumps([payload])], files or {}
    )[0]


def create_suite(
    db: Database,
    system_code: str,
    task_ids: list[str],
    *,
    name: str | None = None,
    version: str = "1.0.0",
    kind: str = "capability",
    pass_k: int = 1,
    n_minutes: int = 3,
    m_minutes: int = 60,
) -> dict[str, Any]:
    return suite_service.create_suite(
        db,
        {
            "system_code": system_code,
            "name": name or f"suite-{next(_counter)}",
            "description": "test suite",
            "version": version,
            "kind": kind,
            "pass_k": pass_k,
            "n_minutes": n_minutes,
            "m_minutes": m_minutes,
            "task_ids": task_ids,
        },
    )


def create_run(db: Database, suite_id: int) -> dict[str, Any]:
    return run_service.create_run(db, suite_id)


def otlp_json_payload(spans: list[dict[str, Any]]) -> dict[str, Any]:
    """Build an OTLP JSON ExportTraceServiceRequest from simplified span specs."""
    resource_spans: dict[str, list[dict[str, Any]]] = {}
    for spec in spans:
        resource = spec.get("resource") or {}
        key = tuple(sorted(resource.items()))
        attrs = [
            {"key": k, "value": _otlp_any(v)}
            for k, v in (spec.get("attributes") or {}).items()
        ]
        span = {
            "traceId": spec["trace_id"],
            "spanId": spec["span_id"],
            "parentSpanId": spec.get("parent_span_id") or "",
            "name": spec.get("name") or "span",
            "startTimeUnixNano": str(spec.get("start_time_unix_nano", 1)),
            "endTimeUnixNano": str(spec.get("end_time_unix_nano", 2)),
            "attributes": attrs,
            "status": {"code": spec.get("status_code", 1), "message": spec.get("status_message", "")},
        }
        if spec.get("events"):
            span["events"] = spec["events"]
        resource_spans.setdefault(key, []).append((resource, span))  # type: ignore[arg-type]
    result = []
    for items in resource_spans.values():
        resource = items[0][0]  # type: ignore[index]
        resource_block: dict[str, Any] = {
            "resource": {
                "attributes": [
                    {"key": k, "value": _otlp_any(v)} for k, v in resource.items()
                ]
            },
            "scopeSpans": [{"spans": [span for _, span in items]}],  # type: ignore[misc]
        }
        result.append(resource_block)
    return {"resourceSpans": result}


def _otlp_any(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_otlp_any(v) for v in value]}}
    return {"stringValue": str(value)}
