"""Secret redaction shared by persisted config and OTLP trace storage."""

from __future__ import annotations

import re
from typing import Any

REDACTED = "******"

_SENSITIVE_NAME = (
    r"(?:[A-Za-z0-9_.-]*?(?:api[_-]?key|apikey|secret|password|passwd|pwd|"
    r"authorization|credential|credentials|private[_-]?key|access[_-]?key|"
    r"(?:auth|access|refresh|id)[_-]?token)|token)"
)
_SENSITIVE_KEY_EXACT = re.compile(
    r"(?:^|[._-])(?:api[_-]?key|apikey|secret|secret[_-]?key|password|passwd|pwd|"
    r"authorization|credential|credentials|private[_-]?key|access[_-]?key|"
    r"(?:auth|access|refresh|id)[_-]?token|token)$",
    re.IGNORECASE,
)

_BEARER_RE = re.compile(
    r"(\b(?:bearer|basic)\s+)([A-Za-z0-9._~+/=-]{4,})",
    re.IGNORECASE,
)
_SECRET_VALUE_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9._-]{6,}|xox[baprs]-[A-Za-z0-9-]{6,}|"
    r"gh[pousr]_[A-Za-z0-9]{6,}|AKIA[0-9A-Z]{12,})\b"
)
_KV_RE = re.compile(
    rf'(?P<prefix>(?P<quote>["\']?)(?P<key>{_SENSITIVE_NAME})(?P=quote)\s*[:=]\s*)'
    r'(?P<value>"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^\n\r,;}\]]+)',
    re.IGNORECASE,
)


def is_sensitive_key(key: str) -> bool:
    """Return True when a mapping key names a secret-bearing field."""
    text = str(key).strip()
    if not text:
        return False
    return bool(_SENSITIVE_KEY_EXACT.search(text))


def _mask_kv(match: re.Match[str]) -> str:
    value = match.group("value")
    if value in {'""', "''"}:
        return match.group(0)
    if value.startswith('"') and value.endswith('"'):
        masked = f'"{REDACTED}"'
    elif value.startswith("'") and value.endswith("'"):
        masked = f"'{REDACTED}'"
    else:
        masked = REDACTED
    return match.group("prefix") + masked


def redact_text(text: str) -> str:
    """Mask secret literals and embedded key/value pairs in free text."""
    if not text:
        return text
    result = _BEARER_RE.sub(lambda match: match.group(1) + REDACTED, text)
    result = _SECRET_VALUE_RE.sub(REDACTED, result)
    result = _KV_RE.sub(_mask_kv, result)
    return result


def redact_value(value: Any) -> Any:
    """Recursively mask sensitive mapping values and secret-looking strings."""
    if isinstance(value, dict):
        redacted: dict[Any, Any] = {}
        for key, item in value.items():
            if is_sensitive_key(str(key)):
                redacted[key] = REDACTED
            else:
                redacted[key] = redact_value(item)
        return redacted
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact_otel_span(span: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an OTLP span dict with attributes/events/resource redacted."""
    redacted = dict(span)
    redacted["attributes"] = redact_value(span.get("attributes") or {})
    redacted["resource"] = redact_value(span.get("resource") or {})
    events = span.get("events")
    if isinstance(events, list):
        redacted_events: list[Any] = []
        for event in events:
            if isinstance(event, dict):
                item = dict(event)
                if isinstance(event.get("attributes"), dict):
                    item["attributes"] = redact_value(event["attributes"])
                redacted_events.append(item)
            else:
                redacted_events.append(event)
        redacted["events"] = redacted_events
    status = span.get("status")
    if isinstance(status, dict):
        redacted_status = dict(status)
        if isinstance(status.get("message"), str):
            redacted_status["message"] = redact_text(status["message"])
        redacted["status"] = redacted_status
    return redacted
