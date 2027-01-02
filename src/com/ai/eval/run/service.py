"""Run creation, snapshots, queries and realtime report aggregation."""

from __future__ import annotations

import logging
from collections import defaultdict
from math import comb
from typing import Any

from ..core.db import Database, jsonb, now_ms
from ..core.task_models import task_to_snapshot
from ..errors import NotFoundError, ServiceError
from ..evaluation.runner import build_trial_transcript
from ..evaluation.transcript import step_to_dict
from ..logging_setup import run_log_context
from ..suite.service import _files_for_tasks

logger = logging.getLogger(__name__)


def _suite_snapshot_fields(suite: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": suite["id"],
        "system_code": suite["system_code"],
        "name": suite["name"],
        "description": suite.get("description"),
        "version": suite["version"],
        "kind": suite["kind"],
        "pass_k": suite["pass_k"],
        "n_minutes": suite["n_minutes"],
        "m_minutes": suite["m_minutes"],
    }


def create_run(db: Database, suite_id: int) -> dict[str, Any]:
    """Create a run snapshot + init trials.  Returns run, trials and system row."""
    with db.transaction() as conn:
        suite = conn.execute(
            "SELECT * FROM suite_config WHERE id = %s FOR UPDATE", (suite_id,)
        ).fetchone()
        if suite is None:
            raise NotFoundError(f"suite {suite_id} not found")
        system = conn.execute(
            "SELECT * FROM target_system WHERE code = %s", (suite["system_code"],)
        ).fetchone()
        if system is None:
            raise NotFoundError(f"target system {suite['system_code']!r} not found")
        if system["state"] != "enabled":
            raise ServiceError(
                f"target system {system['code']!r} is disabled; cannot start new runs"
            )
        task_rows = conn.execute(
            "SELECT t.* FROM suite_config_task ct "
            "JOIN suite_tasks t ON t.id = ct.suite_task_id "
            "WHERE ct.suite_id = %s ORDER BY t.id",
            (suite_id,),
        ).fetchall()
        selected = [
            row for row in task_rows if suite["kind"] in (row.get("kinds") or [])
        ]
        if not selected:
            raise ServiceError(
                f"no tasks match suite kind {suite['kind']!r} after kind filtering"
            )
        files_by_task = _files_for_tasks(
            db, suite["system_code"], [row["task_id"] for row in selected]
        )
        task_snapshots = []
        for row in selected:
            task = {
                "id": row["task_id"],
                "kinds": row["kinds"],
                "input": row["input"],
                "confirmation": row.get("confirmation"),
                "graders": row["graders"],
            }
            task_snapshots.append(
                task_to_snapshot(task, files_by_task.get(row["task_id"], {}))
            )
        snapshot = {
            "suite": _suite_snapshot_fields(suite),
            "tasks": task_snapshots,
        }
        ts = now_ms()
        run_id = conn.execute(
            """
            INSERT INTO run_record
                (system_code, suite_id, state, snapshot, created_at, updated_at)
            VALUES (%s, %s, 'init', %s, %s, %s)
            RETURNING id
            """,
            (suite["system_code"], suite_id, jsonb(snapshot), ts, ts),
        ).fetchone()["id"]

        trial_snapshots = {task["id"]: task for task in task_snapshots}
        for task in task_snapshots:
            for trial_index in range(1, int(suite["pass_k"]) + 1):
                conn.execute(
                    """
                    INSERT INTO run_trials
                        (system_code, run_id, task_id, trial_index, state,
                         task_snapshot, invoke_status, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, 'init', %s, 'pending', %s, %s)
                    """,
                    (
                        suite["system_code"],
                        run_id,
                        task["id"],
                        trial_index,
                        jsonb(trial_snapshots[task["id"]]),
                        ts,
                        ts,
                    ),
                )
        run = conn.execute(
            "SELECT * FROM run_record WHERE id = %s", (run_id,)
        ).fetchone()
        trials = conn.execute(
            "SELECT * FROM run_trials WHERE run_id = %s ORDER BY id", (run_id,)
        ).fetchall()
    assert run is not None
    with run_log_context(str(run_id)):
        logger.info(
            "run created run_id=%s suite_id=%s suite_name=%s version=%s system_code=%s "
            "tasks=%d trials=%d pass_k=%s",
            run_id,
            suite_id,
            suite["name"],
            suite["version"],
            suite["system_code"],
            len(task_snapshots),
            len(trials),
            suite["pass_k"],
        )
    return {"run": run, "trials": trials, "system": system}


def list_runs(
    db: Database,
    *,
    system_code: str | None = None,
    state: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if system_code:
        clauses.append("r.system_code = %s")
        params.append(system_code)
    if state:
        clauses.append("r.state = %s")
        params.append(state)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(int(limit))
    return db.fetchall(
        "SELECT r.*, "
        "(SELECT COUNT(*) FROM run_trials t WHERE t.run_id = r.id) AS trial_count, "
        "(SELECT COUNT(*) FROM run_trials t WHERE t.run_id = r.id AND t.state = 'completed' AND t.passed) AS passed_count "
        f"FROM run_record r{where} ORDER BY r.id DESC LIMIT %s",
        tuple(params),
    )


def get_run(db: Database, run_id: int) -> dict[str, Any]:
    row = db.fetchone("SELECT * FROM run_record WHERE id = %s", (run_id,))
    if row is None:
        raise NotFoundError(f"run {run_id} not found")
    return row


def list_run_trials(db: Database, run_id: int) -> list[dict[str, Any]]:
    get_run(db, run_id)
    return db.fetchall(
        "SELECT * FROM run_trials WHERE run_id = %s ORDER BY id", (run_id,)
    )


def get_trial_detail(db: Database, run_id: int, trial_id: int) -> dict[str, Any]:
    trial = db.fetchone(
        "SELECT * FROM run_trials WHERE id = %s AND run_id = %s", (trial_id, run_id)
    )
    if trial is None:
        raise NotFoundError(f"trial {trial_id} not found in run {run_id}")
    graders = db.fetchall(
        "SELECT * FROM run_trial_grader WHERE trial_id = %s ORDER BY id", (trial_id,)
    )
    transcript = build_trial_transcript(db, trial)
    return {
        **trial,
        "graders": graders,
        "transcript": {
            "trace_id": transcript.trace_id,
            "final_answer": transcript.final_answer,
            "steps": [step_to_dict(step) for step in transcript.steps],
        },
    }


def refresh_run(db: Database, run_id: int) -> dict[str, Any]:
    with db.transaction() as conn:
        exists = conn.execute(
            "SELECT id FROM run_record WHERE id = %s FOR UPDATE", (run_id,)
        ).fetchone()
        if exists is None:
            raise NotFoundError(f"run {run_id} not found")
        conn.execute(
            "UPDATE run_record SET state = 'processing' WHERE id = %s", (run_id,)
        )
        conn.execute(
            "UPDATE run_trials SET state = 'updated' WHERE run_id = %s", (run_id,)
        )
        run = conn.execute(
            "SELECT * FROM run_record WHERE id = %s", (run_id,)
        ).fetchone()
    assert run is not None
    with run_log_context(str(run_id)):
        logger.info("run refresh requested run_id=%s", run_id)
    return run


def _pass_at_k(n: int, c: int, k: int) -> float | None:
    if n < k or n <= 0:
        return None
    if c <= 0:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def _pass_pow_k(n: int, c: int, k: int) -> float | None:
    if n < k or n <= 0:
        return None
    if c < k:
        return 0.0
    return comb(c, k) / comb(n, k)


def build_report(db: Database, run_id: int) -> dict[str, Any]:
    run = get_run(db, run_id)
    trials = list_run_trials(db, run_id)
    snapshot = run.get("snapshot") or {}
    suite = snapshot.get("suite") or {}
    pass_k = int(suite.get("pass_k") or 1)

    state_counts: dict[str, int] = defaultdict(int)
    for trial in trials:
        state_counts[trial["state"]] += 1
    completed = [t for t in trials if t["state"] == "completed"]
    passed_trials = [t for t in completed if t["passed"]]
    total = len(trials)

    by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trial in trials:
        by_task[trial["task_id"]].append(trial)
    task_count = len(by_task)
    task_passed = sum(
        1 for group in by_task.values() if group and all(t["passed"] and t["state"] == "completed" for t in group)
    )
    pass_metrics: list[dict[str, Any]] = []
    for k in range(1, pass_k + 1):
        at_values: list[float] = []
        pow_values: list[float] = []
        insufficient = 0
        for group in by_task.values():
            n = len(group)
            c = sum(1 for t in group if t["state"] == "completed" and t["passed"])
            at = _pass_at_k(n, c, k)
            if at is None:
                insufficient += 1
                continue
            pow_value = _pass_pow_k(n, c, k)
            at_values.append(at)
            pow_values.append(pow_value if pow_value is not None else 0.0)
        pass_metrics.append(
            {
                "k": k,
                "pass_at_k": sum(at_values) / len(at_values) if at_values else 0.0,
                "pass_pow_k": sum(pow_values) / len(pow_values) if pow_values else 0.0,
                "evaluated_tasks": len(at_values),
                "insufficient_trials": insufficient,
            }
        )

    grader_rows = db.fetchall(
        "SELECT grader, COUNT(*) AS count, "
        "SUM(CASE WHEN passed THEN 1 ELSE 0 END) AS passed, "
        "AVG(score) AS mean_score "
        "FROM run_trial_grader WHERE run_id = %s GROUP BY grader ORDER BY grader",
        (run_id,),
    )
    grader_stats = [
        {
            "grader": row["grader"],
            "count": int(row["count"]),
            "passed": int(row["passed"] or 0),
            "pass_rate": (int(row["passed"] or 0) / int(row["count"])) if row["count"] else 0.0,
            "mean_score": float(row["mean_score"] or 0.0),
        }
        for row in grader_rows
    ]

    overview = {
        "total_trials": total,
        "state_counts": dict(state_counts),
        "completed_trials": len(completed),
        "passed_trials": len(passed_trials),
        "pass_rate": (len(passed_trials) / len(completed)) if completed else 0.0,
        "overall_score": (
            sum(float(t["score"] or 0.0) for t in completed) / len(completed)
            if completed
            else 0.0
        ),
        "task_count": task_count,
        "task_passed": task_passed,
        "task_pass_rate": (task_passed / task_count) if task_count else 0.0,
    }
    return {
        **run,
        "overview": overview,
        "pass_metrics": pass_metrics,
        "grader_stats": grader_stats,
        "trials": trials,
    }
