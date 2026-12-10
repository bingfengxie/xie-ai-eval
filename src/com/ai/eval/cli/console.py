"""Console formatting and progress output."""

from __future__ import annotations

import sys
from datetime import datetime

from ..application import RunOutcome
from ..domain import SampleResult


def format_time(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def progress_printer(task_name: str):
    def callback(completed: int, total: int, result: SampleResult) -> None:
        status = (
            "PASS"
            if result.passed
            else ("SKIP" if result.target.status == "skipped" else "FAIL")
        )
        metrics = " ".join(
            f"{metric.metric}={metric.score:.2f}" for metric in result.metrics
        )
        detail = result.target.error or ""
        if not detail and not result.passed:
            detail = "; ".join(
                metric.reason
                for metric in result.metrics
                if not metric.passed and metric.reason
            )
        suffix = f" error={detail[:300]}" if detail else ""
        print(
            f"[{task_name}] {completed}/{total} {result.sample.id} "
            f"{status} {metrics}{suffix}".rstrip(),
            flush=True,
        )

    return callback


def print_outcome(outcome: RunOutcome) -> None:
    summary = outcome.run.summary
    print()
    print(f"Run:       {outcome.run.id}")
    print(f"Task:      {outcome.run.task_name}")
    print(f"Target:    {outcome.run.target_name}")
    print(f"Status:    {outcome.run.status}")
    if summary is not None:
        print(
            f"Samples:   {summary.passed}/{summary.total} passed "
            f"({pct(summary.pass_rate)})"
        )
        print(f"Score:     {summary.overall_score:.4f}")
        print(
            f"Latency:   avg {summary.avg_latency_ms:.1f} ms, "
            f"p95 {summary.p95_latency_ms:.1f} ms"
        )
        print(
            f"Cost:      {summary.total_tokens} tokens, ${summary.total_cost_usd:.6f}"
        )
        for alert in summary.alerts:
            print(f"ALERT:     {alert.message}", file=sys.stderr)
    for name, path in outcome.artifacts.items():
        print(f"{name}: {path}")
