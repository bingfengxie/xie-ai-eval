"""Secret redaction for config and persisted OTLP traces."""

from __future__ import annotations

import json
import uuid

from com.ai.eval.config import redact_config
from com.ai.eval.redaction import REDACTED, redact_otel_span, redact_text, redact_value
from com.ai.eval.storage import PostgresStore


def test_redact_value_masks_sensitive_keys_and_preserves_counts() -> None:
    payload = {
        "api_key": "plain-secret",
        "Authorization": "Bearer top-secret-token",
        "headers": {"X-Api-Key": "header-secret", "Content-Type": "application/json"},
        "max_tokens": 4096,
        "prompt_tokens": 12,
        "token_count": 3,
        "nested": {
            "password": "p@ss",
            "langsmith_api_key": "ls-secret",
            "safe": "ok",
        },
        "note": "Bearer abcdef123456 and sk-abcdef123456",
    }
    redacted = redact_value(payload)
    assert redacted["api_key"] == REDACTED == "******"
    assert redacted["Authorization"] == REDACTED
    assert redacted["headers"]["X-Api-Key"] == REDACTED
    assert redacted["headers"]["Content-Type"] == "application/json"
    assert redacted["max_tokens"] == 4096
    assert redacted["prompt_tokens"] == 12
    assert redacted["token_count"] == 3
    assert redacted["nested"]["password"] == REDACTED
    assert redacted["nested"]["langsmith_api_key"] == REDACTED
    assert redacted["nested"]["safe"] == "ok"
    assert "abcdef123456" not in redacted["note"]
    assert "sk-abcdef" not in redacted["note"]
    assert REDACTED in redacted["note"]


def test_redact_text_masks_embedded_json_and_headers() -> None:
    text = json.dumps(
        {
            "settings": {
                "llm_api_key": "sk-secret123456",
                "langsmith_api_key": "",
                "max_tokens": 4096,
            },
            "authorization": "Bearer abcdef123456",
        }
    )
    redacted = redact_text(text)
    assert "sk-secret123456" not in redacted
    assert "abcdef123456" not in redacted
    assert '"llm_api_key": "******"' in redacted
    assert '"max_tokens": 4096' in redacted
    assert '"langsmith_api_key": ""' in redacted
    assert redact_text("authorization=Bearer secret123,k2=v2") == (
        "authorization=******,k2=v2"
    )


def test_redact_config_uses_six_star_mask() -> None:
    payload = {
        "api_key": "secret-1",
        "nested": {"password": "secret-2", "model": "gpt"},
        "token": "secret-3",
        "options": {"max_tokens": 10},
        "list": [{"secret": "x"}],
    }
    redacted = redact_config(payload)
    assert redacted["api_key"] == "******"
    assert redacted["nested"]["password"] == "******"
    assert redacted["token"] == "******"
    assert redacted["nested"]["model"] == "gpt"
    assert redacted["options"]["max_tokens"] == 10
    assert redacted["list"][0]["secret"] == "******"


def test_redact_otel_span_masks_attributes_resource_events_and_status() -> None:
    span = {
        "attributes": {
            "gen_ai.completion": json.dumps(
                {"settings": {"llm_api_key": "sk-secret123456", "max_tokens": 4096}}
            ),
            "http.request.header.authorization": "Bearer abcdef123456",
            "token_count": 9,
        },
        "resource": {"service.name": "act-agent", "api_key": "resource-secret"},
        "events": [
            {
                "name": "log",
                "attributes": {"token": "event-secret", "message": "Bearer evt123456"},
            }
        ],
        "status": {"code": 2, "message": "failed with sk-secret999999"},
    }
    out = redact_otel_span(span)
    attrs = out["attributes"]
    assert "sk-secret123456" not in attrs["gen_ai.completion"]
    assert '"llm_api_key": "******"' in attrs["gen_ai.completion"]
    assert '"max_tokens": 4096' in attrs["gen_ai.completion"]
    assert attrs["token_count"] == 9
    assert out["resource"]["api_key"] == "******"
    assert out["resource"]["service.name"] == "act-agent"
    assert out["events"][0]["attributes"]["token"] == "******"
    assert "evt123456" not in out["events"][0]["attributes"]["message"]
    assert "sk-secret999999" not in out["status"]["message"]


def test_save_otel_spans_redacts_before_persistence(store: PostgresStore) -> None:
    trace_id = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    span_id = uuid.uuid4().hex[:16]
    try:
        store.save_otel_spans(
            [
                {
                    "trace_id": trace_id,
                    "span_id": span_id,
                    "parent_span_id": None,
                    "name": "prepare_context",
                    "start_time_unix_nano": 1_000,
                    "end_time_unix_nano": 2_000,
                    "status": {"code": 0, "message": "ok sk-secret123456"},
                    "attributes": {
                        "gen_ai.completion": json.dumps(
                            {
                                "settings": {
                                    "llm_api_key": "sk-secret123456",
                                    "langsmith_api_key": "ls-secret-abcdef",
                                    "max_tokens": 4096,
                                }
                            }
                        ),
                        "authorization": "Bearer abcdef123456",
                    },
                    "resource": {"service.name": "act-agent"},
                    "events": [
                        {
                            "name": "event",
                            "attributes": {"password": "event-secret"},
                        }
                    ],
                }
            ]
        )
        trace = store.get_otel_trace(trace_id)
        assert trace is not None
        attrs = trace["spans"][0]["attributes"]
        assert "sk-secret123456" not in json.dumps(attrs)
        assert "ls-secret-abcdef" not in json.dumps(attrs)
        assert '"llm_api_key": "******"' in attrs["gen_ai.completion"]
        assert attrs["authorization"] == "******"
        assert trace["spans"][0]["events"][0]["attributes"]["password"] == "******"
        assert "sk-secret123456" not in trace["spans"][0]["status"]["message"]
        raw = store._conn.execute(
            "SELECT attributes_json, status_message FROM otel_spans "
            "WHERE trace_id = %s AND span_id = %s",
            (trace_id, span_id),
        ).fetchone()
        assert "sk-secret123456" not in raw["attributes_json"]
        assert "sk-secret123456" not in raw["status_message"]
    finally:
        with store._lock, store._conn.transaction():
            store._conn.execute("DELETE FROM otel_spans WHERE trace_id = %s", (trace_id,))
            store._conn.execute("DELETE FROM otel_traces WHERE trace_id = %s", (trace_id,))
