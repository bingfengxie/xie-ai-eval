"""Secret redaction for persisted run configuration."""

from __future__ import annotations

from typing import Any

from ..redaction import redact_value


def redact_config(value: Any) -> Any:
    """Recursively redact likely secrets before persisting a run config."""

    return redact_value(value)
