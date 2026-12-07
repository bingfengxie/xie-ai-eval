from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import RetrieverConfig, TargetConfig
from com.ai.eval.domain import EvalSample
from com.ai.eval.retrieval import KnowledgeBase
from com.ai.eval.targets import DirectModelTarget, RAGTarget
from com.ai.eval.targets.registry import build_target
from tests.support import RaisingChatModel, RecordingChatModel


async def test_direct_target_builds_prompt_with_context() -> None:
    config = TargetConfig(type="model", provider="offline", system_prompt="Be brief.")
    model = RecordingChatModel(response="Paris")
    target = DirectModelTarget(config, model=model)
    sample = EvalSample(id="s1", input="Capital?", context=["Paris is the capital."])
    result = await target.run(sample)
    assert result.status == "success"
    assert result.output == "Paris"
    assert result.trace.steps[-1].type == "final"
    messages = model.calls[0]
    assert messages[0].content == "Be brief."
    assert "Context:" in str(messages[1].content)
    assert "Capital?" in str(messages[1].content)


async def test_direct_target_custom_prompt_template() -> None:
    config = TargetConfig(
        type="model",
        provider="offline",
        prompt_template="CTX={context}\nQ={input}",
    )
    model = RecordingChatModel(response="ok")
    target = DirectModelTarget(config, model=model)
    result = await target.run(EvalSample(id="s1", input="hello", context="ctx"))
    assert result.status == "success"
    assert str(model.calls[0][1].content) == "CTX=ctx\nQ=hello"


async def test_direct_target_model_error_keeps_trace() -> None:
    config = TargetConfig(type="model", provider="offline")
    target = DirectModelTarget(config, model=RaisingChatModel())
    result = await target.run(EvalSample(id="s1", input="hi"))
    assert result.status == "error"
    assert "boom" in (result.error or "")
    assert result.trace.steps[-1].type == "error"


async def test_rag_target_retrieves_and_answers(kb_path: Path) -> None:
    config = TargetConfig(
        type="rag",
        provider="offline",
        retriever=RetrieverConfig(knowledge_base=str(kb_path), top_k=2, min_score=0.05),
    )
    model = RecordingChatModel(response="Paris is the capital of France.")
    target = RAGTarget(config, model=model)
    result = await target.run(
        EvalSample(id="s1", input="What is the capital of France?")
    )
    assert result.status == "success"
    assert result.trace.retrieved[0].id == "doc-paris"
    assert result.trace.metadata["retrieved_ids"][0] == "doc-paris"
    assert result.trace.steps[0].type == "retrieval"
    assert "Paris is the capital of France." in str(model.calls[0][1].content)


async def test_rag_target_empty_retrieval_still_calls_model(kb_path: Path) -> None:
    config = TargetConfig(
        type="rag",
        provider="offline",
        retriever=RetrieverConfig(knowledge_base=str(kb_path), top_k=2, min_score=0.99),
    )
    model = RecordingChatModel(response="I don't know.")
    target = RAGTarget(config, model=model)
    result = await target.run(
        EvalSample(id="s1", input="Unrelated question about quantum gravity?")
    )
    assert result.trace.retrieved == []
    assert result.status == "success"
    assert "Context:" not in str(model.calls[0][1].content)


def test_knowledge_base_loads_and_searches(kb_path: Path) -> None:
    kb = KnowledgeBase.from_path(kb_path)
    hits = kb.search("Who founded Acme Corp?", top_k=2)
    assert hits[0].id == "doc-founder"
    assert kb.search("", top_k=2) == []


def test_rag_requires_retriever() -> None:
    with pytest.raises(Exception, match="retriever"):
        TargetConfig(type="rag", provider="offline")


def test_factory_builds_offline_targets() -> None:
    model_target = build_target(TargetConfig(type="model", provider="offline"))
    assert model_target.kind == "model"
    assert model_target.name == "model"
    agent_target = build_target(
        TargetConfig(type="react_agent", provider="offline", tools=["calculator"])
    )
    assert agent_target.kind == "react_agent"
