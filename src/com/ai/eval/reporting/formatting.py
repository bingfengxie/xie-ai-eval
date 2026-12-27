"""Formatting helpers shared by report renderers."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any

from ..domain import AssertionResult, EvaluationRun, PassMetricSummary, TrialResult


def fmt_time(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def score(value: float) -> str:
    return f"{value:.4f}"


def md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", "<br>")


def truncate_text(value: Any, limit: int = 1200) -> str:
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... <truncated {len(text) - limit} chars>"


def metric_value(trial: TrialResult, name: str) -> float | None:
    for metric in trial.metrics:
        if metric.metric == name:
            return metric.score
    return None


def trial_mean_score(trial: TrialResult) -> float | None:
    if not trial.metrics:
        return None
    return sum(metric.score for metric in trial.metrics) / len(trial.metrics)


def trace_lines(trial: TrialResult, limit: int = 12) -> list[str]:
    lines = []
    for step in trial.agent_harness.trace.steps[:limit]:
        detail = step.output if step.output is not None else step.error
        lines.append(
            f"[{step.kind}] {step.name or '-'} ({step.duration_ms:.1f} ms): "
            f"{truncate_text(detail, 300)}"
        )
    if len(trial.agent_harness.trace.steps) > limit:
        lines.append(f"... {len(trial.agent_harness.trace.steps) - limit} more steps")
    return lines


def html_escape(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def optional_pct(value: float | None) -> str:
    return pct(value) if value is not None else "-"


def optional_score(value: float | None) -> str:
    return score(value) if value is not None else "-"


def delta_text(value: float | None, *, percent: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.2%}" if percent else f"{value:+.4f}"


def failed_assertion_entries(
    trial: TrialResult,
) -> list[tuple[str, AssertionResult]]:
    """Return ``(metric_name, AssertionResult)`` for every failed Assertion."""
    return [
        (metric.metric, assertion)
        for metric in trial.metrics
        for assertion in metric.assertions
        if not assertion.passed
    ]


def failed_assertion_names(trial: TrialResult) -> list[str]:
    return [
        f"{metric}/{assertion.name}"
        for metric, assertion in failed_assertion_entries(trial)
    ]


def run_pass_k(run: EvaluationRun) -> int:
    """Return the single pass@k / pass^k reporting k for a run.

    New runs persist ``trials.passK`` in their config snapshot; legacy runs
    without it fall back to the default of 1.
    """
    config = run.config if isinstance(run.config, dict) else {}
    trials = config.get("trials") if isinstance(config, dict) else None
    if isinstance(trials, dict):
        raw = trials.get("passK")
        if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
            return raw
    return 1


def pass_metrics_for_k(summary, k: int) -> list[PassMetricSummary]:
    """Return only the ``k`` pass metrics, synthesizing an empty row if absent."""
    metrics = list(getattr(summary, "pass_metrics", []) or [])
    wanted = [item for item in metrics if item.k == k]
    if wanted:
        return wanted
    task_count = int(getattr(summary, "task_count", 0) or 0)
    return [
        PassMetricSummary(
            k=k,
            pass_at_k=0.0,
            pass_pow_k=0.0,
            evaluated_tasks=0,
            insufficient_trials=task_count,
        )
    ]


def visible_pass_metrics(run: EvaluationRun, summary) -> list[PassMetricSummary]:
    """Show only the run's own ``trials.passK`` pass@k / pass^k values."""
    return pass_metrics_for_k(summary, run_pass_k(run))


def unvalidated_task_ids(results: list[TrialResult]) -> list[str]:
    """Task ids without a reference solution (not validated during a run)."""
    return sorted(
        {trial.task_id for trial in results if trial.task.reference_solution is None}
    )
