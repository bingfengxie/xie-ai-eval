"""Pure Assertion aggregation and Task scoring helpers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from ..config import GraderConfig, ScoringConfig
from ..domain import AssertionResult, GraderResult

AssertionMode = Literal["all", "any", "weighted", "mean"]


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def aggregate_assertions(
    assertions: Sequence[AssertionResult],
    mode: AssertionMode | str = "all",
    threshold: float = 1.0,
) -> tuple[float, bool]:
    """Aggregate AssertionResults into a single ``(score, passed)`` pair."""
    if not assertions:
        return 0.0, threshold <= 0.0
    normalized = str(mode).strip().lower()
    scores = [_clamp(a.score) for a in assertions]
    if normalized == "all":
        score = sum(scores) / len(scores)
        return score, all(a.passed for a in assertions)
    if normalized == "any":
        score = max(scores)
        return score, any(a.passed for a in assertions)
    if normalized == "mean":
        score = sum(scores) / len(scores)
        return score, score >= threshold
    if normalized == "weighted":
        total_weight = sum(max(0.0, float(a.weight)) for a in assertions)
        if total_weight <= 0:
            score = sum(scores) / len(scores)
        else:
            score = (
                sum(_clamp(a.score) * max(0.0, float(a.weight)) for a in assertions)
                / total_weight
            )
        return score, score >= threshold
    raise ValueError(f"unknown assertion_mode {mode!r}")


def compute_weighted_score(
    metrics: Sequence[GraderResult],
    graders: Sequence[GraderConfig],
) -> float:
    """Combine Grader scores by configured weight (unused graders ignored)."""
    by_name = {metric.metric: metric for metric in metrics}
    weighted_pairs: list[tuple[float, float]] = []
    for grader in graders:
        name = grader.name or grader.type
        metric = by_name.get(name)
        if metric is not None and grader.weight > 0:
            weighted_pairs.append((float(grader.weight), _clamp(metric.score)))
    total_weight = sum(weight for weight, _ in weighted_pairs)
    if total_weight <= 0:
        return 0.0
    return (
        sum(weight * score for weight, score in weighted_pairs) / total_weight
    )


def compute_task_score(
    metrics: Sequence[GraderResult],
    graders: Sequence[GraderConfig],
    scoring: ScoringConfig,
) -> tuple[bool, float]:
    """Compute Task pass verdict and weighted score from Grader results."""
    by_name = {metric.metric: metric for metric in metrics}
    required_passed = True
    for grader in graders:
        name = grader.name or grader.type
        metric = by_name.get(name)
        if grader.required and (metric is None or not metric.passed):
            required_passed = False
    weighted_score = compute_weighted_score(metrics, graders)

    mode = scoring.mode
    if mode == "binary":
        passed = required_passed
    elif mode == "weighted":
        threshold = scoring.threshold if scoring.threshold is not None else 1.0
        passed = weighted_score >= threshold
    elif mode == "hybrid":
        threshold = scoring.threshold if scoring.threshold is not None else 1.0
        passed = required_passed and weighted_score >= threshold
    else:
        raise ValueError(f"unknown scoring mode {mode!r}")
    return passed, weighted_score
