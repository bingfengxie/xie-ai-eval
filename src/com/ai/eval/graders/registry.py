"""Grader registry."""

from __future__ import annotations

from ..config import GraderConfig
from ..errors import ConfigError
from .base import BaseGrader
from .judge import LLMJudgeGrader
from .rules import (
    ContainsGrader,
    ExactMatchGrader,
    JSONSchemaGrader,
    NumericGrader,
    RegexGrader,
    RetrievalHitGrader,
    ToolCallGrader,
)

GRADER_TYPES: dict[str, type[BaseGrader]] = {
    "exact_match": ExactMatchGrader,
    "contains": ContainsGrader,
    "regex": RegexGrader,
    "json_schema": JSONSchemaGrader,
    "tool_call": ToolCallGrader,
    "retrieval_hit": RetrievalHitGrader,
    "numeric": NumericGrader,
    "llm_judge": LLMJudgeGrader,
}

_ALIASES = {
    "exact": "exact_match",
    "match": "exact_match",
    "judge": "llm_judge",
    "retrieval_recall": "retrieval_hit",
}


def create_grader(config: GraderConfig) -> BaseGrader:
    key = config.type.strip().lower().replace("-", "_")
    key = _ALIASES.get(key, key)
    grader_type = GRADER_TYPES.get(key)
    if grader_type is None:
        available = ", ".join(sorted(GRADER_TYPES))
        raise ConfigError(
            f"unknown grader type {config.type!r}; available: {available}"
        )
    return grader_type(config)


def create_graders(configs: list[GraderConfig]) -> list[BaseGrader]:
    return [create_grader(config) for config in configs]


# Temporary compatibility aliases (removed in the contract ticket).
EVALUATOR_TYPES = GRADER_TYPES
create_evaluator = create_grader
create_evaluators = create_graders
