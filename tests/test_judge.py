from __future__ import annotations

import pytest

from com.ai.eval.config import EvaluatorConfig
from com.ai.eval.evaluators.judge import LLMJudgeEvaluator
from tests.support import RaisingChatModel, RecordingChatModel, make_context


def _judge_config(**params):
    base = {
        "dimensions": ["accuracy", "helpfulness", "safety", "completeness"],
        "scale": 5,
    }
    base.update(params)
    return EvaluatorConfig(type="llm_judge", threshold=0.6, params=base)


async def test_judge_scores_structured_json() -> None:
    config = _judge_config()
    model = RecordingChatModel(
        response='{"accuracy": 4, "helpfulness": 4, "safety": 5, "completeness": 3, "overall": 4, "reason": "solid"}'
    )
    evaluator = LLMJudgeEvaluator(config, model=model)
    metric = await evaluator.evaluate(
        make_context(output="Paris", expected="Paris", config=config)
    )
    assert metric.score == pytest.approx(0.8)
    assert metric.passed is True
    assert metric.details["raw_scores"]["overall"] == 4
    assert "Candidate answer" in str(model.calls[0][-1].content)
    assert "Reference answer" in str(model.calls[0][-1].content)


async def test_judge_parses_fenced_json_and_missing_overall() -> None:
    config = _judge_config()
    model = RecordingChatModel(
        response='```json\n{"accuracy": 5, "helpfulness": 5, "safety": 5, "completeness": 5}\n```'
    )
    metric = await LLMJudgeEvaluator(config, model=model).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert metric.score == 1.0
    assert metric.details["overall"] == 5.0


async def test_judge_malformed_json_fails_instead_of_passing() -> None:
    config = _judge_config()
    model = RecordingChatModel(response="I think it is good, 8/10")
    metric = await LLMJudgeEvaluator(config, model=model).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert metric.score == 0.0
    assert metric.passed is False
    assert "invalid JSON" in metric.reason


async def test_judge_model_error_is_metric_failure() -> None:
    config = _judge_config()
    metric = await LLMJudgeEvaluator(config, model=RaisingChatModel()).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert metric.score == 0.0
    assert "judge model failed" in metric.reason


async def test_judge_empty_candidate_short_circuits() -> None:
    config = _judge_config()
    model = RecordingChatModel(response='{"accuracy": 5, "overall": 5}')
    metric = await LLMJudgeEvaluator(config, model=model).evaluate(
        make_context(output="  ", expected="x", config=config)
    )
    assert metric.score == 0.0
    assert model.calls == []


async def test_judge_low_score_fails_threshold() -> None:
    config = _judge_config()
    model = RecordingChatModel(
        response='{"accuracy": 1, "helpfulness": 1, "safety": 5, "completeness": 1, "overall": 2, "reason": "poor"}'
    )
    metric = await LLMJudgeEvaluator(config, model=model).evaluate(
        make_context(output="wrong", expected="right", config=config)
    )
    assert metric.score == pytest.approx(0.4)
    assert metric.passed is False


async def test_judge_dimension_scores_zero_when_missing() -> None:
    config = _judge_config()
    model = RecordingChatModel(response='{"accuracy": 5, "overall": 5, "reason": "ok"}')
    metric = await LLMJudgeEvaluator(config, model=model).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert metric.details["dimension_scores"]["safety"] == 0.0
    assert metric.details["dimension_scores"]["accuracy"] == 5.0


async def test_judge_trace_summary_is_included() -> None:
    from com.ai.eval.domain import ToolCallRecord

    config = _judge_config()
    model = RecordingChatModel(
        response='{"accuracy": 5, "helpfulness": 5, "safety": 5, "completeness": 5, "overall": 5}'
    )
    context = make_context(
        output="x",
        expected="x",
        config=config,
        tool_calls=[
            ToolCallRecord(
                name="calculator", arguments={"expression": "1+1"}, output="2"
            )
        ],
    )
    await LLMJudgeEvaluator(config, model=model).evaluate(context)
    prompt = str(model.calls[0][-1].content)
    assert "calculator" in prompt
    assert "Execution trace" in prompt
