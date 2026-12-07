"""Per-sample evaluation results."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .sample import EvalSample
from .status import SampleStatus
from .trace import TargetResult


class MetricResult(BaseModel):
    """One evaluator's verdict on one sample."""

    evaluator: str
    metric: str
    score: float = 0.0
    passed: bool = False
    reason: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class SampleResult(BaseModel):
    sample: EvalSample
    target: TargetResult
    metrics: list[MetricResult] = Field(default_factory=list)
    passed: bool = False

    @property
    def status(self) -> SampleStatus:
        return self.target.status

    def failed_metrics(self) -> list[MetricResult]:
        return [metric for metric in self.metrics if not metric.passed]
