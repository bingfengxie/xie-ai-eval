"""Grader contract and evaluation context."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..config import GraderConfig
from ..domain import AgentRunResult, AssertionResult, GraderResult, Task
from .scoring import aggregate_assertions


@dataclass
class EvalContext:
    task: Task
    result: AgentRunResult
    config: GraderConfig
    outcome: dict[str, Any] = field(default_factory=dict)

    @property
    def expected(self) -> Any:
        return self.config.params.get("expected", self.task.expected)


class BaseGrader(ABC):
    """One Grader produces exactly one GraderResult per Trial."""

    type = "base"
    default_threshold = 1.0
    default_assertion_mode = "all"

    def __init__(self, config: GraderConfig) -> None:
        self.config = config
        self.name = config.name or config.type
        self.metric = self.name
        self.threshold = (
            config.threshold if config.threshold is not None else self.default_threshold
        )
        explicit_mode = "assertion_mode" in getattr(config, "model_fields_set", set())
        self.assertion_mode_explicit = explicit_mode
        self.assertion_mode = (
            config.assertion_mode
            if explicit_mode
            else self._default_assertion_mode(config)
        )
        self._assertion_weights = {item.name: item.weight for item in config.assertions}
        self._assertion_descriptions = {
            item.name: item.description for item in config.assertions
        }

    def _default_assertion_mode(self, config: GraderConfig) -> str:
        return self.default_assertion_mode

    @property
    def weight(self) -> float:
        return self.config.weight

    @property
    def required(self) -> bool:
        return self.config.required

    def assertion(
        self,
        name: str,
        passed: bool,
        *,
        score: float | None = None,
        weight: float | None = None,
        reason: str = "",
    ) -> AssertionResult:
        if score is None:
            score = 1.0 if passed else 0.0
        if weight is None:
            weight = self._assertion_weights.get(name, 1.0)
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
        score: float | None = None,
        reason: str = "",
        *,
        assertions: list[AssertionResult] | None = None,
        details: dict[str, Any] | None = None,
        passed: bool | None = None,
    ) -> GraderResult:
        assertion_list = list(assertions or [])
        if assertions is not None:
            agg_score, agg_passed = aggregate_assertions(
                assertion_list, self.assertion_mode, self.threshold
            )
            if score is None:
                score = agg_score
            if passed is None:
                passed = agg_passed
        if score is None:
            score = 0.0
        score = max(0.0, min(1.0, float(score)))
        if passed is None:
            passed = score >= self.threshold
        return GraderResult(
            grader=self.config.type,
            metric=self.metric,
            score=score,
            passed=passed,
            reason=reason,
            assertions=assertion_list,
            details=details or {},
        )
