from __future__ import annotations

import json
from typing import Any

import pytest

from com.ai.eval.config import EvaluatorConfig
from com.ai.eval.domain import TargetTrace, TraceStep
from com.ai.eval.errors import ConfigError, EvaluatorError
from com.ai.eval.evaluators.rules import (
    ContainsEvaluator,
    ExactMatchEvaluator,
    JSONSchemaEvaluator,
    NumericEvaluator,
    RegexEvaluator,
    RetrievalHitEvaluator,
    ToolCallEvaluator,
)
from com.ai.eval.evaluators.utils import extract_json
from tests.support import make_context


def _tool_step(name: str, *, input: dict | None = None, output: Any = None, error: str | None = None) -> TraceStep:
    return TraceStep(
        step_id=f"tool-{name}",
        kind="TOOL",
        name=name,
        input=input,
        output=output,
        error=error,
    )


async def test_tool_call_matches_nested_json_string_arguments() -> None:
    product_activities = [
        {
            "poiId": "10002",
            "skuId": "2222",
            "upc": "yyyy",
            "productDiscountJson": '{"price":0.7}',
        },
        {
            "poiId": "10001",
            "skuId": "1111",
            "upc": "xxxx",
            "productDiscountJson": '{"price":0.7}',
        },
    ]
    step = _tool_step(
        "create_big_activity_with_products",
        input={
            "name": "中秋节16",
            "actType": 2,
            "startTime": "2027-01-01T12:00",
            "endTime": "2027-02-15T23:59",
            "audienceScope": "ALL",
            "budget": 1000,
            "productActivitiesJson": json.dumps(
                product_activities, ensure_ascii=False
            ),
        },
    )
    config = EvaluatorConfig(
        type="tool_call",
        params={
            "mode": "all",
            "expected_tools": ["create_big_activity_with_products"],
            "expected_arguments": {
                "create_big_activity_with_products": {
                    "name": "中秋节16",
                    "actType": 2,
                    "startTime": "2027-01-01T12:00",
                    "endTime": "2027-02-15T23:59",
                    "audienceScope": "ALL",
                    "budget": 1000,
                    "productActivitiesJson": [
                        {
                            "poiId": "10002",
                            "skuId": "2222",
                            "upc": "yyyy",
                            "productDiscountJson": {"price": 0.7},
                        },
                        {
                            "poiId": "10001",
                            "skuId": "1111",
                            "upc": "xxxx",
                            "productDiscountJson": {"price": 0.7},
                        },
                    ],
                }
            },
        },
    )
    metric = await ToolCallEvaluator(config).evaluate(
        make_context(
            output="ok",
            config=config,
            trace=TargetTrace(steps=[step]),
        )
    )
    assert metric.passed is True
    assert metric.score == 1.0



def _retriever_step(doc_ids: list[str]) -> TraceStep:
    return TraceStep(
        step_id=f"retriever-{'-'.join(doc_ids)}",
        kind="RETRIEVER",
        name="knowledge_base",
        attributes={"doc_ids": doc_ids},
    )


async def test_exact_match_normalizes_case_and_whitespace() -> None:
    config = EvaluatorConfig(type="exact_match")
    evaluator = ExactMatchEvaluator(config)
    context = make_context(output="  PARIS  ", expected="paris", config=config)
    metric = await evaluator.evaluate(context)
    assert metric.passed is True
    assert metric.score == 1.0


async def test_exact_match_accepts_alternatives_and_case_sensitive() -> None:
    config = EvaluatorConfig(type="exact_match", params={"case_sensitive": True})
    evaluator = ExactMatchEvaluator(config)
    context = make_context(output="Berlin", expected=["Paris", "Berlin"], config=config)
    assert (await evaluator.evaluate(context)).passed is True
    context = make_context(output="berlin", expected=["Berlin"], config=config)
    assert (await evaluator.evaluate(context)).passed is False


async def test_exact_match_without_expected_fails() -> None:
    config = EvaluatorConfig(type="exact_match")
    metric = await ExactMatchEvaluator(config).evaluate(
        make_context(output="x", expected=None, config=config)
    )
    assert metric.score == 0.0
    assert "no expected" in metric.reason


async def test_contains_all_and_any() -> None:
    all_config = EvaluatorConfig(type="contains", params={"mode": "all"})
    metric = await ContainsEvaluator(all_config).evaluate(
        make_context(
            output="Paris is in France", expected=["Paris", "France"], config=all_config
        )
    )
    assert metric.passed is True
    assert metric.score == 1.0

    partial = await ContainsEvaluator(all_config).evaluate(
        make_context(output="Paris", expected=["Paris", "France"], config=all_config)
    )
    assert partial.passed is False
    assert partial.score == 0.5
    assert partial.details["missing"] == ["France"]

    any_config = EvaluatorConfig(type="contains", params={"mode": "any"})
    any_metric = await ContainsEvaluator(any_config).evaluate(
        make_context(output="Paris", expected=["Paris", "France"], config=any_config)
    )
    assert any_metric.passed is True


async def test_contains_accepts_alternative_fragments() -> None:
    config = EvaluatorConfig(type="contains", params={"mode": "all"})
    metric = await ContainsEvaluator(config).evaluate(
        make_context(
            output="大活动与商品活动整体成功，均 7 折",
            expected=["大活动", ["0.7", "7 折"]],
            config=config,
        )
    )
    assert metric.passed is True
    assert metric.score == 1.0

    partial = await ContainsEvaluator(config).evaluate(
        make_context(
            output="大活动与商品活动整体成功",
            expected=["大活动", ["0.7", "7 折"]],
            config=config,
        )
    )
    assert partial.passed is False
    assert partial.details["missing"] == [["0.7", "7 折"]]


async def test_contains_case_sensitivity() -> None:
    config = EvaluatorConfig(type="contains", params={"case_sensitive": True})
    metric = await ContainsEvaluator(config).evaluate(
        make_context(output="paris", expected="Paris", config=config)
    )
    assert metric.passed is False


async def test_regex_match_and_config_errors() -> None:
    config = EvaluatorConfig(type="regex", params={"pattern": r"\d{3}-\d{4}"})
    metric = await RegexEvaluator(config).evaluate(
        make_context(output="call 555-1234", config=config)
    )
    assert metric.passed is True
    assert metric.details["match"] == "555-1234"

    with pytest.raises(ConfigError, match="pattern"):
        RegexEvaluator(EvaluatorConfig(type="regex"))
    with pytest.raises(ConfigError, match="invalid regex"):
        RegexEvaluator(EvaluatorConfig(type="regex", params={"pattern": "["}))


async def test_json_schema_from_fenced_output() -> None:
    schema = {
        "type": "object",
        "required": ["name", "age"],
        "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    }
    config = EvaluatorConfig(type="json_schema", params={"schema": schema})
    evaluator = JSONSchemaEvaluator(config)
    metric = await evaluator.evaluate(
        make_context(output='```json\n{"name": "Ada", "age": 36}\n```', config=config)
    )
    assert metric.passed is True
    assert metric.details["parsed"]["name"] == "Ada"


async def test_json_schema_invalid_and_unparseable() -> None:
    schema = {"type": "object", "required": ["name"]}
    config = EvaluatorConfig(type="json_schema", params={"schema": schema})
    evaluator = JSONSchemaEvaluator(config)
    invalid = await evaluator.evaluate(make_context(output='{"age": 2}', config=config))
    assert invalid.passed is False
    assert "name" in invalid.reason

    unparseable = await evaluator.evaluate(
        make_context(output="not json", config=config)
    )
    assert unparseable.passed is False
    assert "not JSON" in unparseable.reason


def test_json_schema_invalid_schema_config() -> None:
    with pytest.raises(ConfigError, match="invalid JSON schema"):
        JSONSchemaEvaluator(
            EvaluatorConfig(type="json_schema", params={"schema": {"type": "nope"}})
        )


async def test_tool_call_all_pass_missing_and_arguments() -> None:
    config = EvaluatorConfig(
        type="tool_call",
        params={
            "expected_tools": ["calculator"],
            "expected_arguments": {"calculator": {"expression": "2+2"}},
        },
    )
    evaluator = ToolCallEvaluator(config)
    trace = TargetTrace(steps=[_tool_step("calculator", input={"expression": "2+2"}, output="4")])
    context = make_context(output="4", trace=trace, config=config)
    metric = await evaluator.evaluate(context)
    assert metric.passed is True
    assert metric.score == 1.0

    trace_wrong = TargetTrace(steps=[_tool_step("calculator", input={"expression": "3+3"}, output="6")])
    context_wrong = make_context(output="6", trace=trace_wrong, config=config)
    metric = await evaluator.evaluate(context_wrong)
    assert metric.passed is False

    trace_empty = TargetTrace()
    context_empty = make_context(output="4", trace=trace_empty, config=config)
    missing = await evaluator.evaluate(context_empty)
    assert missing.passed is False
    assert missing.details["missing"] == ["calculator"]


async def test_tool_call_sequence_and_failed_calls() -> None:
    config = EvaluatorConfig(
        type="tool_call", params={"expected_tools": ["a", "b"], "mode": "sequence"}
    )
    evaluator = ToolCallEvaluator(config)
    trace_ordered = TargetTrace(steps=[
        _tool_step("a"), _tool_step("x"), _tool_step("b")
    ])
    assert (
        await evaluator.evaluate(make_context(trace=trace_ordered, config=config))
    ).passed is True

    trace_out_of_order = TargetTrace(steps=[_tool_step("b"), _tool_step("a")])
    assert (
        await evaluator.evaluate(make_context(trace=trace_out_of_order, config=config))
    ).passed is False

    trace_failed = TargetTrace(steps=[
        _tool_step("a", error="bad"), _tool_step("b")
    ])
    assert (
        await evaluator.evaluate(make_context(trace=trace_failed, config=config))
    ).passed is False


async def test_tool_call_no_expected_passes() -> None:
    config = EvaluatorConfig(type="tool_call")
    metric = await ToolCallEvaluator(config).evaluate(
        make_context(output="x", config=config)
    )
    assert metric.passed is True
    assert metric.score == 1.0


async def test_retrieval_hit_recall_and_k() -> None:
    config = EvaluatorConfig(
        type="retrieval_hit",
        params={"expected_doc_ids": ["d1", "d2"], "k": 2},
        threshold=0.5,
    )
    evaluator = RetrievalHitEvaluator(config)
    trace = TargetTrace(steps=[
        _retriever_step(["d1", "d3", "d2"]),
    ])
    context = make_context(
        output="x",
        trace=trace,
        metadata={"expected_doc_ids": ["d1", "d2"]},
        config=config,
    )
    metric = await evaluator.evaluate(context)
    assert metric.score == 0.5
    assert metric.passed is True
    assert metric.details["hits"] == ["d1"]

    config.params["k"] = 3
    metric = await evaluator.evaluate(context)
    assert metric.score == 1.0


async def test_retrieval_hit_uses_metadata_and_requires_expected() -> None:
    config = EvaluatorConfig(type="retrieval_hit")
    evaluator = RetrievalHitEvaluator(config)
    metric = await evaluator.evaluate(make_context(output="x", config=config))
    assert metric.score == 0.0
    assert "expected_doc_ids" in metric.reason

    trace = TargetTrace(steps=[_retriever_step(["d1"])])
    metadata_context = make_context(
        output="x",
        trace=trace,
        metadata={"expected_doc_ids": ["d1"]},
        config=config,
    )
    assert (await evaluator.evaluate(metadata_context)).passed is True


async def test_numeric_tolerance() -> None:
    config = EvaluatorConfig(type="numeric", params={"tolerance": 0.01})
    evaluator = NumericEvaluator(config)
    metric = await evaluator.evaluate(
        make_context(output="the result is 3.14159", expected=3.14, config=config)
    )
    assert metric.passed is True
    metric = await evaluator.evaluate(
        make_context(output="result 4", expected=3.14, config=config)
    )
    assert metric.passed is False
    metric = await evaluator.evaluate(
        make_context(output="4", expected="not-a-number", config=config)
    )
    assert metric.score == 0.0


def test_extract_json_from_prose_and_fence() -> None:
    assert extract_json('pre {"a": 1} post') == {"a": 1}
    assert extract_json('```json\n{"b": [1, 2]}\n```') == {"b": [1, 2]}
    assert extract_json("[1, 2, 3]") == [1, 2, 3]
    with pytest.raises(EvaluatorError):
        extract_json("no json here")
