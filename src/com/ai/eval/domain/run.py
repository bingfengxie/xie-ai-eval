"""Run-level summaries and persisted run records."""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from .status import RunStatus, SuiteKind


class MetricSummary(BaseModel):
    metric: str
    grader: str = ""
    required: bool = True
    weight: float = 1.0
    count: int = 0
    passed: int = 0
    failed: int = 0
    mean_score: float = 0.0
    pass_rate: float = 0.0
    assertions_total: int = 0
    assertions_passed: int = 0


class PassMetricSummary(BaseModel):
    k: int
    pass_at_k: float = 0.0
    pass_pow_k: float = 0.0
    evaluated_tasks: int = 0
    insufficient_trials: int = 0


class Alert(BaseModel):
    metric: str
    threshold: float
    actual: float
    level: Literal["warning", "critical"] = "warning"
    message: str


class RunSummary(BaseModel):
    kind: SuiteKind = "capability"
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    pending: int = 0
    cancelled: int = 0
    passed: int = 0
    pass_rate: float = 0.0
    overall_score: float = 0.0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    task_count: int = 0
    task_passed: int = 0
    task_pass_rate: float = 0.0
    pass_metrics: list[PassMetricSummary] = Field(default_factory=list)
    metrics: list[MetricSummary] = Field(default_factory=list)
    alerts: list[Alert] = Field(default_factory=list)
    started_at: float = Field(default_factory=time.time)
    finished_at: float | None = None
    duration_s: float = 0.0


class EvaluationRun(BaseModel):
    """A persisted evaluation run."""

    id: str
    task_name: str
    target_name: str
    status: RunStatus = "pending"
    started_at: float = Field(default_factory=time.time)
    finished_at: float | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    summary: RunSummary | None = None
    error: str | None = None
    suite_version: str | None = None

    @property
    def duration_s(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.time()
        return max(0.0, end - self.started_at)
