"""Secret redaction for persisted run configuration."""

from __future__ import annotations

import re
from typing import Any

_SENSITIVE_KEY = re.compile(r"(api[_-]?key|secret|password|token)$", re.IGNORECASE)


def redact_config(value: Any) -> Any:
    """Recursively redact likely secrets before persisting a run config."""

    if isinstance(value, dict):
        return {
            key: (
                "***redacted***"
                if _SENSITIVE_KEY.search(str(key))
                else redact_config(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_config(item) for item in value]
    return value
