from __future__ import annotations

from pathlib import Path

from com.ai.eval.domain import (
    Alert,
    EvalSample,
    MetricResult,
    RunRecord,
    SampleResult,
    TargetResult,
    TargetTrace,
    TraceStep,
)
from com.ai.eval.reporting import build_summary
from com.ai.eval.storage import SQLiteStore


def _sample_result(sample_id: str = "s1", passed: bool = True) -> SampleResult:
    sample = EvalSample(id=sample_id, input="q", expected="a", metadata={"tag": "x"})
    target = TargetResult(
        sample_id=sample_id,
        output="a" if passed else "b",
        total_tokens=12,
        cost_usd=0.001,
        trace=TargetTrace(
            steps=[
                TraceStep(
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
        MetricResult(
            evaluator="contains",
            metric="answer_contains",
            score=1.0 if passed else 0.0,
            passed=passed,
            reason="ok",
            details={"nested": {"x": 1}},
        ),
        MetricResult(
            evaluator="llm_judge",
            metric="quality",
            score=0.8,
            passed=True,
            reason="fine",
        ),
    ]
    return SampleResult(sample=sample, target=target, metrics=metrics, passed=passed)


def _run(
    run_id: str, results: list[SampleResult], *, started_at: float = 100.0
) -> RunRecord:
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
    return RunRecord(
        id=run_id,
        task_name="task",
        target_name="target",
        status="completed",
        started_at=started_at,
        finished_at=started_at + 1.0,
        config={"name": "task", "nested": {"api_key": "***redacted***"}},
        summary=summary,
    )


def test_save_and_load_run_with_samples_and_metrics(tmp_path: Path) -> None:
    db_path = tmp_path / "eval.db"
    with SQLiteStore(db_path) as store:
        run = _run("run-1", [_sample_result()])
        store.save_run(run, [_sample_result()])
        loaded = store.get_run("run-1")
        assert loaded is not None
        assert loaded.summary is not None
        assert loaded.summary.alerts[0].metric == "demo"
        assert loaded.task_name == "task"

        results = store.get_sample_results("run-1")
        assert len(results) == 1
        result = results[0]
        assert result.sample.metadata == {"tag": "x"}
        assert result.target.attempts == 2
        assert result.target.trace.steps[0].attributes.get("doc_ids") == ["d1"]
        assert [metric.metric for metric in result.metrics] == [
            "answer_contains",
            "quality",
        ]
        assert result.metrics[0].details == {"nested": {"x": 1}}
        assert result.passed is True

    with SQLiteStore(db_path) as reopened:
        assert reopened.get_run("run-1") is not None
        assert len(reopened.get_sample_results("run-1")) == 1
        assert reopened.count_runs() == 1


def test_list_runs_newest_first(tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "eval.db") as store:
        store.save_run(
            _run("old", [_sample_result()], started_at=100.0), [_sample_result()]
        )
        store.save_run(
            _run("new", [_sample_result()], started_at=200.0), [_sample_result()]
        )
        runs = store.list_runs()
        assert [run.id for run in runs] == ["new", "old"]


def test_upsert_run_updates_status(tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "eval.db") as store:
        run = RunRecord(
            id="run-1", task_name="t", target_name="x", status="running", started_at=1.0
        )
        store.upsert_run(run)
        assert store.get_run("run-1").status == "running"  # type: ignore[union-attr]
        run.status = "completed"
        run.error = "done"
        store.upsert_run(run)
        loaded = store.get_run("run-1")
        assert loaded.status == "completed"  # type: ignore[union-attr]
        assert loaded.error == "done"  # type: ignore[union-attr]


def test_save_is_idempotent(tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "eval.db") as store:
        run = _run("run-1", [_sample_result()])
        store.save_run(run, [_sample_result()])
        store.save_run(run, [_sample_result()])
        results = store.get_sample_results("run-1")
        assert len(results) == 1
        assert len(results[0].metrics) == 2


def test_delete_run_cascades(tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "eval.db") as store:
        store.save_run(_run("run-1", [_sample_result()]), [_sample_result()])
        assert store.delete_run("run-1") is True
        assert store.get_run("run-1") is None
        assert store.get_sample_results("run-1") == []
        assert store.delete_run("missing") is False


def test_missing_run_returns_none(tmp_path: Path) -> None:
    with SQLiteStore(tmp_path / "eval.db") as store:
        assert store.get_run("nope") is None
        assert store.get_sample_results("nope") == []


def test_in_memory_store() -> None:
    with SQLiteStore(":memory:") as store:
        store.save_run(_run("run-1", [_sample_result()]), [_sample_result()])
        assert store.count_runs() == 1
        assert store.get_run("run-1") is not None
