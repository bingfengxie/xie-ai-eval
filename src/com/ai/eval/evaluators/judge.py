"""Compatibility shim: use ``com.ai.eval.graders.judge``."""

from com.ai.eval.graders.judge import LLMJudgeEvaluator, LLMJudgeGrader

__all__ = ["LLMJudgeEvaluator", "LLMJudgeGrader"]
