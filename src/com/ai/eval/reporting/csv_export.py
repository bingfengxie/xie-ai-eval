"""CSV exports for sample- and metric-level details."""

from __future__ import annotations

import csv
import io
import json

from ..domain import SampleResult


def render_samples_csv(results: list[SampleResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "sample_id",
        "status",
        "passed",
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
    for sample in results:
        metrics = "; ".join(
            f"{metric.metric}={metric.score:.4f}:{'pass' if metric.passed else 'fail'}"
            for metric in sample.metrics
        )
        writer.writerow(
            {
                "sample_id": sample.sample.id,
                "status": sample.target.status,
                "passed": "yes" if sample.passed else "no",
                "attempts": sample.target.attempts,
                "latency_ms": f"{sample.target.latency_ms:.2f}",
                "total_tokens": sample.target.total_tokens,
                "cost_usd": f"{sample.target.cost_usd:.8f}",
                "input": sample.sample.input,
                "expected": json.dumps(
                    sample.sample.expected, ensure_ascii=False, default=str
                ),
                "output": sample.target.output,
                "error": sample.target.error or "",
                "metrics": metrics,
            }
        )
    return buffer.getvalue()


def render_metrics_csv(results: list[SampleResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "sample_id",
        "metric",
        "evaluator",
        "score",
        "passed",
        "reason",
        "details",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for sample in results:
        for metric in sample.metrics:
            writer.writerow(
                {
                    "sample_id": sample.sample.id,
                    "metric": metric.metric,
                    "evaluator": metric.evaluator,
                    "score": f"{metric.score:.6f}",
                    "passed": "yes" if metric.passed else "no",
                    "reason": metric.reason,
                    "details": json.dumps(
                        metric.details, ensure_ascii=False, default=str
                    ),
                }
            )
    return buffer.getvalue()
