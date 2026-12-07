"""Direct single-shot model target."""

from __future__ import annotations

import time

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from ..config import TargetConfig
from ..domain import EvalSample, TargetResult, TargetTrace
from ..llm import build_chat_model, compute_cost, usage_from_messages
from .base import BaseTarget
from .prompting import (
    DEFAULT_SYSTEM_PROMPT,
    build_human_prompt,
    message_dicts,
    truncate,
)


class DirectModelTarget(BaseTarget):
    """Single LLM call, optionally grounded with sample.context."""

    kind = "model"

    def __init__(
        self, config: TargetConfig, model: BaseChatModel | None = None
    ) -> None:
        super().__init__(config)
        self.model = model or build_chat_model(config, role="target")

    async def run(self, sample: EvalSample) -> TargetResult:
        trace = TargetTrace()
        messages: list[BaseMessage] = [
            SystemMessage(content=self.config.system_prompt or DEFAULT_SYSTEM_PROMPT)
        ]
        messages.append(HumanMessage(content=build_human_prompt(self.config, sample)))

        start = time.perf_counter()
        try:
            response = await self.model.ainvoke(messages)
        except Exception as exc:  # noqa: BLE001 - preserved in trace and retried by engine
            latency_ms = (time.perf_counter() - start) * 1000
            error = f"{type(exc).__name__}: {exc}"
            trace.add_step("error", name=self.name, error=error, latency_ms=latency_ms)
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error=error,
                trace=trace,
                latency_ms=latency_ms,
            )

        latency_ms = (time.perf_counter() - start) * 1000
        usage = usage_from_messages(messages, response)
        output = str(response.content)
        trace.add_step(
            "llm",
            name=self.config.model,
            input=message_dicts(messages),
            output=truncate(output),
            latency_ms=latency_ms,
            tokens=usage.total_tokens,
        )
        trace.add_step("final", name="answer", output=truncate(output))
        trace.final_answer = output
        return TargetResult(
            sample_id=sample.id,
            output=output,
            trace=trace,
            status="success",
            latency_ms=latency_ms,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=compute_cost(usage, self.config),
        )
