"""Grader registry: map the five article-aligned Grader types to classes."""

from __future__ import annotations

from ..config import GRADER_TYPES, GraderConfig, coerce_grader_config
from ..errors import ConfigError
from .base import BaseGrader
from .deterministic import DeterministicTestsGrader
from .rubric import LlmRubricGrader
from .state_check import StateCheckGrader
from .tool_calls import ToolCallsGrader
from .transcript import TranscriptGrader

_GRADER_CLASSES: dict[str, type[BaseGrader]] = {
    "tool_calls": ToolCallsGrader,
    "state_check": StateCheckGrader,
    "llm_rubric": LlmRubricGrader,
    "transcript": TranscriptGrader,
    "deterministic_tests": DeterministicTestsGrader,
}


def create_grader(config: GraderConfig) -> BaseGrader:
    config = coerce_grader_config(config)
    grader_type = _GRADER_CLASSES.get(config.type)
    if grader_type is None:
        available = ", ".join(sorted(GRADER_TYPES))
        raise ConfigError(
            f"unknown grader type {config.type!r}; available: {available}"
        )
    return grader_type(config)


def create_graders(configs: list[GraderConfig]) -> list[BaseGrader]:
    return [create_grader(config) for config in configs]
