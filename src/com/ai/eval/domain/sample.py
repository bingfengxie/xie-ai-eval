"""Dataset sample entity."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class EvalSample(BaseModel):
    """One row of an evaluation dataset."""

    id: str
    input: str
    expected: Any | None = None
    context: Any | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
