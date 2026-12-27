"""Environment contract and current-environment context."""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

from ..domain import Task


class Environment:
    """Pluggable environment lifecycle used around every Trial.

    Different Tasks may call lifecycle methods concurrently on the same
    Environment instance (bounded by ``ConcurrencyConfig``), so implementations
    should isolate state by ``task.id``. Trials within a Task run serially
    unless ``concurrency.parallel_trials`` is enabled for an Environment that
    supports concurrent ``reset``/``observe_outcome``.
    """

    type = "base"

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        self.options: dict[str, Any] = dict(options or {})

    def attach_store(self, store: Any) -> None:
        """Optionally receive the platform store."""

    async def prepare(self, task: Task) -> None:
        """Prepare the environment for running a Task."""

    async def reset(self, task: Task, trial_index: int) -> None:
        """Reset the environment before a Trial starts."""

    async def observe_outcome(self, task: Task) -> dict[str, Any]:
        """Observe the environment's final state after a Trial."""
        return {}

    async def run_deterministic_tests(
        self, task: Task, test_files: list[str]
    ) -> dict[str, bool] | None:
        """Optional deterministic test execution capability.

        Returns a mapping of test file name -> pass/fail.  Environments that do
        not support deterministic test execution (including the default noop
        Environment) return ``None``; the ``deterministic_tests`` Grader reports
        an explicit unsupported failure in that case.
        """
        return None

    async def cleanup(self, task: Task) -> None:
        """Release resources after all Trials for a Task have finished."""


_current_environment: ContextVar[Environment | None] = ContextVar(
    "xie_eval_current_environment", default=None
)


def bind_environment(environment: Environment) -> Token[Environment | None]:
    return _current_environment.set(environment)


def reset_environment(token: Token[Environment | None]) -> None:
    _current_environment.reset(token)


def current_environment() -> Environment | None:
    return _current_environment.get()
