"""Execution trace and target result entities."""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from .status import SampleStatus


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
