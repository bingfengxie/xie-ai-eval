"""Task entity."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from .status import SuiteKind


class Task(BaseModel):
    """A single test case from an evaluation task file.

    Standard top-level fields (in documentation order): ``id``, ``kinds``,
    ``input``, ``expected``, ``context``, ``graders``, ``reference_solution``,
    ``metadata``.  ``kinds`` declares which suite classifications the Task
    belongs to; the loader enforces it as required, non-empty, unique and
    limited to ``capability | regression``.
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
    def _kinds_non_empty_and_unique(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("kinds must not be empty")
        if len(set(value)) != len(value):
            raise ValueError("kinds must not contain duplicates")
        return value
