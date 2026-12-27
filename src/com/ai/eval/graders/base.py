"""Grader contract and evaluation context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..config import GraderConfig
from ..domain import AgentRunResult, AssertionResult, GraderResult, Task


@dataclass
class EvalContext:
    task: Task
    result: AgentRunResult
    config: GraderConfig
    outcome: dict[str, Any] = field(default_factory=dict)


class BaseGrader(ABC):
    """One Grader produces exactly one GraderResult per Trial.

    A Grader passes only when every one of its Assertions passes; its score is
    the mean of its Assertion scores.
    """

    type = "base"

    def __init__(self, config: GraderConfig) -> None:
        self.config = config
        self.name = config.effective_name()
        self.metric = self.name

    @property
    def weight(self) -> float:
        return self.config.weight

    def assertion(
        self,
        name: str,
        passed: bool,
        *,
        score: float | None = None,
        weight: float = 1.0,
        reason: str = "",
    ) -> AssertionResult:
        if score is None:
            score = 1.0 if passed else 0.0
        return AssertionResult(
            name=name,
            passed=bool(passed),
            score=max(0.0, min(1.0, float(score))),
            weight=float(weight),
            reason=reason,
        )

    @abstractmethod
    async def evaluate(self, context: EvalContext) -> GraderResult: ...

    def result(
        self,
        reason: str = "",
        *,
        assertions: list[AssertionResult] | None = None,
        details: dict[str, Any] | None = None,
        score: float | None = None,
        passed: bool | None = None,
    ) -> GraderResult:
        assertion_list = list(assertions or [])
        if assertions is not None:
            agg_score = (
                sum(a.score for a in assertion_list) / len(assertion_list)
                if assertion_list
                else 0.0
            )
            agg_passed = bool(assertion_list) and all(
                a.passed for a in assertion_list
            )
            if score is None:
                score = agg_score
            if passed is None:
                passed = agg_passed
        if score is None:
            score = 0.0
        score = max(0.0, min(1.0, float(score)))
        if passed is None:
            passed = score >= 1.0
        return GraderResult(
            grader=self.config.type,
            metric=self.metric,
            score=score,
            passed=passed,
            reason=reason,
            assertions=assertion_list,
            details=details or {},
        )
