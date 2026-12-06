"""Shared domain models used by every layer of the platform.

These models are deliberately storage-agnostic: the SQLite store serialises
them as JSON, but an API service or a distributed worker could exchange the
same payloads over the wire.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

RunStatus = Literal["pending", "running", "completed", "partial", "failed"]
SampleStatus = Literal["success", "error", "timeout", "skipped"]


class EvalSample(BaseModel):
    """One row of an evaluation dataset."""

    id: str
    input: str
    expected: Any | None = None
    context: Any | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TraceStep(BaseModel):
    """A single observable step inside the system under test."""

    index: int
    type: Literal["llm", "tool", "retrieval", "final", "error"]
    name: str | None = None
    input: Any = None
    output: Any = None
    latency_ms: float = 0.0
    tokens: int = 0
    error: str | None = None
    timestamp: float = Field(default_factory=time.time)


class ToolCallRecord(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: Any = None
    error: str | None = None
    latency_ms: float = 0.0


class RetrievedDoc(BaseModel):
    id: str
    text: str
    score: float = 0.0


class TargetTrace(BaseModel):
    """Full execution trace of one sample.

    Keeping every step (not just the final answer) is what makes a bad case
    debuggable and lets evaluators reason about *how* an answer was produced.
    """

    steps: list[TraceStep] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    retrieved: list[RetrievedDoc] = Field(default_factory=list)
    final_answer: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def add_step(
        self,
        step_type: Literal["llm", "tool", "retrieval", "final", "error"],
        *,
        name: str | None = None,
        input: Any = None,
        output: Any = None,
        latency_ms: float = 0.0,
        tokens: int = 0,
        error: str | None = None,
    ) -> TraceStep:
        step = TraceStep(
            index=len(self.steps),
            type=step_type,
            name=name,
            input=input,
            output=output,
            latency_ms=latency_ms,
            tokens=tokens,
            error=error,
        )
        self.steps.append(step)
        return step


class TargetResult(BaseModel):
    """Outcome of running one sample through the system under test."""

    sample_id: str
    output: str = ""
    trace: TargetTrace = Field(default_factory=TargetTrace)
    status: SampleStatus = "success"
    error: str | None = None
    attempts: int = 1
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def succeeded(self) -> bool:
        return self.status == "success"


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
        return [m for m in self.metrics if not m.passed]


class MetricSummary(BaseModel):
    metric: str
    evaluator: str = ""
    required: bool = True
    weight: float = 1.0
    count: int = 0
    passed: int = 0
    failed: int = 0
    mean_score: float = 0.0
    pass_rate: float = 0.0


class Alert(BaseModel):
    metric: str
    threshold: float
    actual: float
    level: Literal["warning", "critical"] = "warning"
    message: str


class RunSummary(BaseModel):
    total: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    passed: int = 0
    pass_rate: float = 0.0
    overall_score: float = 0.0
    avg_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    metrics: list[MetricSummary] = Field(default_factory=list)
    alerts: list[Alert] = Field(default_factory=list)
    started_at: float = Field(default_factory=time.time)
    finished_at: float | None = None
    duration_s: float = 0.0


class RunRecord(BaseModel):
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

    @property
    def duration_s(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.time()
        return max(0.0, end - self.started_at)
