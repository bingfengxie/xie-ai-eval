"""CSV exports for trial- and metric-level details."""

from __future__ import annotations

import csv
import io
import json

from ..domain import TrialResult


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
