"""pass@k / pass^k metrics over Multi-Trial results."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import comb

from ..domain import PassMetricSummary, TrialResult


@dataclass(frozen=True)
class PassMetricsResult:
    task_count: int
    task_passed: int
    task_pass_rate: float
    pass_metrics: list[PassMetricSummary]


def pass_at_k(n: int, c: int, k: int) -> float | None:
    """Probability that at least one of k Trials succeeds (unbiased estimator)."""
    if k < 1:
        raise ValueError("k must be >= 1")
    if n < k or n <= 0:
        return None
    if c <= 0:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def pass_pow_k(n: int, c: int, k: int) -> float | None:
    """Probability that all k Trials succeed (unbiased estimator)."""
    if k < 1:
        raise ValueError("k must be >= 1")
    if n < k or n <= 0:
        return None
    if c < k:
        return 0.0
    return comb(c, k) / comb(n, k)


def _completed(trial: TrialResult) -> bool:
    return trial.agent_harness.status not in {
        "hitl_pending",
        "hitl_expired",
        "skipped",
    }


def compute_pass_metrics(
    trials: list[TrialResult], *, max_k: int | None = None
) -> PassMetricsResult:
    by_task: dict[str, list[TrialResult]] = defaultdict(list)
    for trial in trials:
        by_task[trial.task_id].append(trial)

    task_count = len(by_task)
    task_passed = sum(
        1
        for group in by_task.values()
        if group and all(trial.passed for trial in group)
    )
    task_pass_rate = task_passed / task_count if task_count else 0.0

    counts: list[tuple[int, int]] = []
    for group in by_task.values():
        completed = [trial for trial in group if _completed(trial)]
        counts.append((len(completed), sum(1 for trial in completed if trial.passed)))

    if max_k is None:
        max_k = max((len(group) for group in by_task.values()), default=0)
    pass_metrics: list[PassMetricSummary] = []
    for k in range(1, max_k + 1):
        at_values: list[float] = []
        pow_values: list[float] = []
        insufficient = 0
        for n, c in counts:
            at = pass_at_k(n, c, k)
            if at is None:
                insufficient += 1
                continue
            at_values.append(at)
            value = pass_pow_k(n, c, k)
            pow_values.append(value if value is not None else 0.0)
        pass_metrics.append(
            PassMetricSummary(
                k=k,
                pass_at_k=(sum(at_values) / len(at_values)) if at_values else 0.0,
                pass_pow_k=(sum(pow_values) / len(pow_values)) if pow_values else 0.0,
                evaluated_tasks=len(at_values),
                insufficient_trials=insufficient,
            )
        )
    return PassMetricsResult(
        task_count=task_count,
        task_passed=task_passed,
        task_pass_rate=task_pass_rate,
        pass_metrics=pass_metrics,
    )
