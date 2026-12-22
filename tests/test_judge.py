"""LLM judge API key resolution: params.api_key / XIE_EVAL_KEY default."""

from __future__ import annotations

import json

from com.ai.eval.config import EvaluatorConfig
from com.ai.eval.evaluators import judge as judge_module
from com.ai.eval.evaluators.judge import LLMJudgeEvaluator
from tests.support import make_context

_GOOD_JSON = json.dumps(
    {"accuracy": 4, "helpfulness": 4, "safety": 5, "completeness": 3, "overall": 4}
)


def _config(**params) -> EvaluatorConfig:
    return EvaluatorConfig(type="llm_judge", params=params)


async def test_judge_uses_xie_eval_key_by_default(monkeypatch) -> None:
    monkeypatch.setenv("XIE_EVAL_KEY", "sk-default-eval")
    seen: dict[str, str] = {}

    async def fake_chat(**kwargs):
        seen["api_key"] = kwargs["api_key"]
        seen["endpoint"] = kwargs["endpoint"]
        return _GOOD_JSON, {"prompt_tokens": 10, "completion_tokens": 5}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    config = _config(
        endpoint="https://api.deepseek.com/v1",
        model="deepseek-flash",
    )
    metric = await LLMJudgeEvaluator(config).evaluate(
        make_context(output="Paris", expected="Paris", config=config)
    )

    assert seen["api_key"] == "sk-default-eval"
    assert seen["endpoint"] == "https://api.deepseek.com/v1"
    assert metric.passed is True
    assert metric.score == 0.8


async def test_judge_literal_params_api_key_wins_over_default(monkeypatch) -> None:
    monkeypatch.setenv("XIE_EVAL_KEY", "sk-default-eval")
    seen: dict[str, str] = {}

    async def fake_chat(**kwargs):
        seen["api_key"] = kwargs["api_key"]
        return _GOOD_JSON, {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    config = _config(api_key="sk-explicit")
    await LLMJudgeEvaluator(config).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert seen["api_key"] == "sk-explicit"


async def test_judge_env_name_params_api_key_wins_over_default(monkeypatch) -> None:
    monkeypatch.setenv("XIE_EVAL_KEY", "sk-default-eval")
    monkeypatch.setenv("OTHER_JUDGE_KEY", "sk-other-env")
    seen: dict[str, str] = {}

    async def fake_chat(**kwargs):
        seen["api_key"] = kwargs["api_key"]
        return _GOOD_JSON, {"prompt_tokens": 1, "completion_tokens": 1}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    config = _config(api_key="OTHER_JUDGE_KEY")
    await LLMJudgeEvaluator(config).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert seen["api_key"] == "sk-other-env"


async def test_judge_missing_key_fails_without_calling_api(monkeypatch) -> None:
    monkeypatch.delenv("XIE_EVAL_KEY", raising=False)
    called = False

    async def fake_chat(**kwargs):  # pragma: no cover - must not run
        nonlocal called
        called = True
        return _GOOD_JSON, {"prompt_tokens": 0, "completion_tokens": 0}

    monkeypatch.setattr(judge_module, "_http_chat", fake_chat)
    config = _config()
    metric = await LLMJudgeEvaluator(config).evaluate(
        make_context(output="x", expected="x", config=config)
    )
    assert called is False
    assert metric.passed is False
    assert "api_key not configured" in metric.reason
