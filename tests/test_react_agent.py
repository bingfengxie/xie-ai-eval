from __future__ import annotations

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from com.ai.eval.config import TargetConfig
from com.ai.eval.domain import EvalSample
from com.ai.eval.errors import ConfigError
from com.ai.eval.targets.react_agent import ReActAgentTarget, parse_react_response
from com.ai.eval.tools import build_tools

SAMPLE = EvalSample(id="q1", input="What is 6 * 7?", expected="42")


def _config(**overrides):
    payload = {
        "type": "react_agent",
        "provider": "offline",
        "tools": ["calculator"],
        "max_steps": 4,
    }
    payload.update(overrides)
    return TargetConfig.model_validate(payload)


def _target(responses: list[str], **overrides) -> ReActAgentTarget:
    config = _config(**overrides)
    return ReActAgentTarget(
        config,
        model=FakeListChatModel(responses=responses),
        tools=build_tools(["calculator"]),
    )


async def test_react_agent_uses_tool_then_answers() -> None:
    target = _target(
        [
            'Thought: calculate\nAction: calculator\nAction Input: {"expression": "6 * 7"}',
            "Thought: done\nFinal Answer: 42",
        ]
    )
    result = await target.run(SAMPLE)
    assert result.status == "success"
    assert result.output == "42"
    assert [call.name for call in result.trace.tool_calls] == ["calculator"]
    assert result.trace.tool_calls[0].arguments == {"expression": "6 * 7"}
    assert result.trace.tool_calls[0].output == "42"
    assert [step.type for step in result.trace.steps] == ["llm", "tool", "llm", "final"]
    assert result.total_tokens > 0
    assert result.trace.final_answer == "42"


async def test_react_agent_direct_final_answer() -> None:
    target = _target(["Thought: I know it.\nFinal Answer: 42"])
    result = await target.run(SAMPLE)
    assert result.output == "42"
    assert result.trace.tool_calls == []


async def test_react_agent_recovers_from_invalid_json() -> None:
    target = _target(
        [
            "Thought: calculate\nAction: calculator\nAction Input: {bad json}",
            "Thought: retry\nFinal Answer: 42",
        ]
    )
    result = await target.run(SAMPLE)
    assert result.status == "success"
    assert result.output == "42"
    assert result.trace.tool_calls == []


async def test_react_agent_unknown_tool_is_reported() -> None:
    target = _target(
        [
            'Thought: search\nAction: web_search\nAction Input: {"query": "x"}',
            "Thought: fallback\nFinal Answer: 42",
        ]
    )
    result = await target.run(SAMPLE)
    assert result.status == "success"
    assert result.trace.tool_calls[0].name == "web_search"
    assert "does not exist" in (result.trace.tool_calls[0].error or "")


async def test_react_agent_tool_error_is_recorded() -> None:
    target = _target(
        [
            'Thought: divide\nAction: calculator\nAction Input: {"expression": "1 / 0"}',
            "Thought: done\nFinal Answer: 42",
        ]
    )
    result = await target.run(SAMPLE)
    assert result.trace.tool_calls[0].error is not None
    assert "division by zero" in (result.trace.tool_calls[0].error or "")
    assert result.output == "42"


async def test_react_agent_exceeds_max_steps() -> None:
    target = _target(
        ['Thought: loop\nAction: calculator\nAction Input: {"expression": "1+1"}'],
        max_steps=2,
    )
    result = await target.run(SAMPLE)
    assert result.status == "error"
    assert "max_steps" in (result.error or "")
    assert result.trace.steps[-1].type == "error"


async def test_offline_react_model_end_to_end() -> None:
    target = ReActAgentTarget(_config())
    result = await target.run(SAMPLE)
    assert result.status == "success"
    assert result.output == "42"
    assert result.trace.tool_calls[0].name == "calculator"


def test_parse_react_response_variants() -> None:
    assert parse_react_response("Final Answer: 42") == ("final", None, None)
    assert parse_react_response(
        'Thought: x\nAction: calculator\nAction Input: {"expression": "2+2"}'
    ) == ("action", "calculator", {"expression": "2+2"})

    with pytest.raises(Exception, match="neither"):
        parse_react_response("just some text")
    with pytest.raises(Exception, match="missing Action Input"):
        parse_react_response("Action: calculator")
    with pytest.raises(Exception, match="valid JSON"):
        parse_react_response("Action: calculator\nAction Input: nope")
    with pytest.raises(Exception, match="JSON object"):
        parse_react_response('Action: calculator\nAction Input: ["x"]')


def test_knowledge_tool_requires_kb() -> None:
    with pytest.raises(ConfigError, match="knowledge_search"):
        build_tools(["knowledge_search"], None)
