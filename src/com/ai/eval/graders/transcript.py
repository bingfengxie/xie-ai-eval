"""Transcript Grader: process constraints over the recorded transcript."""

from __future__ import annotations

from ..domain import GraderResult
from .base import BaseGrader, EvalContext


class TranscriptGrader(BaseGrader):
    """Check that the number of LLM steps does not exceed ``max_turns``."""

    type = "transcript"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        turns = len(context.result.trace.llm_steps())
        max_turns = self.config.max_turns
        assert max_turns is not None
        passed = turns <= max_turns
        reason = (
            f"turns {turns} <= max {max_turns}"
            if passed
            else f"turns {turns} > max {max_turns}"
        )
        return self.result(
            reason=reason,
            assertions=[
                self.assertion("max_turns", passed, reason=reason)
            ],
            details={"turns": turns, "max_turns": max_turns},
        )
