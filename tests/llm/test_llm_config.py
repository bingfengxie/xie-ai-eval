from com.ai.eval.config.models import GraderConfig
from com.ai.eval.graders.rubric import LlmRubricGrader
from com.ai.eval.llm import (
    DEFAULT_API_KEY_ENV,
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL,
    LlmConfig,
)

XIE_EVAL_LLM_API_KEY
_llm_api_key

def test_defaults_to_deepseek_and_xie_eval_llm_api_key(monkeypatch) -> None:
    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "sk-from-dotenv")
    cfg = LlmConfig()
    assert cfg.endpoint == "https://api.deepseek.com/v1"
    assert cfg.model == "deepseek-flash"
    assert cfg.api_key == "sk-from-dotenv"
    assert cfg.configured is True
    assert cfg.chat_completions_url == "https://api.deepseek.com/v1/chat/completions"


def test_explicit_values_override_defaults(monkeypatch) -> None:
    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "sk-from-dotenv")
    cfg = LlmConfig(
        endpoint="https://judge.example/v1/",
        model="custom-model",
        api_key="sk-literal",
    )
    assert cfg.endpoint == "https://judge.example/v1/"
    assert cfg.model == "custom-model"
    assert cfg.api_key == "sk-literal"
    assert cfg.chat_completions_url == "https://judge.example/v1/chat/completions"


def test_api_key_env_var_name_resolves(monkeypatch) -> None:
    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "sk-from-dotenv")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-deepseek")
    cfg = LlmConfig(api_key="DEEPSEEK_API_KEY")
    assert cfg.api_key == "sk-deepseek"


def test_unset_api_key_env_name_falls_back_to_xie_eval_llm_api_key(monkeypatch) -> None:
    monkeypatch.delenv("MISSING_KEY", raising=False)
    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "sk-from-dotenv")
    cfg = LlmConfig(api_key="MISSING_KEY")
    assert cfg.api_key == "sk-from-dotenv"


def test_missing_api_key_is_unconfigured(monkeypatch) -> None:
    monkeypatch.delenv(DEFAULT_API_KEY_ENV, raising=False)
    cfg = LlmConfig()
    assert cfg.api_key == ""
    assert cfg.configured is False


def test_llm_rubric_grader_uses_shared_defaults(monkeypatch) -> None:
    monkeypatch.setenv(DEFAULT_API_KEY_ENV, "sk-from-dotenv")
    grader = LlmRubricGrader(
        GraderConfig(type="llm_rubric", rubric="be accurate", assertions=["ok"])
    )
    assert grader.endpoint == DEFAULT_ENDPOINT
    assert grader.model_name == DEFAULT_MODEL
    assert grader.api_key == "sk-from-dotenv"
