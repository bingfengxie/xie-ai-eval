"""CSV exports for trial- and metric-level details."""

from __future__ import annotations

import csv
import io
import json

from ..domain import EvaluationRun, TrialResult
from .formatting import run_pass_k


def render_trials_csv(results: list[TrialResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "task_id",
        "trial_index",
        "trial_id",
        "status",
        "passed",
        "score",
        "attempts",
        "latency_ms",
        "total_tokens",
        "cost_usd",
        "input",
        "expected",
        "output",
        "error",
        "metrics",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for trial in results:
        metrics = "; ".join(
            f"{metric.metric}={metric.score:.4f}:{'pass' if metric.passed else 'fail'}"
            for metric in trial.metrics
        )
        writer.writerow(
            {
                "task_id": trial.task_id,
                "trial_index": trial.trial_index,
                "trial_id": trial.trial_id,
                "status": trial.agent_harness.status,
                "passed": "yes" if trial.passed else "no",
                "score": f"{trial.score:.6f}",
                "attempts": trial.agent_harness.attempts,
                "latency_ms": f"{trial.agent_harness.latency_ms:.2f}",
                "total_tokens": trial.agent_harness.total_tokens,
                "cost_usd": f"{trial.agent_harness.cost_usd:.8f}",
                "input": trial.task.input,
                "expected": json.dumps(
                    trial.task.expected, ensure_ascii=False, default=str
                ),
                "output": trial.agent_harness.output,
                "error": trial.agent_harness.error or "",
                "metrics": metrics,
            }
        )
    return buffer.getvalue()


def render_metrics_csv(results: list[TrialResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "task_id",
        "trial_index",
        "trial_id",
        "metric",
        "grader",
        "score",
        "passed",
        "reason",
        "assertions_passed",
        "assertions_total",
        "assertions",
        "details",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for trial in results:
        for metric in trial.metrics:
            writer.writerow(
                {
                    "task_id": trial.task_id,
                    "trial_index": trial.trial_index,
                    "trial_id": trial.trial_id,
                    "metric": metric.metric,
                    "grader": metric.grader,
                    "score": f"{metric.score:.6f}",
                    "passed": "yes" if metric.passed else "no",
                    "reason": metric.reason,
                    "assertions_passed": sum(
                        1 for assertion in metric.assertions if assertion.passed
                    ),
                    "assertions_total": len(metric.assertions),
                    "assertions": json.dumps(
                        [assertion.model_dump(mode="json") for assertion in metric.assertions],
                        ensure_ascii=False,
                        default=str,
                    ),
                    "details": json.dumps(
                        metric.details, ensure_ascii=False, default=str
                    ),
                }
            )
    return buffer.getvalue()


def render_summary_csv(run: EvaluationRun) -> str:
    """One-row aggregate summary including suite kind and pass@k / pass^k."""
    summary = run.summary
    if summary is None:
        return ""
    base_fields = [
        "suite_kind",
        "trial_count",
        "succeeded",
        "failed",
        "skipped",
        "pending",
        "cancelled",
        "passed_trials",
        "trial_pass_rate",
        "overall_score",
        "task_count",
        "task_passed",
        "task_pass_rate",
        "avg_latency_ms",
        "p95_latency_ms",
        "total_tokens",
        "total_cost_usd",
        "duration_s",
    ]
    pass_values: dict[str, object] = {}
    for item in summary.pass_metrics:
        if item.k != run_pass_k(run):
            continue
        pass_values.update(
            {
                f"pass_at_k_{item.k}": f"{item.pass_at_k:.6f}",
                f"pass_pow_k_{item.k}": f"{item.pass_pow_k:.6f}",
                f"pass_evaluated_tasks_{item.k}": item.evaluated_tasks,
                f"pass_insufficient_trials_{item.k}": item.insufficient_trials,
            }
        )
    fieldnames = [*base_fields, *pass_values.keys(), "alerts"]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    row: dict[str, object] = {
        "suite_kind": summary.kind,
        "trial_count": summary.total,
        "succeeded": summary.succeeded,
        "failed": summary.failed,
        "skipped": summary.skipped,
        "pending": summary.pending,
        "cancelled": summary.cancelled,
        "passed_trials": summary.passed,
        "trial_pass_rate": f"{summary.pass_rate:.6f}",
        "overall_score": f"{summary.overall_score:.6f}",
        "task_count": summary.task_count,
        "task_passed": summary.task_passed,
        "task_pass_rate": f"{summary.task_pass_rate:.6f}",
        "avg_latency_ms": f"{summary.avg_latency_ms:.2f}",
        "p95_latency_ms": f"{summary.p95_latency_ms:.2f}",
        "total_tokens": summary.total_tokens,
        "total_cost_usd": f"{summary.total_cost_usd:.8f}",
        "duration_s": f"{summary.duration_s:.3f}",
        "alerts": json.dumps(
            [alert.model_dump(mode="json") for alert in summary.alerts],
            ensure_ascii=False,
        ),
        **pass_values,
    }
    writer.writerow(row)
    return buffer.getvalue()
