from __future__ import annotations

from com.ai.eval.core.db import Database, now_ms
from com.ai.eval.ingest.service import IngestService
from com.ai.eval.invoke.service import InvokeService
from com.ai.eval.core.settings import Settings
from com.ai.eval.run.service import refresh_run
from com.ai.eval.scheduler.loops import run_task1, run_task2, run_task3, run_task4
from tests.helpers import (
    create_run,
    create_suite,
    create_task,
    make_system,
    otlp_json_payload,
)


def _setup(db: Database, *, pass_k: int = 1, task_ids=("t1",), n=3, m=60):
    system = make_system(db)
    for task_id in task_ids:
        create_task(db, system["code"], task_id=task_id)
    suite = create_suite(
        db, system["code"], list(task_ids), pass_k=pass_k, n_minutes=n, m_minutes=m
    )
    created = create_run(db, suite["id"])
    return system, created["run"], created["trials"]


def _set_invoke(db: Database, trial_id: int, status: str, output: str | None = None, error: str | None = None):
    db.execute(
        "UPDATE run_trials SET invoke_status = %s, output = %s, error = %s WHERE id = %s",
        (status, output, error, trial_id),
    )


def test_task1_moves_init_run_to_processing_after_n_minutes(db):
    _, run, _ = _setup(db, n=3)
    created = db.fetchone("SELECT created_at FROM run_record WHERE id = %s", (run["id"],))["created_at"]
    assert run_task1(db, now=created + 3 * 60000) == 0
    assert run_task1(db, now=created + 3 * 60000 + 1) == 1
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "processing"


def test_task3_pending_becomes_timeout_failed_and_run_completed(db):
    _, run, trials = _setup(db)
    db.execute("UPDATE run_record SET state = 'processing' WHERE id = %s", (run["id"],))
    run_task3(db)
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "timeout_failed"
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "completed"
    assert db.fetchone("SELECT COUNT(*) AS n FROM run_trial_grader")["n"] == 0

    # Late invoke writeback revives trial and run.
    service = InvokeService(db, Settings(invoke_workers=1))
    try:
        service.write_result(
            trials[0]["id"],
            run["id"],
            {"invoke_status": "success", "output": '{"ok": true}', "error": None, "hitl": None},
        )
    finally:
        service.shutdown(wait=False)
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "updated"
    assert trial["invoke_status"] == "success"
    assert trial["output"] == '{"ok": true}'
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "processing"

    run_task3(db)
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "completed"
    assert trial["passed"] is True
    assert trial["score"] == 1.0
    grader = db.fetchone("SELECT * FROM run_trial_grader WHERE trial_id = %s", (trials[0]["id"],))
    assert grader is not None and grader["grader"] == "response_check" and grader["passed"] is True
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "completed"


def test_write_result_for_init_trial_keeps_state(db):
    _, run, trials = _setup(db)
    service = InvokeService(db, Settings(invoke_workers=1))
    try:
        service.write_result(
            trials[0]["id"],
            run["id"],
            {"invoke_status": "success", "output": '{"ok": true}', "error": None, "hitl": None},
        )
    finally:
        service.shutdown(wait=False)
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "init"
    assert trial["invoke_status"] == "success"
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "init"


def test_hitl_pending_and_task4_hitl_timeout(db):
    _, run, trials = _setup(db, n=3, m=60)
    _set_invoke(db, trials[0]["id"], "hitl_pending", error=None)
    db.execute("UPDATE run_record SET state = 'processing' WHERE id = %s", (run["id"],))
    run_task3(db)
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "hitl_pending"
    assert db.fetchone("SELECT COUNT(*) AS n FROM run_trial_grader")["n"] == 0
    run_row = db.fetchone("SELECT * FROM run_record WHERE id = %s", (run["id"],))
    assert run_row["state"] == "completed"

    # Not older than M -> untouched
    assert run_task4(db, now=run_row["created_at"] + 60 * 60000) == 0
    assert run_task4(db, now=run_row["created_at"] + 60 * 60000 + 1) == 1
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "hitl_timeout"


def test_task2_marks_updated_for_new_spans_within_window(db):
    _, run, trials = _setup(db, n=3, m=60)
    _set_invoke(db, trials[0]["id"], "success", output='{"ok": true}')
    db.execute("UPDATE run_record SET state = 'processing' WHERE id = %s", (run["id"],))
    run_task3(db)
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "completed"

    run_created = now_ms() - 5 * 60000
    db.execute("UPDATE run_record SET created_at = %s WHERE id = %s", (run_created, run["id"]))
    trace_id = "9" * 32
    IngestService(db).ingest_spans(
        [
            {
                "trace_id": trace_id,
                "span_id": "8" * 16,
                "parent_span_id": None,
                "name": "late-span",
                "start_time_unix_nano": 1,
                "end_time_unix_nano": 2,
                "attributes": {
                    "openinference.span.kind": "TOOL",
                    "xie_eval.trial_id": str(trials[0]["id"]),
                },
                "resource": {"service.name": "x"},
                "status": {"code": 1, "message": ""},
                "events": [],
            }
        ]
    )
    threshold = run_created + 3 * 60000
    db.execute(
        "UPDATE ingest_suite_span SET created_at = %s WHERE trace_id = %s",
        (threshold + 1000, trace_id),
    )
    db.execute(
        "UPDATE ingest_suite_trace SET created_at = %s WHERE trace_id = %s",
        (threshold + 1000, trace_id),
    )
    now = now_ms()
    # age < N -> no change
    db.execute("UPDATE run_record SET created_at = %s WHERE id = %s", (now - 60000, run["id"]))
    assert run_task2(db, now=now) == []
    # age > M -> no change
    db.execute(
        "UPDATE run_record SET created_at = %s WHERE id = %s", (now - 61 * 60000, run["id"])
    )
    assert run_task2(db, now=now) == []
    # within N..M -> updated
    db.execute("UPDATE run_record SET created_at = %s WHERE id = %s", (run_created, run["id"]))
    db.execute(
        "UPDATE ingest_suite_span SET created_at = %s WHERE trace_id = %s",
        (run_created + 3 * 60000 + 1000, trace_id),
    )
    assert run_task2(db, now=now) == [run["id"]]
    trial = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trials[0]["id"],))
    assert trial["state"] == "updated"
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "processing"


def test_manual_refresh_resets_all_trials_and_regrades(db):
    _, run, trials = _setup(db, pass_k=2)
    for trial in trials:
        _set_invoke(db, trial["id"], "success", output='{"ok": true}')
    db.execute("UPDATE run_record SET state = 'processing' WHERE id = %s", (run["id"],))
    run_task3(db)
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "completed"

    refreshed = refresh_run(db, run["id"])
    assert refreshed["state"] == "processing"
    for trial in db.fetchall("SELECT * FROM run_trials WHERE run_id = %s", (run["id"],)):
        assert trial["state"] == "updated"
    run_task3(db)
    assert db.fetchone("SELECT state FROM run_record WHERE id = %s", (run["id"],))["state"] == "completed"
    for trial in db.fetchall("SELECT * FROM run_trials WHERE run_id = %s", (run["id"],)):
        assert trial["state"] == "completed" and trial["passed"] is True


def test_task3_evaluates_error_invoke_result_and_builds_transcript(db):
    system = make_system(db)
    create_task(
        db,
        system["code"],
        task_id="tool-task",
        graders={
            "scoring": {"mode": "hybrid", "threshold": 1.0},
            "items": [
                {"type": "tool_calls", "weight": 1, "required": [{"tool": "create_x", "params": {"name": "a"}}]},
                {"type": "response_check", "weight": 1, "checks": [{"path": "$.ok", "value": True}]},
            ],
        },
    )
    suite = create_suite(db, system["code"], ["tool-task"])
    created = create_run(db, suite["id"])
    trial = created["trials"][0]
    _set_invoke(db, trial["id"], "error", error="boom")
    IngestService(db).ingest_spans(
        [
            {
                "trace_id": "7" * 32,
                "span_id": "6" * 16,
                "parent_span_id": None,
                "name": "create_x",
                "start_time_unix_nano": 1,
                "end_time_unix_nano": 2,
                "attributes": {
                    "openinference.span.kind": "TOOL",
                    "gen_ai.tool.name": "create_x",
                    "tool.input": '{"name": "a"}',
                    "xie_eval.trial_id": str(trial["id"]),
                },
                "resource": {"service.name": "x"},
                "status": {"code": 1, "message": ""},
                "events": [],
            }
        ]
    )
    db.execute("UPDATE run_record SET state = 'processing' WHERE id = %s", (created["run"]["id"],))
    run_task3(db)
    trial_row = db.fetchone("SELECT * FROM run_trials WHERE id = %s", (trial["id"],))
    assert trial_row["state"] == "completed"
    assert trial_row["passed"] is False
    graders = db.fetchall(
        "SELECT * FROM run_trial_grader WHERE trial_id = %s ORDER BY grader", (trial["id"],)
    )
    by_name = {row["grader"]: row for row in graders}
    assert by_name["tool_calls"]["passed"] is True
    assert by_name["response_check"]["passed"] is False
