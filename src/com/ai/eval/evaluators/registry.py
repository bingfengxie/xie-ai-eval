"""Compatibility shim: use ``com.ai.eval.graders.registry``."""

from com.ai.eval.graders.registry import (
    EVALUATOR_TYPES,
    GRADER_TYPES,
    create_evaluator,
    create_evaluators,
    create_grader,
    create_graders,
)

__all__ = [
    "EVALUATOR_TYPES",
    "GRADER_TYPES",
    "create_grader",
    "create_graders",
    "create_evaluator",
    "create_evaluators",
]
