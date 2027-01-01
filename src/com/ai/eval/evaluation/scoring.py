"""Unified scoring rules (design doc 8.3)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


def clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def compute_task_score(
    grader_results: Sequence[Any],
    grader_items: Sequence[dict[str, Any]],
    scoring: dict[str, Any],
) -> tuple[bool, float]:
    """Compute (passed, score) for one trial.

    ``grader_results`` are objects/dicts exposing ``grader``, ``score`` and
    ``passed``.  All modes compute weighted score, but binary ignores weights
    and threshold: passed = all graders passed, score = 1.0 / 0.0.
    """
    by_type: dict[str, Any] = {}
    for result in grader_results:
        grader = result["grader"] if isinstance(result, dict) else result.grader
        by_type[grader] = result

    def _score(result: Any) -> float:
        return clamp(result["score"] if isinstance(result, dict) else result.score)

    def _passed(result: Any) -> bool:
        return bool(result["passed"] if isinstance(result, dict) else result.passed)

    all_passed = True
    for item in grader_items:
        result = by_type.get(item["type"])
        if result is None or not _passed(result):
            all_passed = False

    weighted_pairs: list[tuple[float, float]] = []
    for item in grader_items:
        result = by_type.get(item["type"])
        if result is None:
            continue
        weight = float(item.get("weight", 1.0))
        if weight > 0:
            weighted_pairs.append((weight, _score(result)))
    total_weight = sum(weight for weight, _ in weighted_pairs)
    weighted_score = (
        sum(weight * score for weight, score in weighted_pairs) / total_weight
        if total_weight > 0
        else 0.0
    )

    mode = scoring.get("mode", "hybrid")
    if mode == "binary":
        return all_passed, 1.0 if all_passed else 0.0
    threshold = float(scoring.get("threshold", 1.0))
    if mode == "weighted":
        return weighted_score >= threshold, weighted_score
    if mode == "hybrid":
        return all_passed and weighted_score >= threshold, weighted_score
    raise ValueError(f"unknown scoring mode {mode!r}")
