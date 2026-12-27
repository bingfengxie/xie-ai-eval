"""Recursive subset and tool-parameter matching helpers for Graders."""

from __future__ import annotations

import fnmatch
import json
import re
from typing import Any

from .utils import json_equal

_COMPARISON_RE = re.compile(r"^(<=|<|>=|>|!=)(.+)$", re.DOTALL)


def decode_json_string(value: Any) -> Any:
    """Tool arguments often carry nested payloads as JSON strings."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _match_list_items(
    expected: list[Any], actual: list[Any], index: int, used: set[int], matcher
) -> bool:
    if index == len(expected):
        return True
    item = expected[index]
    for candidate_index, candidate in enumerate(actual):
        if candidate_index in used or not matcher(item, candidate):
            continue
        used.add(candidate_index)
        if _match_list_items(expected, actual, index + 1, used, matcher):
            return True
        used.remove(candidate_index)
    return False


def is_subset(expected: Any, actual: Any) -> bool:
    """Return True when ``actual`` contains every part of ``expected``.

    Mappings match recursively; lists match unordered and one-to-one (so
    duplicate expected items require distinct actual items).
    """
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and is_subset(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and _match_list_items(
            expected, actual, 0, set(), is_subset
        )
    return json_equal(expected, actual)


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _has_glob(value: str) -> bool:
    return any(char in value for char in "*?[")


def _match_glob_segments(pattern: str, value: str) -> bool:
    """Path-aware glob: ``*`` and ``?`` never cross a ``/`` boundary.

    ``src/auth/*`` matches ``src/auth/login.ts`` but not
    ``src/auth/sub/login.ts`` because each ``/``-separated segment is matched
    independently with the same segment count.
    """
    pattern_parts = pattern.split("/")
    value_parts = value.split("/")
    if len(pattern_parts) != len(value_parts):
        return False
    return all(
        fnmatch.fnmatchcase(value_part, pattern_part)
        for pattern_part, value_part in zip(pattern_parts, value_parts)
    )


def _apply_comparison(operator: str, bound_text: str, actual: Any) -> bool:
    bound_num = _to_number(bound_text)
    actual_num = _to_number(actual)
    if bound_num is not None and actual_num is not None:
        left, right = actual_num, bound_num
    else:
        left = str(actual) if actual is not None else ""
        right = str(bound_text)
    if operator == "<=":
        return left <= right
    if operator == "<":
        return left < right
    if operator == ">=":
        return left >= right
    if operator == ">":
        return left > right
    if operator == "!=":
        return left != right
    return False


def params_match(expected: Any, actual: Any) -> bool:
    """Match expected tool parameters against an actual argument value.

    Supports exact values, recursive subsets for mappings/lists, comparison
    constraints on strings (``<=100``, ``<5``, ``>=1``, ``>0``, ``!=x``) and
    path-aware glob wildcards on strings (``src/auth/*`` matches
    ``src/auth/login.ts`` but not ``src/auth/sub/login.ts``).
    """
    actual = decode_json_string(actual)
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and params_match(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and _match_list_items(
            expected, actual, 0, set(), params_match
        )
    if isinstance(expected, str):
        comparison = _COMPARISON_RE.fullmatch(expected)
        if comparison is not None:
            return _apply_comparison(comparison.group(1), comparison.group(2), actual)
        if _has_glob(expected):
            return isinstance(actual, str) and _match_glob_segments(expected, actual)
    return json_equal(expected, actual)
