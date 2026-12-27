"""Tool calls Grader: assert required tools (and parameters) were called."""

from __future__ import annotations

from ..domain import GraderResult
from .base import BaseGrader, EvalContext
from .matching import params_match


class ToolCallsGrader(BaseGrader):
    """Match every required tool call against successful TOOL steps.

    ``required`` is a non-empty list of ``{tool, params?}``.  Each required
    call produces one Assertion; the Grader passes only when every call matches.
    """

    type = "tool_calls"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        required = self.config.required or []
        successful_steps = [
            step
            for step in context.result.trace.steps
            if step.kind == "TOOL" and step.error is None
        ]
        assertions = []
        matched_calls: list[str] = []
        for item in required:
            tool = item.get("tool")
            params = item.get("params")
            candidates = [step for step in successful_steps if step.name == tool]
            if params is not None:
                passed = any(params_match(params, step.input) for step in candidates)
                reason = (
                    f"tool {tool} called with matching params"
                    if passed
                    else f"tool {tool} params did not match"
                )
            else:
                passed = bool(candidates)
                reason = f"tool {tool} called" if passed else f"tool {tool} not called"
            if passed:
                matched_calls.append(str(tool))
            assertions.append(self.assertion(f"tool:{tool}", passed, reason=reason))

        missing = [
            str(item.get("tool"))
            for item, assertion in zip(required, assertions)
            if not assertion.passed
        ]
        reason = (
            "all required tool calls matched"
            if not missing
            else f"missing required tool calls: {', '.join(missing)}"
        )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={
                "required_tools": [str(item.get("tool")) for item in required],
                "matched": matched_calls,
                "missing": missing,
            },
        )
