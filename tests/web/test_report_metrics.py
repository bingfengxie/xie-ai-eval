from __future__ import annotations

import time

from com.ai.eval.scheduler.loops import run_task1, run_task3
from tests.helpers import create_suite, create_task, make_system


def test_report_pass_metrics_with_passing_and_failing_trials(client, db, monkeypatch):
    def fake_invoke(system, trial, run_id):
        output = '{"ok": true}' if trial["task_id"] == "good" else '{"ok": false}'
        return {"invoke_status": "success", "output": output, "error": None, "hitl": None}

    monkeypatch.setattr("com.ai.eval.invoke.service.call_act_agent", fake_invoke)
    system = make_system(db, "report-sys")
    for task_id in ("good", "bad"):
        create_task(
            db,
            system["code"],
            task_id=task_id,
            graders={
                "scoring": {"mode": "binary"},
                "items": [{"type": "response_check", "checks": [{"path": "$.ok", "value": True}]}],
            },
        )
    suite = create_suite(db, system["code"], ["good", "bad"], pass_k=2, n_minutes=3, m_minutes=60)
    created = client.post("/api/runs", json={"suite_id": suite["id"]})
    assert created.status_code == 200
    run_id = created.json()["id"]
    deadline = time.time() + 5
    while time.time() < deadline:
        pending = db.fetchone(
            "SELECT COUNT(*) AS n FROM run_trials WHERE run_id = %s AND invoke_status = 'pending'",
            (run_id,),
        )
        if pending["n"] == 0:
            break
        time.sleep(0.05)
    run_created = db.fetchone("SELECT created_at FROM run_record WHERE id = %s", (run_id,))["created_at"]
    run_task1(db, now=run_created + 3 * 60000 + 1)
    run_task3(db, timeout_s=5)
    report = client.get(f"/api/runs/{run_id}").json()
    assert report["state"] == "completed"
    assert report["overview"]["total_trials"] == 4
    assert report["overview"]["passed_trials"] == 2
    assert report["overview"]["task_count"] == 2
    assert report["overview"]["task_passed"] == 1
    metric_k1 = report["pass_metrics"][0]
    metric_k2 = report["pass_metrics"][1]
    # good task: n=2,c=2 -> pass@1=1, pass^2=1; bad task: n=2,c=0 -> 0
    assert metric_k1["k"] == 1
    assert metric_k1["pass_at_k"] == 0.5
    assert metric_k2["k"] == 2
    assert metric_k2["pass_at_k"] == 0.5
    assert metric_k2["pass_pow_k"] == 0.5
