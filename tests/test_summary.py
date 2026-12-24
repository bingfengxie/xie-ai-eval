from __future__ import annotations

import pytest

from com.ai.eval.config import GraderConfig
from com.ai.eval.domain import (
    Task,
    GraderResult,
    TrialResult,
    AgentRunResult,
)
from com.ai.eval.reporting import (
    MetricMeta,
    build_summary,
    derive_run_status,
    metric_metas_from_config,
)


def _result(
    sample_id: str,
    status: str = "success",
    *,
    passed: bool = True,
    metrics: list[GraderResult] | None = None,
    latency: float = 10.0,
    tokens: int = 5,
    cost: float = 0.01,
) -> TrialResult:
    return TrialResult(
        task=Task(id=sample_id, input="q"),
        agent_harness=AgentRunResult(
            sample_id=sample_id,
            status=status,  # type: ignore[arg-type]
            latency_ms=latency,
            total_tokens=tokens,
            cost_usd=cost,
        ),
        metrics=metrics or [],
        passed=passed,
    )


def _metric(score: float, passed: bool, name: str = "answer") -> GraderResult:
    return GraderResult(grader="contains", metric=name, score=score, passed=passed)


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
        [MetricMeta(metric="answer", grader="contains", required=True, weight=2.0)],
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
        [MetricMeta(metric="answer", grader="contains")],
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
        [MetricMeta(metric="answer", grader="contains")],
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


def test_metric_metas_from_config() -> None:
    metas = metric_metas_from_config(
        [
            GraderConfig(type="contains", name="answer", weight=2.0),
            GraderConfig(type="llm_judge", name="quality", required=False),
        ]
    )
    assert metas[0].metric == "answer"
    assert metas[0].weight == 2.0
    assert metas[1].required is False
    assert metas[1].grader == "llm_judge"


def test_build_summary_counts_assertions() -> None:
    from com.ai.eval.domain import AssertionResult

    metric = GraderResult(
        grader="contains",
        metric="answer",
        score=0.5,
        passed=False,
        assertions=[
            AssertionResult(name="Paris", passed=True, score=1.0),
            AssertionResult(name="France", passed=False, score=0.0),
        ],
    )
    summary = build_summary(
        [_result("s1", passed=False, metrics=[metric])],
        [MetricMeta(metric="answer", grader="contains")],
    )
    assert summary.metrics[0].assertions_total == 2
    assert summary.metrics[0].assertions_passed == 1
