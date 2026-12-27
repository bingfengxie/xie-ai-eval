"""Aggregation of per-trial metrics into a run summary and alerts."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass

from ..config import coerce_grader_config
from ..domain import (
    Alert,
    MetricSummary,
    RunStatus,
    RunSummary,
    SuiteKind,
    Task,
    TrialResult,
)
from .pass_metrics import compute_pass_metrics


@dataclass(frozen=True)
class MetricMeta:
    metric: str
    grader: str
    weight: float = 1.0


def metric_metas_from_tasks(tasks: Sequence[Task]) -> list[MetricMeta]:
    """Derive summary metric metadata from the loaded Tasks' Grader configs.

    Graders are keyed by their effective name across Tasks (first seen wins);
    alerting thresholds keep working by Grader/metric name.
    """
    metas: list[MetricMeta] = []
    seen: set[str] = set()
    for task in tasks:
        for raw in task.graders or []:
            config = coerce_grader_config(raw)
            name = config.effective_name()
            if name in seen:
                continue
            seen.add(name)
            metas.append(
                MetricMeta(
                    metric=name,
                    grader=config.type,
                    weight=config.weight,
                )
            )
    return metas


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def build_summary(
    results: list[TrialResult],
    metas: list[MetricMeta],
    *,
    thresholds: dict[str, float] | None = None,
    kind: SuiteKind = "capability",
    started_at: float | None = None,
    finished_at: float | None = None,
) -> RunSummary:
    thresholds = thresholds or {}
    if not thresholds and kind == "regression":
        thresholds = {"overall_pass_rate": 1.0}
    total = len(results)
    succeeded = sum(1 for item in results if item.agent_harness.status == "success")
    failed = sum(1 for item in results if item.agent_harness.status in {"error", "timeout"})
    skipped = sum(1 for item in results if item.agent_harness.status == "skipped")
    pending = sum(
        1
        for item in results
        if item.agent_harness.status in {"hitl_pending", "hitl_expired"}
    )
    cancelled = sum(
        1 for item in results if item.agent_harness.status == "hitl_cancelled"
    )
    passed = sum(1 for item in results if item.passed)

    latencies = [
        item.agent_harness.latency_ms for item in results if item.agent_harness.status != "skipped"
    ]
    total_tokens = sum(item.agent_harness.total_tokens for item in results)
    total_cost = sum(item.agent_harness.cost_usd for item in results)

    by_metric: dict[str, list] = {}
    for item in results:
        for metric in item.metrics:
            by_metric.setdefault(metric.metric, []).append(metric)

    known = {meta.metric: meta for meta in metas}
    ordered_names = [meta.metric for meta in metas]
    ordered_names.extend(name for name in by_metric if name not in known)

    metric_summaries: list[MetricSummary] = []
    for name in ordered_names:
        meta = known.get(name) or MetricMeta(metric=name, grader="unknown")
        values = by_metric.get(name, [])
        count = len(values)
        passed_count = sum(1 for metric in values if metric.passed)
        metric_summaries.append(
            MetricSummary(
                metric=name,
                grader=meta.grader,
                weight=meta.weight,
                count=count,
                passed=passed_count,
                failed=count - passed_count,
                mean_score=(
                    sum(metric.score for metric in values) / count if count else 0.0
                ),
                pass_rate=passed_count / count if count else 0.0,
                assertions_total=sum(len(metric.assertions) for metric in values),
                assertions_passed=sum(
                    1
                    for metric in values
                    for assertion in metric.assertions
                    if assertion.passed
                ),
            )
        )

    weighted = [
        (summary.weight, summary.mean_score)
        for summary in metric_summaries
        if summary.count > 0 and summary.weight > 0
    ]
    overall_score = (
        sum(weight * score for weight, score in weighted)
        / sum(weight for weight, _ in weighted)
        if weighted
        else 0.0
    )
    # Pending HITL trials have no verdict yet; keep them out of the pass-rate
    # denominator so an unfinished approval does not look like a failure.
    evaluated = total - pending
    pass_rate = passed / evaluated if evaluated else 0.0

    started = started_at if started_at is not None else time.time()
    finished = finished_at if finished_at is not None else time.time()
    pass_result = compute_pass_metrics(results)

    summary = RunSummary(
        kind=kind,
        total=total,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        pending=pending,
        cancelled=cancelled,
        passed=passed,
        pass_rate=pass_rate,
        overall_score=overall_score,
        avg_latency_ms=(sum(latencies) / len(latencies)) if latencies else 0.0,
        p95_latency_ms=_percentile(latencies, 0.95),
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
        task_count=pass_result.task_count,
        task_passed=pass_result.task_passed,
        task_pass_rate=pass_result.task_pass_rate,
        pass_metrics=pass_result.pass_metrics,
        metrics=metric_summaries,
        started_at=started,
        finished_at=finished,
        duration_s=max(0.0, finished - started),
    )
    summary.alerts = _build_alerts(metric_summaries, pass_rate, thresholds)
    return summary


def _build_alerts(
    metrics: list[MetricSummary], overall_pass_rate: float, thresholds: dict[str, float]
) -> list[Alert]:
    # No metrics were evaluated (e.g. every trial is HITL-pending): a 0%
    # value here is "not decided yet", not an alert.
    if not any(metric.count for metric in metrics):
        return []
    alerts: list[Alert] = []
    by_name = {metric.metric: metric for metric in metrics}
    for name, threshold in thresholds.items():
        if name == "overall_pass_rate":
            actual = overall_pass_rate
        elif name in by_name:
            if by_name[name].count == 0:
                continue
            actual = by_name[name].pass_rate
        else:
            actual = 0.0
        if actual < threshold:
            alerts.append(
                Alert(
                    metric=name,
                    threshold=threshold,
                    actual=round(actual, 6),
                    level="warning",
                    message=(
                        f"metric {name!r} is at {actual:.2%}, "
                        f"below the threshold {threshold:.2%}"
                    ),
                )
            )
    return alerts


def derive_run_status(summary: RunSummary) -> RunStatus:
    if summary.total == 0:
        return "failed"
    if summary.pending == summary.total:
        return "pending"
    if summary.pending > 0 and summary.succeeded == 0 and summary.cancelled == 0:
        return "partial"
    if summary.succeeded == 0 and summary.cancelled == 0:
        return "failed"
    if (
        summary.succeeded == 0
        and summary.cancelled > 0
        and summary.passed == 0
    ):
        return "failed"
    if summary.pending > 0 or summary.failed > 0 or summary.skipped > 0:
        return "partial"
    return "completed"
