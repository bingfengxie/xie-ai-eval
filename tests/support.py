"""Shared test helpers: fake chat models, targets and config builders."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from com.ai.eval.config import (
    DatasetConfig,
    EvaluatorConfig,
    TargetConfig,
    TaskConfig,
)
from com.ai.eval.domain import (
    EvalSample,
    RetrievedDoc,
    TargetResult,
    TargetTrace,
    ToolCallRecord,
)
from com.ai.eval.evaluators.base import EvalContext
from com.ai.eval.targets.base import BaseTarget


class RecordingChatModel(BaseChatModel):
    """Returns a fixed response and records every prompt."""

    response: str = "ok"
    calls: list[Any] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "recording"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls.append(list(messages))
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=self.response))]
        )


class RaisingChatModel(BaseChatModel):
    message: str = "boom"

    @property
    def _llm_type(self) -> str:
        return "raising"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise RuntimeError(self.message)


class FixedTarget(BaseTarget):
    """Target that returns a deterministic result and tracks concurrency."""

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
        self.config = TargetConfig(type="model", provider="offline")
        self.name = "fixed-target"
        self.output = output
        self.tokens = tokens
        self.cost = cost
        self.status = status
        self.delay = delay
        self.tracker = tracker if tracker is not None else {}
        self.error = error

    async def run(self, sample: EvalSample) -> TargetResult:
        self.tracker["active"] = self.tracker.get("active", 0) + 1
        self.tracker["max_active"] = max(
            self.tracker.get("max_active", 0), self.tracker["active"]
        )
        self.tracker.setdefault("started", []).append(sample.id)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            return TargetResult(
                sample_id=sample.id,
                output=self.output,
                status=self.status,  # type: ignore[arg-type]
                error=self.error,
                total_tokens=self.tokens,
                cost_usd=self.cost,
                trace=TargetTrace(
                    steps=[],
                    final_answer=self.output,
                ),
            )
        finally:
            self.tracker["active"] -= 1


class FlakyTarget(FixedTarget):
    def __init__(self, fail_times: int = 1, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fail_times = fail_times
        self.calls = 0

    async def run(self, sample: EvalSample) -> TargetResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error="transient failure",
                total_tokens=self.tokens,
                cost_usd=self.cost,
                trace=TargetTrace(),
            )
        return await super().run(sample)


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def make_task_config(
    dataset_path: str | Path,
    *,
    target: TargetConfig | None = None,
    evaluators: list[EvaluatorConfig] | None = None,
    **overrides: Any,
) -> TaskConfig:
    payload: dict[str, Any] = {
        "name": "unit-task",
        "dataset": DatasetConfig(path=str(dataset_path)),
        "target": target or TargetConfig(type="model", provider="offline"),
        "evaluators": evaluators or [EvaluatorConfig(type="contains")],
    }
    payload.update(overrides)
    return TaskConfig.model_validate(payload)


def make_context(
    *,
    output: str = "",
    expected: Any = None,
    config: EvaluatorConfig | None = None,
    metadata: dict[str, Any] | None = None,
    tool_calls: list[ToolCallRecord] | None = None,
    retrieved: list[RetrievedDoc] | None = None,
    status: str = "success",
    error: str | None = None,
) -> EvalContext:
    cfg = config or EvaluatorConfig(type="contains")
    sample = EvalSample(
        id="s1",
        input="question",
        expected=expected,
        metadata=metadata or {},
    )
    trace = TargetTrace(
        tool_calls=tool_calls or [],
        retrieved=retrieved or [],
    )
    result = TargetResult(
        sample_id="s1",
        output=output,
        trace=trace,
        status=status,  # type: ignore[arg-type]
        error=error,
    )
    return EvalContext(sample=sample, result=result, config=cfg)
