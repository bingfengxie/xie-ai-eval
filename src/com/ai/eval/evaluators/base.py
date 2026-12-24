"""Compatibility shim: use ``com.ai.eval.graders.base``."""

from com.ai.eval.graders.base import BaseEvaluator, BaseGrader, EvalContext

__all__ = ["BaseEvaluator", "BaseGrader", "EvalContext"]
