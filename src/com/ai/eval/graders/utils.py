"""Shared text and JSON helpers for evaluators."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from ..errors import GraderError


def normalize_text(
    text: Any,
    *,
    case_sensitive: bool = False,
    collapse_whitespace: bool = True,
    strip_punctuation: bool = False,
) -> str:
    value = unicodedata.normalize("NFKC", str(text if text is not None else "")).strip()
    if collapse_whitespace:
        value = re.sub(r"\s+", " ", value)
    if strip_punctuation:
        value = value.strip(" \t\r\n.!?。！？,，;；:：\"'")
    if not case_sensitive:
        value = value.lower()
    return value


def extract_json(text: str) -> Any:
    """Extract a JSON value from raw model output.

    Handles plain JSON, ```json fenced blocks and JSON embedded in prose.
    Raises :class:`GraderError` when nothing parseable is found.
    """

    if text is None:
        raise GraderError("cannot extract JSON from empty output")
    stripped = str(text).strip()
    if not stripped:
        raise GraderError("cannot extract JSON from empty output")

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    fence = re.search(r"```(?:json)?\s*(.*?)```", stripped, re.IGNORECASE | re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            pass

    for start_char, end_char in (("{", "}"), ("[", "]")):
        start = stripped.find(start_char)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(stripped)):
            char = stripped[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == start_char:
                depth += 1
            elif char == end_char:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stripped[start : index + 1])
                    except json.JSONDecodeError:
                        break
    raise GraderError(f"no parseable JSON found in output: {stripped[:200]!r}")


def json_equal(left: Any, right: Any) -> bool:
    """Compare JSON values without treating ``True`` as ``1``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            json_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            json_equal(a, b) for a, b in zip(left, right)
        )
    if type(left) is not type(right):
        return False
    return left == right
