from __future__ import annotations

import uuid

from com.ai.eval.domain import (
    Alert,
    Task,
    GraderResult,
    EvaluationRun,
    TrialResult,
    AgentRunResult,
    Transcript,
    TranscriptStep,
)
from com.ai.eval.reporting import build_summary
from com.ai.eval.storage import PostgresStore


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _sample_result(trial_id: str = "s1", passed: bool = True) -> TrialResult:
    sample = Task(id=trial_id, input="q", expected="a", metadata={"tag": "x"})
    target = AgentRunResult(
        trial_id=trial_id,
        output="a" if passed else "b",
        total_tokens=12,
        cost_usd=0.001,
        trace=Transcript(
            steps=[
                TranscriptStep(
                    step_id="retriever-d1",
                    kind="RETRIEVER",
                    name="kb",
                    attributes={"doc_ids": ["d1"]},
                )
            ],
            final_answer="a" if passed else "b",
        ),
        attempts=2,
    )
    metrics = [
        GraderResult(
            grader="contains",
            metric="answer_contains",
            score=1.0 if passed else 0.0,
            passed=passed,
            reason="ok",
            details={"nested": {"x": 1}},
        ),
        GraderResult(
            grader="llm_judge",
            metric="quality",
            score=0.8,
            passed=True,
            reason="fine",
        ),
    ]
    return TrialResult(
        task=sample,
        agent_harness=target,
        metrics=metrics,
        passed=passed,
        outcome={"answer": "a" if passed else "b", "checks": [1, 2]},
    )


def _run(
    run_id: str, results: list[TrialResult], *, started_at: float = 100.0
) -> EvaluationRun:
    summary = build_summary(
        results,
        [],
        thresholds={"overall_pass_rate": 0.5},
        started_at=started_at,
        finished_at=started_at + 1.0,
    )
    summary.alerts.append(
        Alert(metric="demo", threshold=0.9, actual=0.1, message="demo alert")
    )
    return EvaluationRun(
        id=run_id,
        task_name="task",
        target_name="target",
        status="completed",
        started_at=started_at,
        finished_at=started_at + 1.0,
        config={"name": "task", "nested": {"api_key": "***redacted***"}},
        summary=summary,
    )


def test_save_and_load_run_with_samples_and_metrics(store: PostgresStore) -> None:
    run_id = _unique("run")
    try:
        run = _run(run_id, [_sample_result()])
        store.save_run(run, [_sample_result()])
        loaded = store.get_run(run_id)
        assert loaded is not None
        assert loaded.summary is not None
        assert loaded.summary.alerts[0].metric == "demo"
        assert loaded.task_name == "task"

        results = store.get_trial_results(run_id)
        assert len(results) == 1
        result = results[0]
        assert result.task.metadata == {"tag": "x"}
        assert result.agent_harness.attempts == 2
        assert result.agent_harness.trace.steps[0].attributes.get("doc_ids") == ["d1"]
        assert [metric.metric for metric in result.metrics] == [
            "answer_contains",
            "quality",
        ]
        assert result.metrics[0].details == {"nested": {"x": 1}}
        assert result.passed is True
        assert result.outcome == {"answer": "a", "checks": [1, 2]}

        with PostgresStore(store.dsn) as reopened:
            assert reopened.get_run(run_id) is not None
            assert len(reopened.get_trial_results(run_id)) == 1
    finally:
        store.delete_run(run_id)


def test_list_runs_newest_first(store: PostgresStore) -> None:
    old_id = _unique("old")
    new_id = _unique("new")
    try:
        store.save_run(
            _run(old_id, [_sample_result()], started_at=100.0), [_sample_result()]
        )
        store.save_run(
            _run(new_id, [_sample_result()], started_at=200.0), [_sample_result()]
        )
        own_ids = {old_id, new_id}
        runs = [run for run in store.list_runs(limit=10_000) if run.id in own_ids]
        assert [run.id for run in runs] == [new_id, old_id]
    finally:
        store.delete_run(old_id)
        store.delete_run(new_id)


def test_upsert_run_updates_status(store: PostgresStore) -> None:
    run_id = _unique("run")
    run = EvaluationRun(
        id=run_id, task_name="t", target_name="x", status="running", started_at=1.0
    )
    try:
        store.upsert_run(run)
        assert store.get_run(run_id).status == "running"  # type: ignore[union-attr]
        run.status = "completed"
        run.error = "done"
        store.upsert_run(run)
        loaded = store.get_run(run_id)
        assert loaded.status == "completed"  # type: ignore[union-attr]
        assert loaded.error == "done"  # type: ignore[union-attr]
    finally:
        store.delete_run(run_id)


def test_save_is_idempotent(store: PostgresStore) -> None:
    run_id = _unique("run")
    try:
        run = _run(run_id, [_sample_result()])
        store.save_run(run, [_sample_result()])
        store.save_run(run, [_sample_result()])
        results = store.get_trial_results(run_id)
        assert len(results) == 1
        assert len(results[0].metrics) == 2
    finally:
        store.delete_run(run_id)


def test_delete_run_cascades(store: PostgresStore) -> None:
    run_id = _unique("run")
    missing_id = _unique("missing")
    try:
        store.save_run(_run(run_id, [_sample_result()]), [_sample_result()])
        assert store.delete_run(run_id) is True
        assert store.get_run(run_id) is None
        assert store.get_trial_results(run_id) == []
        assert store.delete_run(missing_id) is False
    finally:
        store.delete_run(run_id)


def test_missing_run_returns_none(store: PostgresStore) -> None:
    missing_id = _unique("missing")
    assert store.get_run(missing_id) is None
    assert store.get_trial_results(missing_id) == []


def test_count_runs(store: PostgresStore) -> None:
    run_id = _unique("run")
    before = store.count_runs()
    try:
        store.save_run(_run(run_id, [_sample_result()]), [_sample_result()])
        assert store.count_runs() == before + 1
        assert store.get_run(run_id) is not None
    finally:
        store.delete_run(run_id)
    assert store.count_runs() == before


def test_storage_uses_trial_tables_and_composite_key(store: PostgresStore) -> None:
    run_id = _unique("run")
    task_id = _unique("task")
    try:
        run = _run(run_id, [])
        trial1 = _sample_result(task_id)
        trial2 = _sample_result(task_id)
        trial2.trial_index = 2
        trial2.trial_id = f"{task_id}#trial-2"
        trial2.passed = False
        store.save_run(run, [trial1, trial2])

        tables = {
            row["table_name"]
            for row in store._conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            ).fetchall()
        }
        assert {"trials", "trial_graders", "trial_hitl"} <= tables
        assert not ({"samples", "sample_metrics", "sample_hitl"} & tables)

        loaded = store.get_trial_results(run_id)
        assert [(item.task_id, item.trial_index, item.trial_id) for item in loaded] == [
            (task_id, 1, f"{task_id}#trial-1"),
            (task_id, 2, f"{task_id}#trial-2"),
        ]
        assert [item.passed for item in loaded] == [True, False]
        assert len(loaded[0].metrics) == 2
        assert len(loaded[1].metrics) == 2
    finally:
        store.delete_run(run_id)


def test_schema_migration_clears_legacy_tables_and_preserves_runs(store: PostgresStore) -> None:
    run_id = _unique("run")
    try:
        run = EvaluationRun(
            id=run_id,
            task_name="migration-check",
            target_name="x",
            status="running",
            started_at=1.0,
        )
        store.upsert_run(run)
        with store._lock, store._conn.transaction():
            store._conn.execute(
                "CREATE TABLE IF NOT EXISTS samples (trial_id TEXT PRIMARY KEY)"
            )
            store._conn.execute(
                "CREATE TABLE IF NOT EXISTS sample_hitl (trial_id TEXT)"
            )
            store._conn.execute(
                "CREATE TABLE IF NOT EXISTS sample_metrics (trial_id TEXT)"
            )
            store._conn.execute(
                "INSERT INTO samples (trial_id) VALUES ('legacy-row') "
                "ON CONFLICT DO NOTHING"
            )
        with PostgresStore(store.dsn) as migrated:
            tables = {
                row["table_name"]
                for row in migrated._conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                ).fetchall()
            }
            assert {"trials", "trial_graders", "trial_hitl"} <= tables
            assert not ({"samples", "sample_metrics", "sample_hitl"} & tables)
            assert migrated.get_run(run_id) is not None
    finally:
        store.delete_run(run_id)
