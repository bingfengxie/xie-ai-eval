"""Shared test helpers: fake AgentHarnesses and config builders."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.config import (
    AgentHarnessConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    TasksConfig,
)
from com.ai.eval.domain import (
    AgentRunResult,
    Task,
    Transcript,
)
from com.ai.eval.graders.base import EvalContext


class FixedAgentHarness(AgentHarness):
    """Target that returns a deterministic result and tracks concurrency.

    We accept ``AgentHarnessConfig`` via the parent ``__init__`` and additionally
    read deterministic behaviours from ``options`` (so tests remain
    configuration-driven instead of subclassing).
    """

    kind = "fixed"

    def __init__(
        self,
        output: str = "ok",
        *,
        tokens: int = 10,
        cost: float = 0.0,
        status: str = "success",
        delay: float = 0.0,
        tracker: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self.config = AgentHarnessConfig(type="otel", name="fixed-target", otel=None)
        self.name = "fixed-target"
        self.output = output
        self.tokens = tokens
        self.cost = cost
        self.status = status
        self.delay = delay
        self.tracker = tracker if tracker is not None else {}
        self.error = error

    async def run(self, task: Task) -> AgentRunResult:
        self.tracker["active"] = self.tracker.get("active", 0) + 1
        self.tracker["max_active"] = max(
            self.tracker.get("max_active", 0), self.tracker["active"]
        )
        self.tracker.setdefault("started", []).append(task.id)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            return AgentRunResult(
                trial_id=task.id,
                output=self.output,
                status=self.status,  # type: ignore[arg-type]
                error=self.error,
                total_tokens=self.tokens,
                cost_usd=self.cost,
                trace=Transcript(final_answer=self.output),
            )
        finally:
            self.tracker["active"] -= 1


class FlakyAgentHarness(FixedAgentHarness):
    def __init__(self, fail_times: int = 1, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_times = fail_times
        self.calls = 0

    async def run(self, task: Task) -> AgentRunResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            return AgentRunResult(
                trial_id=task.id,
                status="error",
                error="transient failure",
                total_tokens=self.tokens,
                cost_usd=self.cost,
                trace=Transcript(),
            )
        return await super().run(task)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def make_suite_config(
    tasks_path: str | Path,
    *,
    agent_harness: AgentHarnessConfig | None = None,
    graders: list[GraderConfig] | None = None,
    **overrides: Any,
) -> EvaluationSuiteConfig:
    payload: dict[str, Any] = {
        "name": "unit-task",
        "version": "1.0.0",
        "tasks": [TasksConfig(path=str(tasks_path))],
        "agent_harness": agent_harness or AgentHarnessConfig(type="otel", name="unit"),
        "graders": graders or [GraderConfig(type="contains")],
    }
    payload.update(overrides)
    return EvaluationSuiteConfig.model_validate(payload)


def make_context(
    *,
    output: str = "",
    expected: Any = None,
    config: GraderConfig | None = None,
    metadata: dict[str, Any] | None = None,
    trace: Transcript | None = None,
    status: str = "success",
    error: str | None = None,
    outcome: dict[str, Any] | None = None,
) -> EvalContext:
    cfg = config or GraderConfig(type="contains")
    task = Task(
        id="s1",
        kinds=["capability"],
        input="question",
        expected=expected,
        metadata=metadata or {},
    )
    result = AgentRunResult(
        trial_id="s1",
        output=output,
        trace=trace or Transcript(final_answer=output),
        status=status,  # type: ignore[arg-type]
        error=error,
    )
    return EvalContext(
        task=task, result=result, config=cfg, outcome=outcome or {}
    )
