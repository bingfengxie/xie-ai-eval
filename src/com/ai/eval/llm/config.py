"""Shared OpenAI-compatible LLM connection config.

All LLM call sites in xie-ai-eval resolve their endpoint, model and API key
through :class:`LlmConfig` so the defaults live in one place: DeepSeek (works
from the local network) and the project ``XIE_EVAL_LLM_API_KEY`` from ``.env``.
"""

from __future__ import annotations

import os
import re
from typing import Any

DEFAULT_ENDPOINT = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_API_KEY_ENV = "XIE_EVAL_LLM_API_KEY"

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class LlmConfig:
    """Resolved connection settings for an OpenAI-compatible LLM.

    ``endpoint`` / ``model`` / ``api_key`` are optional; missing values fall
    back to DeepSeek and ``XIE_EVAL_LLM_API_KEY``.  ``api_key`` may be either a literal
    key or the name of an environment variable (e.g. ``DEEPSEEK_API_KEY``); if
    that variable is unset, ``XIE_EVAL_LLM_API_KEY`` is used as the final fallback.
    """

    DEFAULT_ENDPOINT = DEFAULT_ENDPOINT
    DEFAULT_MODEL = DEFAULT_MODEL
    DEFAULT_API_KEY_ENV = DEFAULT_API_KEY_ENV

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.endpoint = str(endpoint or "").strip() or DEFAULT_ENDPOINT
        self.model = str(model or "").strip() or DEFAULT_MODEL
        self.api_key = self._resolve_api_key(api_key) or os.environ.get(
            DEFAULT_API_KEY_ENV, ""
        ).strip()

    @classmethod
    def from_config(cls, config: Any) -> LlmConfig:
        """Build from a config object exposing ``endpoint`` / ``model`` / ``api_key``."""
        return cls(
            endpoint=getattr(config, "endpoint", None),
            model=getattr(config, "model", None),
            api_key=getattr(config, "api_key", None),
        )

    @staticmethod
    def _resolve_api_key(value: str | None) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        if _ENV_NAME_RE.fullmatch(raw):
            return os.environ.get(raw, "").strip()
        return raw

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def chat_completions_url(self) -> str:
        return self.endpoint.rstrip("/") + "/chat/completions"
