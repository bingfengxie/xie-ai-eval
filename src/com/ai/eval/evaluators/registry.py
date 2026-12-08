"""Evaluator registry."""

from __future__ import annotations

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

# Semantic evaluator is optional (depends on sentence-transformers).
# Import lazily so the registry works even without it installed.
_optional_semantic: type[BaseEvaluator] | None = None


def _get_semantic_evaluator() -> type[BaseEvaluator]:
    global _optional_semantic
    if _optional_semantic is None:
        try:
            from .semantic import EmbeddingSimilarityEvaluator  # noqa: WPS433
        except ImportError as exc:
            raise ConfigError(
                "embedding_similarity evaluator requires sentence-transformers: "
                "pip install xie-ai-eval[semantic]"
            ) from exc
        _optional_semantic = EmbeddingSimilarityEvaluator
    return _optional_semantic


EVALUATOR_TYPES: dict[str, type[BaseEvaluator]] = {
    "exact_match": ExactMatchEvaluator,
    "contains": ContainsEvaluator,
    "regex": RegexEvaluator,
    "json_schema": JSONSchemaEvaluator,
    "tool_call": ToolCallEvaluator,
    "retrieval_hit": RetrievalHitEvaluator,
    "numeric": NumericEvaluator,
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


def create_evaluator(config: EvaluatorConfig) -> BaseEvaluator:
    key = config.type.strip().lower().replace("-", "_")
    key = _ALIASES.get(key, key)
    if key == "embedding_similarity":
        return _get_semantic_evaluator()(config)
    evaluator_type = EVALUATOR_TYPES.get(key)
    if evaluator_type is None:
        available = ", ".join(sorted(EVALUATOR_TYPES) + ["embedding_similarity (optional)"])
        raise ConfigError(
            f"unknown evaluator type {config.type!r}; available: {available}"
        )
    return evaluator_type(config)


def create_evaluators(configs: list[EvaluatorConfig]) -> list[BaseEvaluator]:
    return [create_evaluator(config) for config in configs]
