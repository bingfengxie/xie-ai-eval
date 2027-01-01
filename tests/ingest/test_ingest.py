from __future__ import annotations

from fastapi.testclient import TestClient

from com.ai.eval.core.db import Database
from tests.helpers import (
    create_run,
    create_suite,
    create_task,
    make_system,
    otlp_json_payload,
)


def _trial_setup(db: Database):
    system = make_system(db, "act-agent")
    create_task(db, system["code"], task_id="t1")
    suite = create_suite(db, system["code"], ["t1"])
    created = create_run(db, suite["id"])
    return system, created["run"], created["trials"][0]


def test_otlp_routes_suite_and_natural_and_upsurts(db, client: TestClient):
    system, run, trial = _trial_setup(db)
    trial_id = str(trial["id"])
    suite_trace = "a" * 32
    payload = otlp_json_payload(
        [
            {
                "trace_id": suite_trace,
                "span_id": "b" * 16,
                "name": "agent-root",
                "start_time_unix_nano": 1_000_000,
                "end_time_unix_nano": 51_000_000,
                "resource": {"service.name": "act-agent"},
                "attributes": {
                    "openinference.span.kind": "AGENT",
                    "xie_eval.trial_id": trial_id,
                },
            }
        ]
    )
    response = client.post("/v1/traces", json=payload)
    assert response.status_code == 200
    row = db.fetchone("SELECT * FROM ingest_suite_trace WHERE trace_id = %s", (suite_trace,))
    assert row is not None
    assert row["system_code"] == system["code"]
    assert row["trial_id"] == trial["id"]
    assert row["span_count"] == 1
    assert row["duration_ms"] == 50.0
    span = db.fetchone("SELECT * FROM ingest_suite_span WHERE trace_id = %s", (suite_trace,))
    assert span["kind"] == "AGENT"

    # Second batch adds another span for the same trace -> upsert merge.
    payload2 = otlp_json_payload(
        [
            {
                "trace_id": suite_trace,
                "span_id": "c" * 16,
                "parent_span_id": "b" * 16,
                "name": "tool-call",
                "start_time_unix_nano": 2_000_000,
                "end_time_unix_nano": 3_000_000,
                "resource": {"service.name": "act-agent"},
                "attributes": {
                    "openinference.span.kind": "TOOL",
                    "gen_ai.tool.name": "create_big_activity",
                    "xie_eval.trial_id": trial_id,
                },
            }
        ]
    )
    assert client.post("/otel/v1/traces", json=payload2).status_code == 200
    row = db.fetchone("SELECT * FROM ingest_suite_trace WHERE trace_id = %s", (suite_trace,))
    assert row["span_count"] == 2
    assert row["end_time_unix_nano"] == 51_000_000

    # Natural trace matched by service.name == target_system.code.
    natural_trace = "d" * 32
    natural_payload = otlp_json_payload(
        [
            {
                "trace_id": natural_trace,
                "span_id": "e" * 16,
                "name": "llm",
                "start_time_unix_nano": 10,
                "end_time_unix_nano": 20,
                "resource": {"service.name": "act-agent"},
                "attributes": {
                    "openinference.span.kind": "LLM",
                    "gen_ai.prompt": '[{"role":"user","content":"帮我查询活动"}]',
                    "gen_ai.completion": "活动当前状态为 active",
                },
            }
        ]
    )
    assert client.post("/v1/traces", json=natural_payload).status_code == 200
    nrow = db.fetchone("SELECT * FROM ingest_natural_trace WHERE trace_id = %s", (natural_trace,))
    assert nrow is not None and nrow["system_code"] == system["code"]
    assert db.fetchone("SELECT * FROM ingest_suite_trace WHERE trace_id = %s", (natural_trace,)) is None


def test_otlp_discards_unmatched_and_unknown_trial(db, client: TestClient):
    system = make_system(db, "act-agent")
    # Unknown service.name
    payload = otlp_json_payload(
        [
            {
                "trace_id": "1" * 32,
                "span_id": "2" * 16,
                "resource": {"service.name": "nobody"},
                "attributes": {"openinference.span.kind": "AGENT"},
            }
        ]
    )
    response = client.post("/v1/traces", json=payload)
    assert response.status_code == 200
    assert db.fetchone("SELECT COUNT(*) AS n FROM ingest_natural_trace")["n"] == 0

    # Unknown trial id
    payload = otlp_json_payload(
        [
            {
                "trace_id": "3" * 32,
                "span_id": "4" * 16,
                "resource": {"service.name": "act-agent"},
                "attributes": {"xie_eval.trial_id": "999999"},
            }
        ]
    )
    response = client.post("/v1/traces", json=payload)
    assert response.status_code == 200
    assert db.fetchone("SELECT COUNT(*) AS n FROM ingest_suite_trace")["n"] == 0

    # Invalid payload -> 400
    bad = client.post("/v1/traces", content=b"not json", headers={"content-type": "application/json"})
    assert bad.status_code == 400


def test_natural_trace_list_detail_and_prefill(db, client: TestClient):
    system = make_system(db, "act-agent")
    natural_trace = "f" * 32
    payload = otlp_json_payload(
        [
            {
                "trace_id": natural_trace,
                "span_id": "1" * 16,
                "name": "agent-llm",
                "start_time_unix_nano": 10,
                "end_time_unix_nano": 20,
                "resource": {"service.name": "act-agent"},
                "attributes": {
                    "openinference.span.kind": "LLM",
                    "gen_ai.prompt": '[{"role":"user","content":"帮我查询活动"}]',
                    "gen_ai.completion": "活动当前状态为 active",
                },
            }
        ]
    )
    assert client.post("/v1/traces", json=payload).status_code == 200
    listed = client.get("/api/natural-traces", params={"system_code": system["code"]})
    assert listed.status_code == 200
    traces = listed.json()
    assert len(traces) == 1
    trace_db_id = traces[0]["id"]
    detail = client.get(f"/api/natural-traces/{trace_db_id}")
    assert detail.status_code == 200
    assert len(detail.json()["spans"]) == 1
    prefill = client.get(f"/api/natural-traces/{trace_db_id}/task-prefill")
    assert prefill.status_code == 200
    body = prefill.json()
    assert body["input"] == "帮我查询活动"
    assert body["final_answer"] == "活动当前状态为 active"
    assert body["system_code"] == system["code"]
