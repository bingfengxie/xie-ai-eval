"""Task scoring helpers (no per-Grader ``required`` marker)."""

from __future__ import annotations

from collections.abc import Sequence

from ..config import GraderConfig, ScoringConfig
from ..domain import GraderResult


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def compute_weighted_score(
    metrics: Sequence[GraderResult],
    graders: Sequence[GraderConfig],
) -> float:
    """Combine Grader scores by configured weight (unused graders ignored)."""
    by_name = {metric.metric: metric for metric in metrics}
    weighted_pairs: list[tuple[float, float]] = []
    for grader in graders:
        name = grader.effective_name()
        metric = by_name.get(name)
        if metric is not None and grader.weight > 0:
            weighted_pairs.append((float(grader.weight), _clamp(metric.score)))
    total_weight = sum(weight for weight, _ in weighted_pairs)
    if total_weight <= 0:
        return 0.0
    return sum(weight * score for weight, score in weighted_pairs) / total_weight


def compute_task_score(
    metrics: Sequence[GraderResult],
    graders: Sequence[GraderConfig],
    scoring: ScoringConfig,
) -> tuple[bool, float]:
    """Compute Task pass verdict and weighted score from Grader results.

    - ``binary``: every Grader passes.
    - ``weighted``: weighted Grader score >= ``scoring.threshold``.
    - ``hybrid``: every Grader passes AND weighted score >= threshold.
    """
    by_name = {metric.metric: metric for metric in metrics}
    all_passed = True
    for grader in graders:
        name = grader.effective_name()
        metric = by_name.get(name)
        if metric is None or not metric.passed:
            all_passed = False
    weighted_score = compute_weighted_score(metrics, graders)

    mode = scoring.mode
    if mode == "binary":
        passed = all_passed
    elif mode == "weighted":
        threshold = scoring.threshold if scoring.threshold is not None else 1.0
        passed = weighted_score >= threshold
    elif mode == "hybrid":
        threshold = scoring.threshold if scoring.threshold is not None else 1.0
        passed = all_passed and weighted_score >= threshold
    else:
        raise ValueError(f"unknown scoring mode {mode!r}")
    return passed, weighted_score
