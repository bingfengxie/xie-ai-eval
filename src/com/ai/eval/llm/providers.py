"""Chat-model provider construction.

Provider selection is isolated from the systems under test: targets and
evaluators only depend on LangChain's ``BaseChatModel`` contract.
"""

from __future__ import annotations

from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel

from ..config import TargetConfig
from ..errors import ConfigError

ModelRole = Literal["target", "judge"]


def _provider_options(config: TargetConfig) -> dict[str, Any]:
    allowed = {"base_url", "timeout", "max_retries", "default_headers", "model_kwargs"}
    return {
        key: value
        for key, value in config.options.items()
        if key in allowed and value is not None
    }


def build_chat_model(config: TargetConfig, role: ModelRole = "target") -> BaseChatModel:
    """Build a chat model based on ``target.provider``.

    ``offline`` (the default) is a deterministic responder used for demos and
    tests.  Production providers require their optional LangChain package.
    """

    provider = config.provider.strip().lower()
    if provider in {"offline", "mock", "scripted"}:
        from .offline import (
            OfflineJudgeChatModel,
            OfflineQAChatModel,
            OfflineReActChatModel,
        )

        if role == "judge":
            return OfflineJudgeChatModel()
        if config.type == "react_agent":
            return OfflineReActChatModel()
        return OfflineQAChatModel()

    if provider == "fake":
        from langchain_core.language_models.fake_chat_models import FakeListChatModel

        responses = config.options.get("responses")
        if not isinstance(responses, list) or not responses:
            raise ConfigError(
                "provider=fake requires target.options.responses: [str, ...]"
            )
        return FakeListChatModel(responses=[str(item) for item in responses])

    if provider == "openai":
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as exc:
            raise ConfigError(
                "provider=openai requires the 'openai' extra: `uv sync --extra openai`"
            ) from exc
        return ChatOpenAI(
            model=config.model,
            temperature=config.temperature,
            **_provider_options(config),
        )

    if provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise ConfigError(
                "provider=anthropic requires `uv add langchain-anthropic`"
            ) from exc
        return ChatAnthropic(
            model=config.model,
            temperature=config.temperature,
            **_provider_options(config),
        )

    raise ConfigError(
        f"unknown model provider {provider!r}; "
        "supported: offline, fake, openai, anthropic"
    )
