"""State check Grader: assert the Environment Outcome against an expected subset."""

from __future__ import annotations

from typing import Any

from ..domain import GraderResult
from .base import BaseGrader, EvalContext
from .matching import is_subset


class StateCheckGrader(BaseGrader):
    """Check ``expect`` as a recursive subset of the Environment Outcome.

    Each top-level ``expect`` entry produces one Assertion.
    """

    type = "state_check"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expect = self.config.expect or {}
        assertions = []
        assertion_details: list[dict[str, Any]] = []
        for key, expected_value in expect.items():
            actual_value = context.outcome.get(key)
            passed = is_subset(expected_value, actual_value)
            reason = (
                f"outcome {key!r} contains expected subset"
                if passed
                else f"outcome {key!r} does not contain expected subset"
            )
            assertions.append(self.assertion(key, passed, reason=reason))
            assertion_details.append(
                {"name": key, "expected": expected_value, "actual": actual_value, "passed": passed}
            )
        failed = [item.name for item in assertions if not item.passed]
        reason = (
            "state check passed"
            if not failed
            else f"state check failed: {', '.join(failed)}"
        )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={"assertion_details": assertion_details},
        )
