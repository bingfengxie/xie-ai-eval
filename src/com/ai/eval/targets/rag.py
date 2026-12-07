"""Local retrieval-augmented generation target."""

from __future__ import annotations

import time

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from ..config import TargetConfig
from ..domain import EvalSample, TargetResult, TargetTrace
from ..errors import ConfigError
from ..llm import build_chat_model, compute_cost, usage_from_messages
from ..retrieval import KnowledgeBase, build_knowledge_base
from .base import BaseTarget
from .prompting import (
    DEFAULT_SYSTEM_PROMPT,
    format_context,
    message_dicts,
    truncate,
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
        self.knowledge_base = knowledge_base or build_knowledge_base(
            config.retriever.knowledge_base,
            top_k=config.retriever.top_k,
            min_score=config.retriever.min_score,
            embedder_config=config.retriever.embedder,
        )
        self.model = model or build_chat_model(config, role="target")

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
            trace.add_step(
                "error", name="retrieval", error=error, latency_ms=latency_ms
            )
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
            input=message_dicts(messages),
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
