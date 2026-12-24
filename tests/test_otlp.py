"""Offline tests for OTLP/HTTP ingestion, storage and collector targets."""

from __future__ import annotations

import asyncio
import gzip
import json
import sys
import time
import uuid

import httpx
import pytest

from com.ai.eval.config import (
    OtelConfig,
    OtelCorrelationConfig,
    OtelReceiverConfig,
    AgentHarnessConfig,
)
from com.ai.eval.domain import Task
from com.ai.eval.otlp import OtlpReceiver, decode_otlp
from com.ai.eval.storage import PostgresStore
from com.ai.eval.agent_harness.registry import build_agent_harness


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _trace_id() -> str:
    return uuid.uuid4().hex


def _delete_traces(store: PostgresStore, *trace_ids: str) -> None:
    ids = [trace_id for trace_id in trace_ids if trace_id]
    if not ids:
        return
    with store._lock, store._conn.transaction():
        store._conn.execute(
            "DELETE FROM otel_spans WHERE trace_id = ANY(%s)", (ids,)
        )
        store._conn.execute(
            "DELETE FROM otel_traces WHERE trace_id = ANY(%s)", (ids,)
        )


def _kv(key: str, value):
    from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue

    if isinstance(value, bool):
        any_value = AnyValue(bool_value=value)
    elif isinstance(value, int):
        any_value = AnyValue(int_value=value)
    elif isinstance(value, float):
        any_value = AnyValue(double_value=value)
    else:
        any_value = AnyValue(string_value=str(value))
    return KeyValue(key=key, value=any_value)


def _protobuf_request(
    trace_id: str,
    *,
    span_id: str = "1111111111111111",
    attributes: dict | None = None,
    resource: dict | None = None,
    status_code: int = 1,
) -> bytes:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceRequest,
    )

    request = ExportTraceServiceRequest()
    resource_spans = request.resource_spans.add()
    for key, value in (resource or {"service.name": "act-agent"}).items():
        resource_spans.resource.attributes.add().CopyFrom(_kv(key, value))
    scope_spans = resource_spans.scope_spans.add()
    scope_spans.scope.name = "test"
    span = scope_spans.spans.add()
    span.trace_id = bytes.fromhex(trace_id)
    span.span_id = bytes.fromhex(span_id)
    span.name = "act-agent"
    span.start_time_unix_nano = 1_000_000_000
    span.end_time_unix_nano = 2_000_000_000
    span.status.code = status_code
    for key, value in (attributes or {}).items():
        span.attributes.add().CopyFrom(_kv(key, value))
    return request.SerializeToString()


def test_decode_protobuf_payload() -> None:
    body = _protobuf_request(
        "a" * 32,
        attributes={
            "openinference.span.kind": "TOOL",
            "xie_eval.trial_id": "s-1",
        },
    )
    spans = decode_otlp(body, "application/x-protobuf")
    assert len(spans) == 1
    span = spans[0]
    assert span["trace_id"] == "a" * 32
    assert span["span_id"] == "1111111111111111"
    assert span["attributes"]["openinference.span.kind"] == "TOOL"
    assert span["resource"]["service.name"] == "act-agent"
    assert span["end_time_unix_nano"] - span["start_time_unix_nano"] == 1_000_000_000


def test_decode_otlp_json_payload() -> None:
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "act-agent"}}
                    ]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "b" * 32,
                                "spanId": "2222222222222222",
                                "name": "create_big_activity_with_products",
                                "startTimeUnixNano": "100",
                                "endTimeUnixNano": "250",
                                "attributes": [
                                    {
                                        "key": "langsmith.span.kind",
                                        "value": {"stringValue": "tool"},
                                    },
                                    {
                                        "key": "xie_eval.trial_id",
                                        "value": {"stringValue": "s-1"},
                                    },
                                ],
                                "status": {"code": 1},
                            }
                        ]
                    }
                ],
            }
        ]
    }
    spans = decode_otlp(json.dumps(payload).encode(), "application/json")
    assert spans[0]["trace_id"] == "b" * 32
    assert spans[0]["attributes"]["langsmith.span.kind"] == "tool"
    assert spans[0]["status"]["code"] == 1


def test_receiver_persists_protobuf_and_queries(store: PostgresStore) -> None:
    trace_id = _trace_id()
    before = store.count_otel_traces()
    receiver = OtlpReceiver(store, host="127.0.0.1", port=0).start()
    try:
        response = httpx.post(
            f"{receiver.base_url}/v1/traces",
            content=_protobuf_request(
                trace_id,
                attributes={
                    "openinference.span.kind": "TOOL",
                    "xie_eval.trial_id": "s-1",
                },
            ),
            headers={"Content-Type": "application/x-protobuf"},
            timeout=5,
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/x-protobuf"

        trace = store.get_otel_trace(trace_id)
        assert trace is not None
        assert trace["span_count"] == 1
        assert trace["service_name"] == "act-agent"
        assert trace["spans"][0]["attributes"]["openinference.span.kind"] == "TOOL"

        listing = httpx.get(f"{receiver.base_url}/api/traces", timeout=5).json()
        assert any(item["trace_id"] == trace_id for item in listing["traces"])

        health = httpx.get(f"{receiver.base_url}/healthz", timeout=5).json()
        assert health["traces"] == before + 1
    finally:
        receiver.stop()
        _delete_traces(store, trace_id)


def test_receiver_accepts_gzip_json_and_optional_auth(store: PostgresStore) -> None:
    trace_id = _trace_id()
    receiver = OtlpReceiver(
        store, host="127.0.0.1", port=0, auth_token="secret"
    ).start()
    payload = json.dumps(
        {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "act-agent"}}
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": trace_id,
                                    "spanId": "3333333333333333",
                                    "name": "act-agent",
                                    "startTimeUnixNano": "1",
                                    "endTimeUnixNano": "2",
                                }
                            ]
                        }
                    ],
                }
            ]
        }
    ).encode()
    try:
        url = f"{receiver.base_url}/otel/v1/traces"
        unauthorized = httpx.post(
            url,
            content=gzip.compress(payload),
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
            timeout=5,
        )
        assert unauthorized.status_code == 401

        authorized = httpx.post(
            url,
            content=gzip.compress(payload),
            headers={
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
                "Authorization": "Bearer secret",
            },
            timeout=5,
        )
        assert authorized.status_code == 200
        assert store.get_otel_trace(trace_id) is not None

        api_key = httpx.post(
            url,
            content=payload,
            headers={"Content-Type": "application/json", "x-api-key": "secret"},
            timeout=5,
        )
        assert api_key.status_code == 200
    finally:
        receiver.stop()
        _delete_traces(store, trace_id)


def test_receiver_stop_does_not_wait_for_idle_keep_alive(store: PostgresStore) -> None:
    """A live exporter keeps its HTTP connection open; stop() must not hang."""

    trace_id = _trace_id()
    receiver = OtlpReceiver(store, host="127.0.0.1", port=0).start()
    client = httpx.Client(timeout=5)
    try:
        response = client.post(
            f"{receiver.base_url}/v1/traces",
            content=_protobuf_request(
                trace_id, attributes={"xie_eval.trial_id": "keep-alive"}
            ),
            headers={"Content-Type": "application/x-protobuf"},
        )
        assert response.status_code == 200
        assert store.get_otel_trace(trace_id) is not None

        started = time.monotonic()
        receiver.stop()
        assert time.monotonic() - started < 3.0
    finally:
        client.close()
        receiver.stop()
        _delete_traces(store, trace_id)


def _collector_config(
    *,
    wait_for_status: str = "ok",
    fallback_after_s: float = 5.0,
    settle_s: float = 0.0,
    wait_timeout_s: float = 0.3,
    agent_command: list[str] | None = None,
) -> AgentHarnessConfig:
    otel = OtelConfig(
        service_name="act-agent",
        mode="collector",
        receiver=OtelReceiverConfig(auto_start=False),
        correlation=OtelCorrelationConfig(
            wait_for_status=wait_for_status,
            fallback_after_s=fallback_after_s,
            settle_s=settle_s,
        ),
        agent_command=agent_command,
        wait_timeout_s=wait_timeout_s,
        poll_interval_s=0.02,
    )
    return AgentHarnessConfig.model_validate(
        {"type": "otel", "name": "act-agent", "otel": otel}
    )


def _save_trace(
    store: PostgresStore,
    trace_id: str,
    *,
    trial_id: str,
    status_code: int = 1,
    include_trial_id: bool = True,
    session_id: str | None = None,
) -> None:
    from com.ai.eval.domain import make_trial_id

    effective_trial_id = make_trial_id(trial_id, 1) if "#trial-" not in trial_id else trial_id
    root_attributes: dict = {
        "langsmith.metadata.session_id": session_id or f"session-{trial_id}",
    }
    if include_trial_id:
        root_attributes["xie_eval.trial_id"] = effective_trial_id
    tool_attributes: dict = {
        "openinference.span.kind": "TOOL",
        "langsmith.span.kind": "tool",
        "gen_ai.tool.name": "create_big_activity_with_products",
        "gen_ai.prompt": json.dumps({"name": "中秋节16"}),
    }
    llm_attributes: dict = {
        "langsmith.span.kind": "llm",
        "gen_ai.usage.input_tokens": 100,
        "gen_ai.usage.output_tokens": 20,
        "gen_ai.completion": json.dumps(
            {"messages": [{"type": "ai", "content": "已创建活动 中秋节16"}]}
        ),
    }
    if include_trial_id:
        tool_attributes["xie_eval.trial_id"] = effective_trial_id
    store.save_otel_spans(
        [
            {
                "trace_id": trace_id,
                "span_id": "aaaaaaaaaaaaaaaa",
                "parent_span_id": None,
                "name": "act-agent",
                "start_time_unix_nano": 1_000_000_000,
                "end_time_unix_nano": 3_000_000_000,
                "attributes": root_attributes,
                "resource": {"service.name": "act-agent"},
                "status": {"code": status_code, "message": ""},
            },
            {
                "trace_id": trace_id,
                "span_id": "bbbbbbbbbbbbbbbb",
                "parent_span_id": "aaaaaaaaaaaaaaaa",
                "name": "create_big_activity_with_products",
                "start_time_unix_nano": 1_100_000_000,
                "end_time_unix_nano": 2_800_000_000,
                "attributes": tool_attributes,
                "resource": {"service.name": "act-agent"},
                "status": {"code": 1, "message": ""},
            },
            {
                "trace_id": trace_id,
                "span_id": "cccccccccccccccc",
                "parent_span_id": "aaaaaaaaaaaaaaaa",
                "name": "ChatOpenAI",
                "start_time_unix_nano": 1_200_000_000,
                "end_time_unix_nano": 2_700_000_000,
                "attributes": llm_attributes,
                "resource": {"service.name": "act-agent"},
                "status": {"code": 1, "message": ""},
            },
        ]
    )


async def test_collector_target_correlates_and_converts_trace(store: PostgresStore) -> None:
    trace_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        _save_trace(store, trace_id, trial_id=trial_id)
        target = build_agent_harness(_collector_config(), store=store)
        target.run_id = run_id
        try:
            result = await target.run(Task(id=trial_id, input="新建活动"))
        finally:
            target.close()

        assert result.status == "success"
        assert result.output == "已创建活动 中秋节16"
        assert result.prompt_tokens == 100
        assert result.completion_tokens == 20
        kinds = {step.kind for step in result.trace.steps}
        assert {"TOOL", "LLM"} <= kinds
        trace = store.get_otel_trace(trace_id)
        assert trace is not None
        assert trace["claimed_by_run"] == run_id
        assert trace["claimed_trial_id"] == f"{trial_id}#trial-1"
    finally:
        _delete_traces(store, trace_id)


async def test_collector_waits_for_ok_trace_when_error_trace_arrives_first(store: PostgresStore) -> None:
    trace_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        _save_trace(store, trace_id, trial_id=trial_id, status_code=2)
        target = build_agent_harness(_collector_config(), store=store)
        target.run_id = run_id
        try:
            result = await target.run(Task(id=trial_id, input="新建活动"))
        finally:
            target.close()
        assert result.status == "timeout"
        assert "no OTLP trace" in (result.error or "")
    finally:
        _delete_traces(store, trace_id)


async def test_collector_switches_to_ok_trace_when_it_arrives(store: PostgresStore) -> None:
    error_trace_id = _trace_id()
    ok_trace_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        _save_trace(store, error_trace_id, trial_id=trial_id, status_code=2)
        target = build_agent_harness(_collector_config(), store=store)
        target.run_id = run_id
        task = asyncio.create_task(
            target.run(Task(id=trial_id, input="新建活动"))
        )
        await asyncio.sleep(0.05)
        _save_trace(store, ok_trace_id, trial_id=trial_id)
        try:
            result = await task
        finally:
            target.close()
        assert result.status == "success"
        assert "中秋节16" in result.output
    finally:
        _delete_traces(store, error_trace_id, ok_trace_id)


async def test_collector_settles_before_claiming_preview_trace(store: PostgresStore) -> None:
    """A later trace with the same sample id must win over an early preview.

    act-agent's HITL flow exports the /messages preview trace first; only the
    later /resume trace contains the tool call.  ``settle_s`` keeps the target
    from claiming the preview while it still looks successful.
    """

    preview_id = _trace_id()
    final_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        _save_trace(store, preview_id, trial_id=trial_id)
        target = build_agent_harness(
            _collector_config(settle_s=0.4, wait_timeout_s=5.0), store=store
        )
        target.run_id = run_id
        task = asyncio.create_task(
            target.run(Task(id=trial_id, input="新建活动"))
        )
        await asyncio.sleep(0.1)
        _save_trace(store, final_id, trial_id=trial_id)
        try:
            result = await task
        finally:
            target.close()

        assert result.status == "success"
        assert result.trace.trace_id == final_id
        assert store.get_otel_trace(final_id)["claimed_by_run"] == run_id
        assert store.get_otel_trace(preview_id)["claimed_by_run"] is None
    finally:
        _delete_traces(store, preview_id, final_id)


async def test_collector_prefers_exact_trial_id_over_session_fallback(store: PostgresStore) -> None:
    primary_id = _trace_id()
    fallback_id = _trace_id()
    trial_id = _unique("s")
    other_trial_id = _unique("s-other")
    session_id = _unique("sess")
    run_id = _unique("run")
    try:
        _save_trace(store, primary_id, trial_id=trial_id, session_id=session_id)
        # More recent trace that only carries session_id must not win.
        _save_trace(
            store,
            fallback_id,
            trial_id=other_trial_id,
            include_trial_id=False,
            session_id=session_id,
        )
        target = build_agent_harness(_collector_config(fallback_after_s=0), store=store)
        target.run_id = run_id
        try:
            result = await target.run(
                Task(
                    id=trial_id, input="新建活动", metadata={"session_id": session_id}
                )
            )
        finally:
            target.close()

        assert result.status == "success"
        assert store.get_otel_trace(primary_id)["claimed_by_run"] == run_id
        assert store.get_otel_trace(fallback_id)["claimed_by_run"] is None
    finally:
        _delete_traces(store, primary_id, fallback_id)


async def test_collector_falls_back_to_session_id(store: PostgresStore) -> None:
    trace_id = _trace_id()
    trial_id = _unique("s")
    other_trial_id = _unique("s-other")
    session_id = _unique("sess")
    run_id = _unique("run")
    try:
        _save_trace(
            store,
            trace_id,
            trial_id=other_trial_id,
            include_trial_id=False,
            session_id=session_id,
        )
        target = build_agent_harness(_collector_config(fallback_after_s=0), store=store)
        target.run_id = run_id
        try:
            result = await target.run(
                Task(
                    id=trial_id, input="新建活动", metadata={"session_id": session_id}
                )
            )
        finally:
            target.close()

        assert result.status == "success"
        assert store.get_otel_trace(trace_id)["claimed_by_run"] == run_id
    finally:
        _delete_traces(store, trace_id)


async def test_collector_uses_explicit_trace_id(store: PostgresStore) -> None:
    trace_id = _trace_id()
    trial_id = _unique("s")
    other_trial_id = _unique("s-other")
    run_id = _unique("run")
    try:
        _save_trace(store, trace_id, trial_id=other_trial_id)
        cfg = _collector_config()
        target = build_agent_harness(cfg, store=store)
        target.run_id = run_id
        try:
            result = await target.run(
                Task(
                    id=trial_id, input="新建活动", metadata={"trace_id": trace_id}
                )
            )
        finally:
            target.close()
        assert result.status == "success"
        assert "中秋节16" in result.output
    finally:
        _delete_traces(store, trace_id)


async def test_collector_fails_fast_when_agent_command_exits_nonzero(
    store: PostgresStore,
) -> None:
    trial_id = _unique("s")
    run_id = _unique("run")
    command = [
        sys.executable,
        "-c",
        "import sys; sys.stderr.write('session limit reached'); sys.exit(1)",
    ]
    target = build_agent_harness(
        _collector_config(agent_command=command, wait_timeout_s=5.0), store=store
    )
    target.run_id = run_id
    started = time.monotonic()
    try:
        result = await target.run(Task(id=trial_id, input="新建活动"))
    finally:
        target.close()

    assert time.monotonic() - started < 2.0
    assert result.status == "error"
    assert "exited with code 1" in (result.error or "")
    assert "session limit reached" in (result.error or "")


def test_protobuf_decoder_rejects_unsupported_content_type() -> None:
    with pytest.raises(ValueError):
        decode_otlp(b"{}", "text/plain")
