"""Evaluator engine: rules and LLM judges."""

from .base import BaseEvaluator, EvalContext
from .judge import LLMJudgeEvaluator
from .registry import EVALUATOR_TYPES, create_evaluator, create_evaluators
from .rules import (
    ContainsEvaluator,
    ExactMatchEvaluator,
    JSONSchemaEvaluator,
    NumericEvaluator,
    RegexEvaluator,
    RetrievalHitEvaluator,
    ToolCallEvaluator,
)
from .utils import extract_json, normalize_text

# EmbeddingSimilarityEvaluator is optional — depends on sentence-transformers.
# Import lazily via ``create_evaluator`` (see registry.py).

__all__ = [
    "EVALUATOR_TYPES",
    "BaseEvaluator",
    "ContainsEvaluator",
    "EvalContext",
    "ExactMatchEvaluator",
    "JSONSchemaEvaluator",
    "LLMJudgeEvaluator",
    "NumericEvaluator",
    "RegexEvaluator",
    "RetrievalHitEvaluator",
    "ToolCallEvaluator",
    "create_evaluator",
    "create_evaluators",
    "extract_json",
    "normalize_text",
]
