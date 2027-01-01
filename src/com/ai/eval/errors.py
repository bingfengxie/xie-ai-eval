"""Exception hierarchy for xie-ai-eval."""

from __future__ import annotations


class EvalError(Exception):
    """Base class for all platform errors."""


class ConfigError(EvalError):
    """Invalid or missing task configuration."""


class TasksError(EvalError):
    """Invalid or unreadable evaluation task."""


class ServiceError(EvalError):
    """Business rule rejection (returned to callers as HTTP 400)."""


class NotFoundError(EvalError):
    """Requested resource does not exist (HTTP 404)."""


class GraderError(EvalError):
    """A Grader could not produce a score."""


class StoreError(EvalError):
    """Persistence layer failure."""
