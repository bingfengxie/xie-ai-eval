"""Per-Trial evaluation results."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .sample import Task
from .status import SampleStatus
from .trace import TargetResult


class GraderResult(BaseModel):
    """One Grader's verdict on one Trial."""

    evaluator: str
    metric: str
    score: float = 0.0
    passed: bool = False
    reason: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class TrialResult(BaseModel):
    sample: Task
    target: TargetResult
    metrics: list[GraderResult] = Field(default_factory=list)
    passed: bool = False

    @property
    def status(self) -> SampleStatus:
        return self.target.status

    def failed_metrics(self) -> list[GraderResult]:
        return [metric for metric in self.metrics if not metric.passed]


# Temporary compatibility aliases (removed in the contract ticket).
MetricResult = GraderResult
SampleResult = TrialResult
