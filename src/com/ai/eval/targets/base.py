"""Base classes and helpers for systems under test."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import BaseMessage

from ..config import TargetConfig
from ..models import EvalSample, TargetResult


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


def estimate_tokens(text: str) -> int:
    """Cheap offline estimate (~4 characters per token)."""

    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def _messages_text(messages: list[BaseMessage] | None) -> str:
    if not messages:
        return ""
    return "\n".join(str(message.content) for message in messages)


def extract_usage(message: Any, fallback_prompt: str = "") -> Usage:
    """Extract token usage from a LangChain message, falling back to estimates."""

    metadata = getattr(message, "usage_metadata", None)
    if isinstance(metadata, dict) and (
        "input_tokens" in metadata or "output_tokens" in metadata
    ):
        prompt = int(metadata.get("input_tokens") or 0)
        completion = int(metadata.get("output_tokens") or 0)
        total = int(metadata.get("total_tokens") or prompt + completion)
        return Usage(prompt, completion, total)

    response_metadata = getattr(message, "response_metadata", None) or {}
    token_usage = response_metadata.get("token_usage") if isinstance(response_metadata, dict) else None
    if isinstance(token_usage, dict):
        prompt = int(
            token_usage.get("prompt_tokens", token_usage.get("input_tokens", 0)) or 0
        )
        completion = int(
            token_usage.get("completion_tokens", token_usage.get("output_tokens", 0)) or 0
        )
        total = int(token_usage.get("total_tokens", prompt + completion) or 0)
        if prompt or completion or total:
            return Usage(prompt, completion, total)

    prompt_estimate = estimate_tokens(fallback_prompt)
    completion_estimate = estimate_tokens(str(getattr(message, "content", "")))
    return Usage(prompt_estimate, completion_estimate, prompt_estimate + completion_estimate)


def usage_from_messages(messages: list[BaseMessage], message: Any) -> Usage:
    return extract_usage(message, fallback_prompt=_messages_text(messages))


def compute_cost(usage: Usage, config: TargetConfig) -> float:
    input_rate = float(config.options.get("input_cost_per_1k", 0.0) or 0.0)
    output_rate = float(config.options.get("output_cost_per_1k", 0.0) or 0.0)
    return (
        usage.prompt_tokens / 1000.0 * input_rate
        + usage.completion_tokens / 1000.0 * output_rate
    )


def truncate(value: Any, limit: int = 4000) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"... <truncated {len(value) - limit} chars>"
    return value


class BaseTarget(ABC):
    """Interface implemented by every system under test."""

    kind = "base"

    def __init__(self, config: TargetConfig) -> None:
        self.config = config
        self.name = config.name or config.type

    @abstractmethod
    async def run(self, sample: EvalSample) -> TargetResult:
        """Run one sample and return output + full trace.

        Implementations should prefer returning a ``TargetResult`` with
        ``status='error'`` over raising, so the trace is preserved and the
        execution engine can apply retry policy.
        """


__all__ = [
    "BaseTarget",
    "Usage",
    "compute_cost",
    "estimate_tokens",
    "extract_usage",
    "truncate",
    "usage_from_messages",
]
