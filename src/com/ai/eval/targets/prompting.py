"""Prompt construction and trace formatting helpers shared by targets."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import BaseMessage

from ..config import TargetConfig
from ..domain import EvalSample
from ..errors import ConfigError

DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful assistant. Answer the question using the provided "
    "context when it is available. Be concise."
)


def format_context(context: Any) -> str:
    if context is None:
        return ""
    if isinstance(context, (list, tuple)):
        return "\n\n".join(str(item) for item in context)
    return str(context)


def build_human_prompt(config: TargetConfig, sample: EvalSample) -> str:
    context = format_context(sample.context)
    if config.prompt_template:
        try:
            return config.prompt_template.format(input=sample.input, context=context)
        except (KeyError, IndexError) as exc:
            raise ConfigError(
                "target.prompt_template may only use the {input} and {context} placeholders"
            ) from exc
    if context:
        return f"Context:\n{context}\n\nQuestion: {sample.input}"
    return sample.input


def message_dicts(messages: list[BaseMessage]) -> list[dict[str, str]]:
    role_map = {"system": "system", "human": "user", "ai": "assistant"}
    return [
        {
            "role": role_map.get(message.type, message.type),
            "content": str(message.content),
        }
        for message in messages
    ]


def truncate(value: Any, limit: int = 4000) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"... <truncated {len(value) - limit} chars>"
    return value
