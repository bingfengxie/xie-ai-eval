"""Direct model and local RAG targets."""

from __future__ import annotations

import time
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from ..config import TargetConfig
from ..errors import ConfigError
from ..models import EvalSample, TargetResult, TargetTrace
from .base import BaseTarget, compute_cost, truncate, usage_from_messages
from .knowledge import KnowledgeBase, build_knowledge_base

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful assistant. Answer the question using the provided "
    "context when it is available. Be concise."
)


def format_context(context: Any) -> str:
    if context is None:
        return ""
    if isinstance(context, (list, tuple)):
        return "\n\n".join(str(item) for item in context)
    return str(context)


def build_human_prompt(config: TargetConfig, sample: EvalSample) -> str:
    context = format_context(sample.context)
    if config.prompt_template:
        try:
            return config.prompt_template.format(input=sample.input, context=context)
        except (KeyError, IndexError) as exc:
            raise ConfigError(
                "target.prompt_template may only use the {input} and {context} placeholders"
            ) from exc
    if context:
        return f"Context:\n{context}\n\nQuestion: {sample.input}"
    return sample.input


def _message_dicts(messages: list[BaseMessage]) -> list[dict[str, str]]:
    role_map = {"system": "system", "human": "user", "ai": "assistant"}
    return [
        {"role": role_map.get(message.type, message.type), "content": str(message.content)}
        for message in messages
    ]


class DirectModelTarget(BaseTarget):
    """Single LLM call, optionally grounded with sample.context."""

    kind = "model"

    def __init__(self, config: TargetConfig, model: BaseChatModel | None = None) -> None:
        super().__init__(config)
        if model is None:
            from .factory import build_chat_model

            model = build_chat_model(config, role="target")
        self.model = model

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
            input=_message_dicts(messages),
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


class RAGTarget(BaseTarget):
    """Local retrieval-augmented generation pipeline.

    Retrieval is recorded in the trace so recall can be evaluated separately
    from answer quality.
    """

    kind = "rag"

    def __init__(
        self,
        config: TargetConfig,
        model: BaseChatModel | None = None,
        knowledge_base: KnowledgeBase | None = None,
    ) -> None:
        super().__init__(config)
        if config.retriever is None:
            raise ConfigError("rag target requires target.retriever")
        self.retriever_config = config.retriever
        if knowledge_base is None:
            knowledge_base = build_knowledge_base(
                config.retriever.knowledge_base,
                top_k=config.retriever.top_k,
                min_score=config.retriever.min_score,
                embedder_config=config.retriever.embedder,
            )
        self.knowledge_base = knowledge_base
        if model is None:
            from .factory import build_chat_model

            model = build_chat_model(config, role="target")
        self.model = model

    async def run(self, sample: EvalSample) -> TargetResult:
        trace = TargetTrace()
        start = time.perf_counter()

        retrieval_start = time.perf_counter()
        try:
            docs = self.knowledge_base.search(
                sample.input,
                top_k=self.retriever_config.top_k,
                min_score=self.retriever_config.min_score,
            )
        except Exception as exc:  # noqa: BLE001
            latency_ms = (time.perf_counter() - retrieval_start) * 1000
            error = f"retrieval failed: {type(exc).__name__}: {exc}"
            trace.add_step("error", name="retrieval", error=error, latency_ms=latency_ms)
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error=error,
                trace=trace,
                latency_ms=(time.perf_counter() - start) * 1000,
            )

        retrieval_ms = (time.perf_counter() - retrieval_start) * 1000
        trace.retrieved = docs
        trace.metadata["retrieved_ids"] = [doc.id for doc in docs]
        trace.add_step(
            "retrieval",
            name="knowledge_base",
            input=sample.input,
            output=[doc.model_dump() for doc in docs],
            latency_ms=retrieval_ms,
        )

        context = "\n\n".join(doc.text for doc in docs)
        if sample.context:
            extra = format_context(sample.context)
            context = f"{extra}\n\n{context}" if context else extra

        messages: list[BaseMessage] = [
            SystemMessage(content=self.config.system_prompt or DEFAULT_SYSTEM_PROMPT)
        ]
        if context:
            human = f"Context:\n{context}\n\nQuestion: {sample.input}"
        else:
            human = f"Question: {sample.input}"
        messages.append(HumanMessage(content=human))

        llm_start = time.perf_counter()
        try:
            response = await self.model.ainvoke(messages)
        except Exception as exc:  # noqa: BLE001
            latency_ms = (time.perf_counter() - llm_start) * 1000
            error = f"{type(exc).__name__}: {exc}"
            trace.add_step("error", name=self.name, error=error, latency_ms=latency_ms)
            return TargetResult(
                sample_id=sample.id,
                status="error",
                error=error,
                trace=trace,
                latency_ms=(time.perf_counter() - start) * 1000,
            )

        llm_ms = (time.perf_counter() - llm_start) * 1000
        usage = usage_from_messages(messages, response)
        output = str(response.content)
        trace.add_step(
            "llm",
            name=self.config.model,
            input=_message_dicts(messages),
            output=truncate(output),
            latency_ms=llm_ms,
            tokens=usage.total_tokens,
        )
        trace.add_step("final", name="answer", output=truncate(output))
        trace.final_answer = output
        return TargetResult(
            sample_id=sample.id,
            output=output,
            trace=trace,
            status="success",
            latency_ms=(time.perf_counter() - start) * 1000,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=compute_cost(usage, self.config),
        )
