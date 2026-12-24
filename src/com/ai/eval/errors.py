"""Exception hierarchy for xie-ai-eval."""

from __future__ import annotations


class EvalError(Exception):
    """Base class for all platform errors."""


class ConfigError(EvalError):
    """Invalid or missing task configuration."""


class DatasetError(EvalError):
    """Invalid or unreadable evaluation dataset."""


class AgentHarnessError(EvalError):
    """The system under test failed."""


class GraderError(EvalError):
    """A Grader could not produce a score."""


class StoreError(EvalError):
    """Persistence layer failure."""


class BudgetExceeded(EvalError):
    """The configured budget (tokens / cost / wall-clock) was exhausted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# Temporary compatibility aliases (removed in the contract ticket).
TargetError = AgentHarnessError
EvaluatorError = GraderError
