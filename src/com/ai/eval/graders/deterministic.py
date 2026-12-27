"""Deterministic tests Grader: run listed tests via the Environment capability."""

from __future__ import annotations

from ..domain import GraderResult
from ..environments import current_environment
from .base import BaseGrader, EvalContext


class DeterministicTestsGrader(BaseGrader):
    """Run each required test file through the Environment's optional
    deterministic test execution capability.

    One Assertion is emitted per test file.  Environments without the
    capability (including the default noop Environment) fail the Grader with an
    explicit unsupported reason.
    """

    type = "deterministic_tests"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        test_files = [str(item) for item in (self.config.required or [])]
        environment = current_environment()
        capability = getattr(environment, "run_deterministic_tests", None)
        if environment is None or not callable(capability):
            reason = (
                "deterministic tests unsupported: no Environment bound "
                "(validate-suite does not construct an Environment)"
            )
            return self._unsupported(reason, test_files)

        results = await capability(context.task, test_files)
        if results is None:
            reason = (
                "deterministic tests unsupported: Environment "
                f"{type(environment).__name__!r} does not provide deterministic "
                "test execution"
            )
            return self._unsupported(reason, test_files)

        assertions = []
        for test_file in test_files:
            if test_file not in results:
                assertions.append(
                    self.assertion(
                        test_file,
                        False,
                        reason="environment reported no result for this test",
                    )
                )
                continue
            passed = bool(results[test_file])
            assertions.append(
                self.assertion(
                    test_file,
                    passed,
                    reason="passed" if passed else "failed",
                )
            )
        failed = [a.name for a in assertions if not a.passed]
        reason = (
            "all deterministic tests passed"
            if not failed
            else f"failed deterministic tests: {', '.join(failed)}"
        )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={"results": results},
        )

    def _unsupported(self, reason: str, test_files: list[str]) -> GraderResult:
        assertions = [
            self.assertion(test_file, False, reason=reason)
            for test_file in test_files
        ]
        return self.result(
            reason=reason,
            assertions=assertions,
            details={"unsupported": True},
        )
