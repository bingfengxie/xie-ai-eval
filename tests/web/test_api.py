from __future__ import annotations

import io
import json
import time
import zipfile

from com.ai.eval.run import service as run_service
from com.ai.eval.scheduler.loops import run_task1, run_task3
from tests.helpers import otlp_json_payload


def _system_payload(code="act-agent", **overrides):
    payload = {
        "code": code,
        "description": "act agent",
        "state": "enabled",
        "base_url": "http://127.0.0.1:8088",
        "tenant": "default",
        "username": "admin",
        "password": "secret",
        "timeout_s": 30,
    }
    payload.update(overrides)
    return payload


def _task_payload(task_id="act-001", input_text="新建活动 {{run_id}}"):
    return {
        "id": task_id,
        "kinds": ["capability"],
        "input": input_text,
        "confirmation": ["确认创建"],
        "graders": {
            "scoring": {"mode": "hybrid", "threshold": 1.0},
            "items": [
                {"type": "response_check", "weight": 1, "checks": [{"path": "$.ok", "value": True}]},
                {
                    "type": "llm_rubric",
                    "weight": 2,
                    "rubric": "prompts/quality.md",
                    "assertions": ["回答准确"],
                },
                {"type": "deterministic_tests", "weight": 1, "required": ["test_ok.py"]},
            ],
        },
    }


def _upload_task(client, system_code, tasks, attachments=None, files=None):
    multipart = list(
        files
        or [("files", ("tasks.json", json.dumps(tasks, ensure_ascii=False), "application/json"))]
    )
    if attachments:
        multipart.extend(attachments)
    return client.post(
        "/api/tasks/upload",
        files=multipart,
        data={"system_code": system_code},
    )


def _wait_invoke(db, trial_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        row = db.fetchone("SELECT invoke_status FROM run_trials WHERE id = %s", (trial_id,))
        if row and row["invoke_status"] != "pending":
            return row["invoke_status"]
        time.sleep(0.05)
    raise AssertionError("invoke did not complete in time")


def _fake_invoke(system, trial, run_id):
    return {
        "invoke_status": "success",
        "output": '{"ok": true}',
        "error": None,
        "hitl": None,
    }


def test_system_crud_password_mask_and_disable_blocks_run(client, db):
    created = client.post("/api/target-systems", json=_system_payload())
    assert created.status_code == 200
    system = created.json()
    assert system["password"] == "******"
    system_id = system["id"]

    dup = client.post("/api/target-systems", json=_system_payload())
    assert dup.status_code == 400

    updated = client.put(
        f"/api/target-systems/{system_id}",
        json={"description": "updated", "password": ""},
    )
    assert updated.status_code == 200
    assert updated.json()["description"] == "updated"
    raw = db.fetchone("SELECT password FROM target_system WHERE id = %s", (system_id,))
    assert raw["password"] == "secret"

    changed = client.put(
        f"/api/target-systems/{system_id}",
        json={"code": "other"},
    )
    assert changed.status_code == 400
    assert client.get("/systems").status_code == 200
    assert client.get(f"/api/target-systems/{system_id}").json()["password"] == "******"


def test_task_upload_validation_edit_export_delete(client, db):
    system = client.post("/api/target-systems", json=_system_payload()).json()
    code = system["code"]
    attachments = [
        ("attachments", ("prompts/quality.md", "rubric content", "text/markdown")),
        ("attachments", ("test_ok.py", "def check(context):\n    return {'code': 0, 'msg': 'ok'}\n", "text/plain")),
    ]
    uploaded = _upload_task(client, code, [_task_payload()], attachments=attachments)
    assert uploaded.status_code == 200, uploaded.text
    data = uploaded.json()
    assert data["count"] == 1
    files = data["tasks"][0]["files"]
    assert files["prompts/quality.md"] == "rubric content"
    assert "test_ok.py" in files

    # Duplicate task_id rejects whole batch, including a new task in same batch.
    batch = [_task_payload("new-001"), _task_payload("act-001")]
    dup = _upload_task(client, code, batch, attachments=attachments)
    assert dup.status_code == 400
    assert "already exist" in dup.json()["detail"]
    assert client.get("/api/tasks", params={"system_code": code}).json().__len__() == 1

    # Missing attachment fails validation.
    bad = _upload_task(
        client,
        code,
        [
            {
                "id": "no-file",
                "kinds": ["capability"],
                "input": "x",
                "graders": {"items": [{"type": "deterministic_tests", "required": ["missing.py"]}]},
            }
        ],
    )
    assert bad.status_code == 400

    # Unknown field rejected.
    bad_field = _upload_task(client, code, [{**_task_payload("bad-field"), "expected": "x"}], attachments=attachments)
    assert bad_field.status_code == 400
    assert client.get("/api/tasks", params={"system_code": code}).json().__len__() == 1

    # Get + edit
    got = client.get("/api/tasks/act-001", params={"system_code": code})
    assert got.status_code == 200
    task = got.json()["task"]
    task["input"] = "edited input"
    edited = client.put(f"/api/tasks/act-001", params={"system_code": code}, json=task)
    assert edited.status_code == 200, edited.text
    assert edited.json()["task"]["input"] == "edited input"
    assert edited.json()["files"]["prompts/quality.md"] == "rubric content"

    # Export JSON and zip
    export_json = client.get("/api/tasks/export", params={"system_code": code})
    assert export_json.status_code == 200
    exported = export_json.json()
    assert exported[0]["id"] == "act-001"
    export_zip = client.get("/api/tasks/export", params={"system_code": code, "format": "zip"})
    assert export_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(export_zip.content)) as archive:
        names = set(archive.namelist())
        assert {"tasks.json", "prompts/quality.md", "test_ok.py"} <= names
        assert archive.read("prompts/quality.md").decode() == "rubric content"

    # Zip slip attachment rejected
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w") as archive:
        archive.writestr("tasks.json", json.dumps([]))
        archive.writestr("../evil.py", "x")
    slip = client.post(
        "/api/tasks/upload",
        files=[("files", ("upload.zip", zip_buffer.getvalue(), "application/zip"))],
        data={"system_code": code},
    )
    assert slip.status_code == 400

    # Delete task cascades files and suite associations
    suite = client.post(
        "/api/suites",
        json={
            "system_code": code,
            "name": "s1",
            "version": "1",
            "kind": "capability",
            "pass_k": 1,
            "n_minutes": 3,
            "m_minutes": 60,
            "task_ids": ["act-001"],
        },
    ).json()
    deleted = client.delete("/api/tasks/act-001", params={"system_code": code})
    assert deleted.status_code == 200
    suite_after = client.get(f"/api/suites/{suite['id']}").json()
    assert suite_after["task_ids"] == []
    assert db.fetchone("SELECT COUNT(*) AS n FROM suite_task_file")["n"] == 0


def test_suite_crud_validation(client):
    system = client.post("/api/target-systems", json=_system_payload()).json()
    code = system["code"]
    _upload_task(
        client,
        code,
        [_task_payload()],
        attachments=[
            ("attachments", ("prompts/quality.md", "rubric", "text/plain")),
            ("attachments", ("test_ok.py", "def check(c):\n    return {'code': 0, 'msg': 'ok'}\n", "text/plain")),
        ],
    )
    base = {
        "system_code": code,
        "name": "s1",
        "version": "1.0",
        "kind": "capability",
        "pass_k": 2,
        "n_minutes": 3,
        "m_minutes": 60,
        "task_ids": ["act-001"],
    }
    for patch in (
        {"n_minutes": 0},
        {"m_minutes": 3},
        {"pass_k": 0},
        {"kind": "bad"},
        {"task_ids": ["missing"]},
    ):
        res = client.post("/api/suites", json={**base, **patch})
        assert res.status_code == 400, patch
    created = client.post("/api/suites", json=base)
    assert created.status_code == 200, created.text
    suite = created.json()
    dup = client.post("/api/suites", json=base)
    assert dup.status_code == 400
    updated = client.put(f"/api/suites/{suite['id']}", json={"pass_k": 3})
    assert updated.status_code == 200 and updated.json()["pass_k"] == 3
    assert client.get("/suites").status_code == 200
    deleted = client.delete(f"/api/suites/{suite['id']}")
    assert deleted.status_code == 200


def test_full_run_flow_pages_report_and_refresh(client, db, monkeypatch):
    monkeypatch.setattr("com.ai.eval.invoke.service.call_act_agent", _fake_invoke)
    system = client.post("/api/target-systems", json=_system_payload()).json()
    code = system["code"]
    attachments = [
        ("attachments", ("prompts/quality.md", "rubric content", "text/markdown")),
        ("attachments", ("test_ok.py", "def check(context):\n    return {'code': 0, 'msg': 'ok'}\n", "text/plain")),
    ]
    assert _upload_task(client, code, [_task_payload()], attachments=attachments).status_code == 200
    suite = client.post(
        "/api/suites",
        json={
            "system_code": code,
            "name": "s-run",
            "version": "1",
            "kind": "capability",
            "pass_k": 2,
            "n_minutes": 3,
            "m_minutes": 60,
            "task_ids": ["act-001"],
        },
    ).json()

    # Disable blocks new runs
    client.put(f"/api/target-systems/{system['id']}", json={"state": "disabled"})
    blocked = client.post("/api/runs", json={"suite_id": suite["id"]})
    assert blocked.status_code == 400
    client.put(f"/api/target-systems/{system['id']}", json={"state": "enabled"})

    created = client.post("/api/runs", json={"suite_id": suite["id"]})
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    trials = db.fetchall("SELECT * FROM run_trials WHERE run_id = %s ORDER BY id", (run_id,))
    assert len(trials) == 2
    for trial in trials:
        assert _wait_invoke(db, trial["id"]) == "success"
        assert trial["task_snapshot"]["input"].startswith("新建活动")

    # Add a suite trace with TOOL span for transcript display.
    IngestService = __import__("com.ai.eval.ingest.service", fromlist=["IngestService"]).IngestService
    IngestService(db).ingest_spans(
        [
            {
                "trace_id": "a" * 32,
                "span_id": "b" * 16,
                "parent_span_id": None,
                "name": "tool-x",
                "start_time_unix_nano": 1,
                "end_time_unix_nano": 2,
                "attributes": {"openinference.span.kind": "TOOL", "xie_eval.trial_id": str(trials[0]["id"])},
                "resource": {"service.name": code},
                "status": {"code": 1, "message": ""},
                "events": [],
            }
        ]
    )

    # Task1 + Task3
    run_created = db.fetchone("SELECT created_at FROM run_record WHERE id = %s", (run_id,))["created_at"]
    assert run_task1(db, now=run_created + 3 * 60000 + 1) == 1
    run_task3(db, timeout_s=10)
    report = client.get(f"/api/runs/{run_id}")
    assert report.status_code == 200
    body = report.json()
    assert body["state"] == "completed"
    assert body["overview"]["total_trials"] == 2
    # llm_rubric has no API key in tests -> score 0 failed; deterministic + response pass.
    # hybrid threshold 1.0 => not all passed => trial failed.
    assert body["overview"]["passed_trials"] == 0
    assert len(body["pass_metrics"]) == 2
    assert body["pass_metrics"][1]["k"] == 2
    assert body["pass_metrics"][1]["pass_at_k"] == 0.0
    assert {g["grader"] for g in body["grader_stats"]} == {
        "response_check",
        "llm_rubric",
        "deterministic_tests",
    }
    # llm_rubric has no API key in tests -> score 0 failed; deterministic + response pass.
    # hybrid threshold 1.0 => not all passed => trial failed.

    trial_detail = client.get(f"/api/runs/{run_id}/trials/{trials[0]['id']}")
    assert trial_detail.status_code == 200
    assert len(trial_detail.json()["graders"]) == 3
    assert len(trial_detail.json()["transcript"]["steps"]) >= 1

    # Manual refresh
    refreshed = client.post(f"/api/runs/{run_id}/refresh")
    assert refreshed.status_code == 200 and refreshed.json()["state"] == "processing"
    run_task3(db, timeout_s=10)
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run_id,))["state"] == "completed"

    # Pages smoke
    for path in (
        "/runs",
        f"/runs?system_code={code}",
        f"/runs/{run_id}",
        f"/runs/{run_id}/trials/{trials[0]['id']}",
        "/systems",
        "/tasks",
        "/suites",
        "/natural",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path
    assert "Trial 列表" in client.get(f"/runs/{run_id}").text

    # Natural data ingest + pages
    natural_trace = "d" * 32
    payload = otlp_json_payload(
        [
            {
                "trace_id": natural_trace,
                "span_id": "e" * 16,
                "name": "llm",
                "start_time_unix_nano": 1,
                "end_time_unix_nano": 2,
                "resource": {"service.name": code},
                "attributes": {
                    "openinference.span.kind": "LLM",
                    "gen_ai.prompt": '[{"role":"user","content":"查询活动"}]',
                    "gen_ai.completion": "active",
                },
            }
        ]
    )
    assert client.post("/v1/traces", json=payload).status_code == 200
    natural = client.get("/api/natural-traces", params={"system_code": code}).json()
    assert len(natural) == 1
    assert client.get("/natural").status_code == 200
    assert client.get(f"/natural/{natural[0]['id']}").status_code == 200
    prefill = client.get(f"/api/natural-traces/{natural[0]['id']}/task-prefill").json()
    assert prefill["input"] == "查询活动"
    assert prefill["final_answer"] == "active"
    tasks_page = client.get(f"/tasks?prefill_from={natural[0]['id']}")
    assert tasks_page.status_code == 200
    assert "prefill_from" not in tasks_page.text or "PREFILL_FROM" in tasks_page.text


def test_suite_delete_keeps_run_snapshot(client, db, monkeypatch):
    monkeypatch.setattr("com.ai.eval.invoke.service.call_act_agent", _fake_invoke)
    system = client.post("/api/target-systems", json=_system_payload()).json()
    code = system["code"]
    _upload_task(client, code, [_task_payload()], attachments=[
        ("attachments", ("prompts/quality.md", "rubric", "text/plain")),
        ("attachments", ("test_ok.py", "def check(c):\n    return {'code': 0, 'msg': 'ok'}\n", "text/plain")),
    ])
    suite = client.post(
        "/api/suites",
        json={
            "system_code": code, "name": "s-del", "version": "1", "kind": "capability",
            "pass_k": 1, "n_minutes": 3, "m_minutes": 60, "task_ids": ["act-001"],
        },
    ).json()
    created = client.post("/api/runs", json={"suite_id": suite["id"]}).json()
    run_id = created["id"]
    trials = db.fetchall("SELECT id FROM run_trials WHERE run_id = %s", (run_id,))
    _wait_invoke(db, trials[0]["id"])
    deleted = client.delete(f"/api/suites/{suite['id']}")
    assert deleted.status_code == 200
    run_row = db.fetchone("SELECT * FROM run_record WHERE id = %s", (run_id,))
    assert run_row["suite_id"] is None
    assert run_row["snapshot"]["suite"]["name"] == "s-del"
    report = client.get(f"/api/runs/{run_id}")
    assert report.status_code == 200 and report.json()["overview"]["total_trials"] == 1
