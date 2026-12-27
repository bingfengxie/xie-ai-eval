"""Task entity."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from .status import SuiteKind

VALID_KINDS = frozenset({"capability", "regression"})


def validate_kinds(value: Any) -> list[str]:
    """Validate a ``kinds`` list: required, non-empty, legal and unique.

    Raises ``ValueError`` with a stable message.  The Task loader wraps this in
    a :class:`~com.ai.eval.errors.TasksError` carrying the file path and line
    number, while the domain model reuses it so both paths share one rule set.
    """
    if not isinstance(value, list) or not value:
        raise ValueError("kinds must be a non-empty list")
    for kind in value:
        if kind not in VALID_KINDS:
            raise ValueError(
                f"kinds has invalid value {kind!r}; "
                "allowed: capability, regression"
            )
    if len(set(value)) != len(value):
        raise ValueError("kinds must not contain duplicates")
    return value


class Task(BaseModel):
    """A single test case from an evaluation task file.

    Standard top-level fields (in documentation order): ``id``, ``kinds``,
    ``input``, ``expected``, ``context``, ``graders``, ``reference_solution``,
    ``metadata``.  ``kinds`` declares which suite classifications the Task
    belongs to; it is required, non-empty, unique and limited to
    ``capability | regression``.
    """

    id: str
    kinds: list[SuiteKind] = Field(default_factory=lambda: ["capability"])
    input: str
    expected: Any | None = None
    context: Any | None = None
    graders: list[Any] = Field(default_factory=list)
    reference_solution: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("kinds")
    @classmethod
    def _kinds_valid(cls, value: list[str]) -> list[str]:
        return validate_kinds(value)
