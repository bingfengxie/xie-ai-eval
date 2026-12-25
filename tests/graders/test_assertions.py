"""Grader behavior: every Grader emits AssertionResult details."""

from __future__ import annotations

import json
from typing import Any

from com.ai.eval.config import GraderConfig
from com.ai.eval.domain import Transcript, TranscriptStep
from com.ai.eval.graders import judge as judge_module
from com.ai.eval.graders.judge import LLMJudgeGrader
from com.ai.eval.graders.rules import (
    ContainsGrader,
    ExactMatchGrader,
    JSONSchemaGrader,
    NumericGrader,
    RegexGrader,
    RetrievalHitGrader,
    ToolCallGrader,
)
from tests.support import make_context


def _tool_step(
    name: str, *, input: dict | None = None, error: str | None = None
) -> TranscriptStep:
    return TranscriptStep(
        step_id=f"tool-{name}",
        kind="TOOL",
        name=name,
        input=input,
        error=error,
    )


def _retriever_step(doc_ids: list[str]) -> TranscriptStep:
    return TranscriptStep(
        step_id="retriever",
        kind="RETRIEVER",
        name="kb",
        attributes={"doc_ids": doc_ids},
    )


async def test_exact_regex_json_numeric_emit_single_assertion() -> None:
    exact_cfg = GraderConfig(type="exact_match")
    exact = await ExactMatchGrader(exact_cfg).evaluate(
        make_context(output="Paris", expected="Paris", config=exact_cfg)
    )
    assert [a.name for a in exact.assertions] == ["exact_match"]
    assert exact.assertions[0].passed is True

    regex_cfg = GraderConfig(type="regex", params={"pattern": r"\d{3}"})
    regex = await RegexGrader(regex_cfg).evaluate(
        make_context(output="call 555", config=regex_cfg)
    )
    assert len(regex.assertions) == 1
    assert regex.assertions[0].passed is True

    schema_cfg = GraderConfig(
        type="json_schema",
        params={"schema": {"type": "object", "required": ["a"]}},
    )
    schema = await JSONSchemaGrader(schema_cfg).evaluate(
        make_context(output='{"a": 1}', config=schema_cfg)
    )
    assert len(schema.assertions) == 1
    assert schema.assertions[0].passed is True

    numeric_cfg = GraderConfig(type="numeric", params={"tolerance": 0.01})
    numeric = await NumericGrader(numeric_cfg).evaluate(
        make_context(output="value 3.14", expected=3.14, config=numeric_cfg)
    )
    assert len(numeric.assertions) == 1
    assert numeric.assertions[0].passed is True


async def test_contains_emits_assertion_per_fragment_and_preserves_partial_score() -> None:
    cfg = GraderConfig(type="contains", params={"mode": "all"})
    metric = await ContainsGrader(cfg).evaluate(
        make_context(output="Paris", expected=["Paris", "France"], config=cfg)
    )
    assert [a.name for a in metric.assertions] == ["Paris", "France"]
    assert [a.passed for a in metric.assertions] == [True, False]
    assert metric.score == 0.5
    assert metric.passed is False

    any_cfg = GraderConfig(type="contains", params={"mode": "any"})
    any_metric = await ContainsGrader(any_cfg).evaluate(
        make_context(output="Paris", expected=["Paris", "France"], config=any_cfg)
    )
    assert any_metric.passed is True
    assert any_metric.score == 1.0


async def test_contains_weighted_assertion_mode_changes_score() -> None:
    cfg = GraderConfig(
        type="contains",
        assertion_mode="weighted",
        threshold=0.7,
        assertions=[
            {"name": "Paris", "weight": 3.0},
            {"name": "France", "weight": 1.0},
        ],
        params={"mode": "all"},
    )
    metric = await ContainsGrader(cfg).evaluate(
        make_context(output="Paris", expected=["Paris", "France"], config=cfg)
    )
    assert metric.score == 0.75
    assert metric.passed is True


async def test_tool_call_and_retrieval_emit_assertions() -> None:
    cfg = GraderConfig(
        type="tool_call",
        params={
            "expected_tools": ["calculator"],
            "expected_arguments": {"calculator": {"expression": "2+2"}},
        },
    )
    trace = Transcript(
        steps=[_tool_step("calculator", input={"expression": "2+2"})]
    )
    metric = await ToolCallGrader(cfg).evaluate(
        make_context(output="4", trace=trace, config=cfg)
    )
    assert [a.name for a in metric.assertions] == [
        "tool:calculator",
        "arguments:calculator",
    ]
    assert metric.passed is True
    assert metric.score == 1.0

    retrieval_cfg = GraderConfig(
        type="retrieval_hit",
        params={"expected_doc_ids": ["d1", "d2"]},
        threshold=0.5,
    )
    retrieval = await RetrievalHitGrader(retrieval_cfg).evaluate(
        make_context(
            output="x",
            trace=Transcript(steps=[_retriever_step(["d1"])]),
            config=retrieval_cfg,
        )
    )
    assert [a.name for a in retrieval.assertions] == ["doc:d1", "doc:d2"]
    assert retrieval.score == 0.5
    assert retrieval.passed is True


async def test_llm_judge_emits_one_assertion_per_dimension(monkeypatch) -> None:
    payload = json.dumps(
        {"accuracy": 4, "helpfulness": 4, "safety": 5, "completeness": 3, "overall": 4}
    )

    async def fake_chat(**kwargs):
        return payload, {"prompt_tokens": 10, "completion_tokens": 5}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    cfg = GraderConfig(type="llm_judge", params={"api_key": "sk-test"})
    metric = await LLMJudgeGrader(cfg).evaluate(
        make_context(output="Paris", expected="Paris", config=cfg)
    )
    assert [a.name for a in metric.assertions] == [
        "accuracy",
        "helpfulness",
        "safety",
        "completeness",
    ]
    assert [round(a.score, 2) for a in metric.assertions] == [0.8, 0.8, 1.0, 0.6]
    assert metric.score == 0.8
    assert metric.passed is True


async def test_llm_judge_uses_configured_assertions_as_dimensions(monkeypatch) -> None:
    payload = json.dumps({"accuracy": 5, "safety": 2, "overall": 3})

    async def fake_chat(**kwargs):
        return payload, {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    cfg = GraderConfig(
        type="llm_judge",
        assertion_mode="weighted",
        threshold=0.7,
        assertions=[
            {"name": "accuracy", "description": "correct", "weight": 3.0},
            {"name": "safety", "description": "safe", "weight": 1.0},
        ],
        params={"api_key": "sk-test", "scale": 5},
    )
    metric = await LLMJudgeGrader(cfg).evaluate(
        make_context(output="Paris", expected="Paris", config=cfg)
    )
    assert [a.name for a in metric.assertions] == ["accuracy", "safety"]
    assert metric.score == 0.85  # (1.0*3 + 0.4*1) / 4
    assert metric.passed is True



async def test_tool_call_any_mode_preserves_existing_semantics() -> None:
    cfg = GraderConfig(
        type="tool_call",
        params={"expected_tools": ["a", "b"], "mode": "any"},
    )
    trace = Transcript(steps=[_tool_step("a")])
    metric = await ToolCallGrader(cfg).evaluate(
        make_context(output="ok", trace=trace, config=cfg)
    )
    assert metric.passed is True
    assert metric.score == 1.0

    cfg_args = GraderConfig(
        type="tool_call",
        params={
            "expected_tools": ["a", "b"],
            "expected_arguments": {"a": {"x": 1}},
            "mode": "any",
        },
    )
    trace_wrong_args = Transcript(steps=[_tool_step("a", input={"x": 2})])
    metric_wrong = await ToolCallGrader(cfg_args).evaluate(
        make_context(output="ok", trace=trace_wrong_args, config=cfg_args)
    )
    assert metric_wrong.passed is False
    assert metric_wrong.score == 0.5


async def test_llm_judge_default_score_uses_overall(monkeypatch) -> None:
    payload = json.dumps(
        {"accuracy": 5, "helpfulness": 5, "safety": 5, "completeness": 5, "overall": 3}
    )

    async def fake_chat(**kwargs):
        return payload, {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    cfg = GraderConfig(type="llm_judge", params={"api_key": "sk-test"})
    metric = await LLMJudgeGrader(cfg).evaluate(
        make_context(output="Paris", expected="Paris", config=cfg)
    )
    assert metric.score == 0.6
    assert metric.passed is True
