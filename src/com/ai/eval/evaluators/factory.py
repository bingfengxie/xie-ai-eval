"""Evaluator registry."""

from __future__ import annotations

from langchain_core.language_models.chat_models import BaseChatModel

from ..config import EvaluatorConfig
from ..errors import ConfigError
from .base import BaseEvaluator
from .judge import LLMJudgeEvaluator
from .rules import (
    ContainsEvaluator,
    ExactMatchEvaluator,
    JSONSchemaEvaluator,
    NumericEvaluator,
    RegexEvaluator,
    RetrievalHitEvaluator,
    ToolCallEvaluator,
)
from .semantic import EmbeddingSimilarityEvaluator

EVALUATOR_TYPES: dict[str, type[BaseEvaluator]] = {
    "exact_match": ExactMatchEvaluator,
    "contains": ContainsEvaluator,
    "regex": RegexEvaluator,
    "json_schema": JSONSchemaEvaluator,
    "tool_call": ToolCallEvaluator,
    "retrieval_hit": RetrievalHitEvaluator,
    "numeric": NumericEvaluator,
    "embedding_similarity": EmbeddingSimilarityEvaluator,
    "llm_judge": LLMJudgeEvaluator,
}

_ALIASES = {
    "exact": "exact_match",
    "match": "exact_match",
    "semantic_similarity": "embedding_similarity",
    "embedding": "embedding_similarity",
    "judge": "llm_judge",
    "retrieval_recall": "retrieval_hit",
}


def create_evaluator(
    config: EvaluatorConfig, *, judge_model: BaseChatModel | None = None
) -> BaseEvaluator:
    key = config.type.strip().lower().replace("-", "_")
    key = _ALIASES.get(key, key)
    evaluator_type = EVALUATOR_TYPES.get(key)
    if evaluator_type is None:
        available = ", ".join(sorted(EVALUATOR_TYPES))
        raise ConfigError(f"unknown evaluator type {config.type!r}; available: {available}")
    if key == "llm_judge":
        return LLMJudgeEvaluator(config, model=judge_model)  # type: ignore[return-value]
    return evaluator_type(config)


def create_evaluators(
    configs: list[EvaluatorConfig], *, judge_model: BaseChatModel | None = None
) -> list[BaseEvaluator]:
    return [create_evaluator(config, judge_model=judge_model) for config in configs]
