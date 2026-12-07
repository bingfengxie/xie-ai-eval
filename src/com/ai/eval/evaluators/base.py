"""Evaluator contract and evaluation context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ..config import EvaluatorConfig
from ..domain import EvalSample, MetricResult, TargetResult


@dataclass
class EvalContext:
    sample: EvalSample
    result: TargetResult
    config: EvaluatorConfig

    @property
    def expected(self) -> Any:
        return self.config.params.get("expected", self.sample.expected)


class BaseEvaluator(ABC):
    """One evaluator produces exactly one metric per sample."""

    type = "base"
    default_threshold = 1.0

    def __init__(self, config: EvaluatorConfig) -> None:
        self.config = config
        self.name = config.name or config.type
        self.metric = self.name
        self.threshold = (
            config.threshold if config.threshold is not None else self.default_threshold
        )

    @property
    def weight(self) -> float:
        return self.config.weight

    @property
    def required(self) -> bool:
        return self.config.required

    @abstractmethod
    async def evaluate(self, context: EvalContext) -> MetricResult: ...

    def result(
        self,
        score: float,
        reason: str,
        *,
        details: dict[str, Any] | None = None,
        passed: bool | None = None,
    ) -> MetricResult:
        score = max(0.0, min(1.0, float(score)))
        if passed is None:
            passed = score >= self.threshold
        return MetricResult(
            evaluator=self.config.type,
            metric=self.metric,
            score=score,
            passed=passed,
            reason=reason,
            details=details or {},
        )
