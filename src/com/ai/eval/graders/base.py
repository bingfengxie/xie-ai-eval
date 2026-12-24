"""Grader contract and evaluation context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ..config import GraderConfig
from ..domain import Task, GraderResult, AgentRunResult


@dataclass
class EvalContext:
    task: Task
    result: AgentRunResult
    config: GraderConfig

    @property
    def expected(self) -> Any:
        return self.config.params.get("expected", self.task.expected)


class BaseGrader(ABC):
    """One Grader produces exactly one GraderResult per Trial."""

    type = "base"
    default_threshold = 1.0

    def __init__(self, config: GraderConfig) -> None:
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
    async def evaluate(self, context: EvalContext) -> GraderResult: ...

    def result(
        self,
        score: float,
        reason: str,
        *,
        details: dict[str, Any] | None = None,
        passed: bool | None = None,
    ) -> GraderResult:
        score = max(0.0, min(1.0, float(score)))
        if passed is None:
            passed = score >= self.threshold
        return GraderResult(
            grader=self.config.type,
            metric=self.metric,
            score=score,
            passed=passed,
            reason=reason,
            details=details or {},
        )


# Temporary compatibility alias (removed in the contract ticket).
BaseEvaluator = BaseGrader
