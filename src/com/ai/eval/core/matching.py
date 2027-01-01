"""Unified value matching rules (design doc 8.1).

Used by ``tool_calls.params``, ``response_check.checks`` and
``state_check.checks``.  Paths are simple JSONPath: ``$.a.b[0].c`` with ``$``
as the root; wildcards/filters are not supported.
"""

from __future__ import annotations

import json
import re
from typing import Any

MISSING = object()

_COMPARE_STRING_RE = re.compile(r"^\s*(<=|>=|==|!=|<|>)\s*(-?\d+(?:\.\d+)?)\s*$")
_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "regex", "contains", "exists", "in"}


def decode_json_string(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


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


def _to_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _list_contains(
    expected: list[Any], actual: list[Any], index: int, used: set[int], matcher
) -> bool:
    if index == len(expected):
        return True
    item = expected[index]
    for candidate_index, candidate in enumerate(actual):
        if candidate_index in used or not matcher(item, candidate):
            continue
        used.add(candidate_index)
        if _list_contains(expected, actual, index + 1, used, matcher):
            return True
        used.remove(candidate_index)
    return False


def _regex_match(pattern: str, actual: Any) -> bool:
    if not isinstance(actual, str):
        return False
    try:
        return re.fullmatch(pattern, actual) is not None
    except re.error:
        return False


def infer_match(expected: Any, actual: Any) -> bool:
    """Match ``actual`` against ``expected`` using value-type inference."""
    actual = decode_json_string(actual)

    if isinstance(expected, bool):
        return isinstance(actual, bool) and actual is expected
    if isinstance(expected, (int, float)):
        if isinstance(actual, bool) or not isinstance(actual, (int, float)):
            return False
        return float(actual) == float(expected)
    if isinstance(expected, str):
        comparison = _COMPARE_STRING_RE.fullmatch(expected)
        if comparison is not None:
            operator, bound_text = comparison.group(1), comparison.group(2)
            actual_num = _to_number(actual)
            if actual_num is None:
                return False
            bound = float(bound_text)
            if operator == "<=":
                return actual_num <= bound
            if operator == "<":
                return actual_num < bound
            if operator == ">=":
                return actual_num >= bound
            if operator == ">":
                return actual_num > bound
            if operator == "!=":
                return actual_num != bound
            if operator == "==":
                return actual_num == bound
            return False
        return _regex_match(expected, actual)
    if isinstance(expected, (list, tuple)):
        if not isinstance(actual, list):
            return False
        return _list_contains(list(expected), actual, 0, set(), infer_match)
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and infer_match(value, actual[key])
            for key, value in expected.items()
        )
    return json_equal(expected, actual)


def resolve_path(root: Any, path: str) -> Any:
    """Resolve a simple JSONPath (``$.a.b[0].c``); returns ``MISSING`` if absent."""
    if not isinstance(path, str) or not path.startswith("$"):
        return MISSING
    if path == "$":
        return root
    cur = root
    index = 1
    length = len(path)
    while index < length:
        char = path[index]
        if char == ".":
            index += 1
            end = index
            while end < length and path[end] not in ".[":
                end += 1
            key = path[index:end]
            if not key or not isinstance(cur, dict) or key not in cur:
                return MISSING
            cur = cur[key]
            index = end
        elif char == "[":
            bracket = path.find("]", index)
            if bracket < 0:
                return MISSING
            raw = path[index + 1 : bracket].strip()
            try:
                idx = int(raw)
            except ValueError:
                return MISSING
            if not isinstance(cur, list) or idx < 0 or idx >= len(cur):
                return MISSING
            cur = cur[idx]
            index = bracket + 1
        else:
            return MISSING
    return cur


def _contains_match(expected: Any, actual: Any) -> bool:
    actual = decode_json_string(actual)
    if isinstance(expected, (list, tuple)):
        if not isinstance(actual, list):
            return infer_match(expected, actual)
        return _list_contains(list(expected), actual, 0, set(), infer_match)
    if isinstance(actual, list):
        return any(infer_match(expected, item) for item in actual)
    if isinstance(expected, dict):
        return infer_match(expected, actual)
    return infer_match(expected, actual)


def apply_check(check: Any, root: Any) -> tuple[bool, str, Any]:
    """Run one ``{path, value, op?}`` check against ``root``.

    Returns ``(passed, reason, actual_value)``.
    """
    if not isinstance(check, dict):
        return False, "check must be an object", None
    path = check.get("path")
    if not isinstance(path, str) or not path.strip():
        return False, "check missing path", None
    path = path.strip()

    op = check.get("op")
    has_value = "value" in check
    value = check.get("value")

    if op is not None:
        op = str(op).strip().lower()
        if op not in _OPS:
            return False, f"unsupported op {op!r}", None
    if op == "exists":
        if not has_value:
            value = True
        resolved = resolve_path(root, path)
        exists = resolved is not MISSING
        expected_exists = bool(value)
        passed = exists == expected_exists
        reason = (
            f"{path} exists" if passed and expected_exists
            else f"{path} does not exist" if passed
            else f"{path} exists={exists}, expected exists={expected_exists}"
        )
        return passed, reason, None if resolved is MISSING else resolved

    if not has_value:
        return False, "check missing value", None

    resolved = resolve_path(root, path)
    if resolved is MISSING:
        return False, f"path not found: {path}", None

    if op is None:
        passed = infer_match(value, resolved)
        return passed, _describe(path, value, resolved, passed), resolved

    if op == "eq":
        passed = json_equal(value, resolved)
    elif op == "ne":
        passed = not json_equal(value, resolved)
    elif op in {"gt", "gte", "lt", "lte"}:
        bound = _to_number(value)
        actual = _to_number(resolved)
        if bound is None:
            return False, f"op {op} requires numeric value", resolved
        if actual is None:
            passed = False
        elif op == "gt":
            passed = actual > bound
        elif op == "gte":
            passed = actual >= bound
        elif op == "lt":
            passed = actual < bound
        else:
            passed = actual <= bound
    elif op == "regex":
        if not isinstance(value, str):
            return False, "op regex requires string value", resolved
        passed = _regex_match(value, resolved)
    elif op == "contains":
        passed = _contains_match(value, resolved)
    elif op == "in":
        if not isinstance(value, (list, tuple)):
            return False, "op in requires array value", resolved
        if isinstance(resolved, (list, dict)):
            passed = False
        else:
            passed = any(infer_match(member, resolved) for member in value)
    else:  # pragma: no cover - guarded above
        return False, f"unsupported op {op!r}", resolved
    return passed, _describe(path, value, resolved, passed, op=op), resolved


def _describe(
    path: str, expected: Any, actual: Any, passed: bool, *, op: str | None = None
) -> str:
    prefix = f"op={op} " if op else ""
    if passed:
        return f"{path} matched {prefix}expected={expected!r}"
    return f"{path} mismatch {prefix}expected={expected!r} actual={actual!r}"
