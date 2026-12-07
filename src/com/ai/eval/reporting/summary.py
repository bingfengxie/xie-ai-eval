"""Aggregation of per-sample metrics into a run summary and alerts."""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..config import EvaluatorConfig
from ..domain import Alert, MetricSummary, RunStatus, RunSummary, SampleResult


@dataclass(frozen=True)
class MetricMeta:
    metric: str
    evaluator: str
    required: bool = True
    weight: float = 1.0


def metric_metas_from_config(evaluators: list[EvaluatorConfig]) -> list[MetricMeta]:
    return [
        MetricMeta(
            metric=config.name or config.type,
            evaluator=config.type,
            required=config.required,
            weight=config.weight,
        )
        for config in evaluators
    ]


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
    results: list[SampleResult],
    metas: list[MetricMeta],
    *,
    thresholds: dict[str, float] | None = None,
    started_at: float | None = None,
    finished_at: float | None = None,
) -> RunSummary:
    thresholds = thresholds or {}
    total = len(results)
    succeeded = sum(1 for item in results if item.target.status == "success")
    failed = sum(1 for item in results if item.target.status in {"error", "timeout"})
    skipped = sum(1 for item in results if item.target.status == "skipped")
    passed = sum(1 for item in results if item.passed)

    latencies = [
        item.target.latency_ms for item in results if item.target.status != "skipped"
    ]
    total_tokens = sum(item.target.total_tokens for item in results)
    total_cost = sum(item.target.cost_usd for item in results)

    by_metric: dict[str, list] = {}
    for item in results:
        for metric in item.metrics:
            by_metric.setdefault(metric.metric, []).append(metric)

    known = {meta.metric: meta for meta in metas}
    ordered_names = [meta.metric for meta in metas]
    ordered_names.extend(name for name in by_metric if name not in known)

    metric_summaries: list[MetricSummary] = []
    for name in ordered_names:
        meta = known.get(name) or MetricMeta(metric=name, evaluator="unknown")
        values = by_metric.get(name, [])
        count = len(values)
        passed_count = sum(1 for metric in values if metric.passed)
        metric_summaries.append(
            MetricSummary(
                metric=name,
                evaluator=meta.evaluator,
                required=meta.required,
                weight=meta.weight,
                count=count,
                passed=passed_count,
                failed=count - passed_count,
                mean_score=(
                    sum(metric.score for metric in values) / count if count else 0.0
                ),
                pass_rate=passed_count / count if count else 0.0,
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
    pass_rate = passed / total if total else 0.0

    started = started_at if started_at is not None else time.time()
    finished = finished_at if finished_at is not None else time.time()

    summary = RunSummary(
        total=total,
        succeeded=succeeded,
        failed=failed,
        skipped=skipped,
        passed=passed,
        pass_rate=pass_rate,
        overall_score=overall_score,
        avg_latency_ms=(sum(latencies) / len(latencies)) if latencies else 0.0,
        p95_latency_ms=_percentile(latencies, 0.95),
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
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
    alerts: list[Alert] = []
    by_name = {metric.metric: metric for metric in metrics}
    for name, threshold in thresholds.items():
        if name == "overall_pass_rate":
            actual = overall_pass_rate
        elif name in by_name:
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
    if summary.total == 0 or summary.succeeded == 0:
        return "failed"
    if summary.failed > 0 or summary.skipped > 0:
        return "partial"
    return "completed"
