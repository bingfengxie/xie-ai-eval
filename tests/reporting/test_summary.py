from __future__ import annotations

import pytest

from com.ai.eval.config import GraderConfig
from com.ai.eval.domain import (
    AgentRunResult,
    GraderResult,
    Task,
    TrialResult,
)
from com.ai.eval.reporting import (
    MetricMeta,
    build_summary,
    derive_run_status,
    metric_metas_from_tasks,
)


def _result(
    trial_id: str,
    status: str = "success",
    *,
    passed: bool = True,
    metrics: list[GraderResult] | None = None,
    latency: float = 10.0,
    tokens: int = 5,
    cost: float = 0.01,
) -> TrialResult:
    return TrialResult(
        task=Task(id=trial_id, input="q"),
        agent_harness=AgentRunResult(
            trial_id=trial_id,
            status=status,  # type: ignore[arg-type]
            latency_ms=latency,
            total_tokens=tokens,
            cost_usd=cost,
        ),
        metrics=metrics or [],
        passed=passed,
    )


def _metric(score: float, passed: bool, name: str = "answer") -> GraderResult:
    return GraderResult(grader="transcript", metric=name, score=score, passed=passed)


def test_build_summary_counts_metrics_and_scores() -> None:
    results = [
        _result("s1", metrics=[_metric(1.0, True)], latency=10, tokens=10, cost=0.01),
        _result(
            "s2",
            passed=False,
            metrics=[_metric(0.0, False)],
            latency=20,
            tokens=20,
            cost=0.02,
        ),
        _result(
            "s3",
            status="error",
            passed=False,
            metrics=[],
            latency=5,
            tokens=0,
            cost=0.0,
        ),
        _result(
            "s4",
            status="skipped",
            passed=False,
            metrics=[],
            latency=0,
            tokens=0,
            cost=0.0,
        ),
    ]
    summary = build_summary(
        results,
        [MetricMeta(metric="answer", grader="transcript", weight=2.0)],
        started_at=100.0,
        finished_at=102.0,
    )
    assert summary.total == 4
    assert summary.succeeded == 2
    assert summary.failed == 1
    assert summary.skipped == 1
    assert summary.passed == 1
    assert summary.pass_rate == 0.25
    assert summary.overall_score == 0.5
    assert summary.total_tokens == 30
    assert summary.total_cost_usd == 0.03
    assert summary.avg_latency_ms == pytest.approx(35 / 3)
    assert summary.p95_latency_ms > 0
    assert summary.metrics[0].count == 2
    assert summary.metrics[0].passed == 1
    assert summary.metrics[0].pass_rate == 0.5
    assert summary.duration_s == 2.0


def test_build_summary_alerts_for_metric_and_overall() -> None:
    results = [
        _result("s1", metrics=[_metric(1.0, True)]),
        _result("s2", passed=False, metrics=[_metric(0.0, False)]),
    ]
    summary = build_summary(
        results,
        [MetricMeta(metric="answer", grader="transcript")],
        thresholds={"answer": 0.9, "overall_pass_rate": 0.9, "missing_metric": 0.5},
    )
    assert {alert.metric for alert in summary.alerts} == {
        "answer",
        "overall_pass_rate",
        "missing_metric",
    }
    missing = next(
        alert for alert in summary.alerts if alert.metric == "missing_metric"
    )
    assert missing.actual == 0.0


def test_no_data_metrics_stay_zero() -> None:
    summary = build_summary(
        [_result("s1", status="error", passed=False)],
        [MetricMeta(metric="answer", grader="transcript")],
    )
    assert summary.metrics[0].count == 0
    assert summary.metrics[0].pass_rate == 0.0
    assert summary.overall_score == 0.0


def test_derive_run_status() -> None:
    assert derive_run_status(build_summary([], [])) == "failed"
    assert derive_run_status(build_summary([_result("s1")], [])) == "completed"
    assert (
        derive_run_status(
            build_summary([_result("s1"), _result("s2", status="error")], [])
        )
        == "partial"
    )
    assert (
        derive_run_status(build_summary([_result("s1", status="skipped")], []))
        == "failed"
    )


def test_metric_metas_derive_from_task_graders() -> None:
    tasks = [
        Task(
            id="t1",
            input="q",
            graders=[
                GraderConfig(type="transcript", name="answer", max_turns=1, weight=2.0),
                GraderConfig(type="state_check", name="state", expect={"a": 1}),
            ],
        ),
        Task(
            id="t2",
            input="q",
            graders=[
                GraderConfig(type="transcript", name="answer", max_turns=2),
            ],
        ),
    ]
    metas = metric_metas_from_tasks(tasks)
    assert [meta.metric for meta in metas] == ["answer", "state"]
    assert metas[0].weight == 2.0
    assert metas[0].grader == "transcript"
    assert metas[1].grader == "state_check"


def test_build_summary_counts_assertions() -> None:
    from com.ai.eval.domain import AssertionResult

    metric = GraderResult(
        grader="transcript",
        metric="answer",
        score=0.5,
        passed=False,
        assertions=[
            AssertionResult(name="max_turns", passed=True, score=1.0),
            AssertionResult(name="required_tool:x", passed=False, score=0.0),
        ],
    )
    summary = build_summary(
        [_result("s1", passed=False, metrics=[metric])],
        [MetricMeta(metric="answer", grader="transcript")],
    )
    assert summary.metrics[0].assertions_total == 2
    assert summary.metrics[0].assertions_passed == 1
