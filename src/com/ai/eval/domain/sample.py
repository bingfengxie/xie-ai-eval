"""Task entity."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Task(BaseModel):
    """A single test case from an evaluation dataset."""

    id: str
    input: str
    expected: Any | None = None
    context: Any | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


# Temporary compatibility alias (removed in the contract ticket).
EvalSample = Task
