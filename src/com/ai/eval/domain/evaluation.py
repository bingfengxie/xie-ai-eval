"""Per-Trial evaluation results."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from .sample import Task
from .status import SampleStatus
from .trace import AgentRunResult


def make_trial_id(task_id: str, trial_index: int) -> str:
    return f"{task_id}#trial-{trial_index}"


class AssertionResult(BaseModel):
    """One Assertion's verdict inside a Grader result."""

    name: str
    passed: bool
    score: float = 0.0
    weight: float = 1.0
    reason: str = ""


class GraderResult(BaseModel):
    """One Grader's verdict on one Trial."""

    grader: str
    metric: str
    score: float = 0.0
    passed: bool = False
    reason: str = ""
    assertions: list[AssertionResult] = Field(default_factory=list)
    details: dict[str, Any] = Field(default_factory=dict)


class TrialResult(BaseModel):
    task: Task
    task_id: str = ""
    trial_index: int = Field(default=1, ge=1)
    trial_id: str = ""
    agent_harness: AgentRunResult
    metrics: list[GraderResult] = Field(default_factory=list)
    passed: bool = False
    score: float = 0.0
    outcome: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _fill_identity(self) -> "TrialResult":
        if not self.task_id:
            self.task_id = self.task.id
        if not self.trial_id:
            self.trial_id = make_trial_id(self.task_id, self.trial_index)
        return self

    @property
    def status(self) -> SampleStatus:
        return self.agent_harness.status

    def failed_metrics(self) -> list[GraderResult]:
        return [metric for metric in self.metrics if not metric.passed]
