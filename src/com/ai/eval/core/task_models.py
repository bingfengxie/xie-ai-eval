"""Task JSON models, validation and snapshot helpers (design doc 5.2 / 8.2)."""

from __future__ import annotations

import re
from typing import Any

from ..domain.status import VALID_KINDS
from ..errors import ConfigError, TasksError

GRADER_TYPES = (
    "tool_calls",
    "llm_rubric",
    "response_check",
    "state_check",
    "transcript",
    "deterministic_tests",
)
_GRADER_TYPE_SET = set(GRADER_TYPES)
_TASK_FIELDS = {"id", "kinds", "input", "confirmation", "graders"}
_SCORING_MODES = {"binary", "weighted", "hybrid"}
_GRADER_FIELDS: dict[str, set[str]] = {
    "tool_calls": {"required"},
    "llm_rubric": {"rubric", "assertions", "model", "endpoint", "api_key"},
    "response_check": {"checks"},
    "state_check": {"sources"},
    "transcript": {"max_turns"},
    "deterministic_tests": {"required"},
}
_COMMON_GRADER_FIELDS = {"type", "weight"}
_ALLOWED_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "regex", "contains", "exists", "in"}
_PATHLIKE_RE = re.compile(r"^[A-Za-z0-9_.\-/]+\.(?:md|markdown|txt)$")


def validate_kinds(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError("kinds must be a non-empty list")
    for kind in value:
        if kind not in VALID_KINDS:
            raise ValueError(
                f"kinds has invalid value {kind!r}; allowed: capability, regression"
            )
    if len(set(value)) != len(value):
        raise ValueError("kinds must not contain duplicates")
    return list(value)


def _validate_checks(checks: Any, *, label: str) -> None:
    if not isinstance(checks, list) or not checks:
        raise ConfigError(f"{label} requires a non-empty checks list")
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            raise ConfigError(f"{label}[{index}] must be an object")
        op = check.get("op")
        if op is not None and str(op).strip().lower() not in _ALLOWED_OPS:
            raise ConfigError(f"{label}[{index}] has unsupported op {op!r}")
        # Missing path / value is intentionally tolerated here: design doc
        # says such a check fails its assertion at evaluation time.


def _validate_source(source: Any, label: str) -> dict[str, Any]:
    if not isinstance(source, dict):
        raise ConfigError(f"{label} must be an object")
    source_type = source.get("type")
    if source_type == "http":
        allowed = {"type", "method", "url", "headers", "body", "timeout_s"}
        unknown = set(source) - allowed
        if unknown:
            raise ConfigError(f"{label} has unknown field(s): {', '.join(sorted(unknown))}")
        if not isinstance(source.get("url"), str) or not source["url"].strip():
            raise ConfigError(f"{label} requires a non-empty url")
        headers = source.get("headers")
        if headers is not None and not isinstance(headers, dict):
            raise ConfigError(f"{label}.headers must be an object")
        timeout_s = source.get("timeout_s")
        if timeout_s is not None and (
            isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0
        ):
            raise ConfigError(f"{label}.timeout_s must be a positive number")
        return {"type": "http", "method": str(source.get("method") or "GET").upper(),
                "url": source["url"], **{k: v for k, v in source.items() if k not in {"type", "method", "url"}}}
    if source_type == "db":
        allowed = {"type", "dsn", "sql"}
        unknown = set(source) - allowed
        if unknown:
            raise ConfigError(f"{label} has unknown field(s): {', '.join(sorted(unknown))}")
        for field in ("dsn", "sql"):
            if not isinstance(source.get(field), str) or not source[field].strip():
                raise ConfigError(f"{label} requires a non-empty {field}")
        return dict(source)
    raise ConfigError(f"{label}.type must be 'http' or 'db'")


def _validate_grader_item(item: Any, index: int) -> dict[str, Any]:
    label = f"graders.items[{index}]"
    if not isinstance(item, dict):
        raise ConfigError(f"{label} must be an object")
    grader_type = item.get("type")
    if grader_type not in _GRADER_TYPE_SET:
        raise ConfigError(
            f"{label}.type must be one of: {', '.join(GRADER_TYPES)}"
        )
    allowed = _COMMON_GRADER_FIELDS | _GRADER_FIELDS[grader_type]
    unknown = set(item) - allowed
    if unknown:
        raise ConfigError(
            f"{label} ({grader_type}) has unknown field(s): {', '.join(sorted(unknown))}"
        )
    weight = item.get("weight", 1.0)
    if isinstance(weight, bool) or not isinstance(weight, (int, float)) or float(weight) <= 0:
        raise ConfigError(f"{label}.weight must be a number > 0")

    normalized: dict[str, Any] = {"type": grader_type, "weight": float(weight)}

    if grader_type == "tool_calls":
        required = item.get("required")
        if not isinstance(required, list) or not required:
            raise ConfigError(f"{label} requires a non-empty required list")
        items: list[dict[str, Any]] = []
        for ridx, entry in enumerate(required):
            rlabel = f"{label}.required[{ridx}]"
            if not isinstance(entry, dict):
                raise ConfigError(f"{rlabel} must be an object")
            unknown_entry = set(entry) - {"tool", "params"}
            if unknown_entry:
                raise ConfigError(f"{rlabel} has unknown field(s): {', '.join(sorted(unknown_entry))}")
            tool = entry.get("tool")
            if not isinstance(tool, str) or not tool.strip():
                raise ConfigError(f"{rlabel}.tool must be a non-empty string")
            params = entry.get("params")
            if params is not None and not isinstance(params, dict):
                raise ConfigError(f"{rlabel}.params must be an object")
            items.append({"tool": tool.strip(), **({"params": params} if params is not None else {})})
        normalized["required"] = items
    elif grader_type == "llm_rubric":
        rubric = item.get("rubric")
        if rubric is not None:
            if not isinstance(rubric, str) or not rubric.strip():
                raise ConfigError(f"{label}.rubric must be a non-empty string")
            normalized["rubric"] = rubric
        assertions = item.get("assertions")
        if not isinstance(assertions, list) or not assertions:
            raise ConfigError(f"{label} requires a non-empty assertions list")
        cleaned_assertions = []
        for aidx, assertion in enumerate(assertions):
            if not isinstance(assertion, str) or not assertion.strip():
                raise ConfigError(f"{label}.assertions[{aidx}] must be a non-empty string")
            cleaned_assertions.append(assertion)
        normalized["assertions"] = cleaned_assertions
        for field in ("model", "endpoint", "api_key"):
            value = item.get(field)
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise ConfigError(f"{label}.{field} must be a non-empty string")
                normalized[field] = value
    elif grader_type == "response_check":
        _validate_checks(item.get("checks"), label=f"{label}.checks")
        normalized["checks"] = item["checks"]
    elif grader_type == "state_check":
        sources = item.get("sources")
        if not isinstance(sources, list) or not sources:
            raise ConfigError(f"{label} requires a non-empty sources list")
        normalized_sources = []
        for sidx, entry in enumerate(sources):
            slabel = f"{label}.sources[{sidx}]"
            if not isinstance(entry, dict):
                raise ConfigError(f"{slabel} must be an object")
            unknown_entry = set(entry) - {"source", "checks"}
            if unknown_entry:
                raise ConfigError(f"{slabel} has unknown field(s): {', '.join(sorted(unknown_entry))}")
            source = _validate_source(entry.get("source"), f"{slabel}.source")
            _validate_checks(entry.get("checks"), label=f"{slabel}.checks")
            normalized_sources.append({"source": source, "checks": entry["checks"]})
        normalized["sources"] = normalized_sources
    elif grader_type == "transcript":
        max_turns = item.get("max_turns")
        if max_turns is None:
            raise ConfigError(f"{label} requires max_turns")
        if isinstance(max_turns, bool) or not isinstance(max_turns, int) or max_turns < 0:
            raise ConfigError(f"{label}.max_turns must be a non-negative integer")
        normalized["max_turns"] = max_turns
    elif grader_type == "deterministic_tests":
        required = item.get("required")
        if not isinstance(required, list) or not required:
            raise ConfigError(f"{label} requires a non-empty required list")
        files: list[str] = []
        for ridx, entry in enumerate(required):
            if not isinstance(entry, str) or not entry.strip():
                raise ConfigError(f"{label}.required[{ridx}] must be a non-empty string")
            name = entry.strip()
            if not name.endswith(".py"):
                raise ConfigError(f"{label}.required[{ridx}] must be a .py file")
            files.append(name)
        if len(set(files)) != len(files):
            raise ConfigError(f"{label}.required entries must be unique")
        normalized["required"] = files
    return normalized


def parse_scoring(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"mode": "hybrid", "threshold": 1.0}
    if not isinstance(raw, dict):
        raise ConfigError("graders.scoring must be an object")
    unknown = set(raw) - {"mode", "threshold"}
    if unknown:
        raise ConfigError(f"graders.scoring has unknown field(s): {', '.join(sorted(unknown))}")
    mode = raw.get("mode", "hybrid")
    if mode not in _SCORING_MODES:
        raise ConfigError("graders.scoring.mode must be one of: binary, weighted, hybrid")
    threshold = raw.get("threshold")
    if mode == "binary":
        # threshold is ignored in binary mode even if configured
        if threshold is not None and (
            isinstance(threshold, bool) or not isinstance(threshold, (int, float))
        ):
            raise ConfigError("graders.scoring.threshold must be a number")
        return {"mode": "binary"}
    if threshold is None:
        if "mode" in raw:
            raise ConfigError(f"graders.scoring.threshold is required for {mode} mode")
        threshold = 1.0
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ConfigError("graders.scoring.threshold must be a number in [0, 1]")
    threshold = float(threshold)
    if threshold < 0.0 or threshold > 1.0:
        raise ConfigError("graders.scoring.threshold must be in [0, 1]")
    return {"mode": mode, "threshold": threshold}


def _looks_like_path(text: str) -> bool:
    if "\n" in text or len(text) > 200:
        return False
    stripped = text.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        return False
    return bool(_PATHLIKE_RE.fullmatch(stripped)) or ("/" in stripped and "." in stripped)


def _validate_files_requirements(item: dict[str, Any], files: dict[str, str]) -> None:
    grader_type = item["type"]
    if grader_type == "deterministic_tests":
        for filename in item["required"]:
            if filename not in files:
                raise ConfigError(
                    f"deterministic_tests file not found in attachments: {filename}"
                )
    elif grader_type == "llm_rubric":
        rubric = item.get("rubric")
        if rubric and _looks_like_path(rubric) and rubric not in files:
            raise ConfigError(f"llm_rubric rubric file not found in attachments: {rubric}")


def validate_task(raw: Any, *, files: dict[str, str] | None = None) -> dict[str, Any]:
    """Validate and normalise one Task JSON object."""
    if not isinstance(raw, dict):
        raise TasksError("task must be a JSON object")
    unknown = sorted(set(raw) - _TASK_FIELDS)
    if unknown:
        raise TasksError(f"task has unknown field(s): {', '.join(unknown)}")
    task_id = raw.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise TasksError("task.id must be a non-empty string")
    task_id = task_id.strip()

    try:
        kinds = validate_kinds(raw.get("kinds"))
    except ValueError as exc:
        raise TasksError(str(exc)) from exc

    input_value = raw.get("input")
    if not isinstance(input_value, str) or not input_value.strip():
        raise TasksError("task.input must be a non-empty string")

    confirmation = raw.get("confirmation")
    normalized_confirmation: list[str] | None = None
    if confirmation is not None:
        if isinstance(confirmation, str):
            if not confirmation.strip():
                raise TasksError("task.confirmation must not be an empty string")
            normalized_confirmation = [confirmation]
        elif isinstance(confirmation, list):
            if not confirmation:
                raise TasksError("task.confirmation must not be an empty list")
            normalized_confirmation = []
            for index, item in enumerate(confirmation):
                if not isinstance(item, str) or not item.strip():
                    raise TasksError(
                        f"task.confirmation[{index}] must be a non-empty string"
                    )
                normalized_confirmation.append(item)
        else:
            raise TasksError("task.confirmation must be a string or list of strings")

    graders_raw = raw.get("graders")
    if not isinstance(graders_raw, dict):
        raise TasksError("task.graders must be an object with scoring and items")
    unknown_grader = set(graders_raw) - {"scoring", "items"}
    if unknown_grader:
        raise TasksError(
            f"task.graders has unknown field(s): {', '.join(sorted(unknown_grader))}"
        )
    try:
        scoring = parse_scoring(graders_raw.get("scoring"))
        items_raw = graders_raw.get("items")
        if not isinstance(items_raw, list) or not items_raw:
            raise ConfigError("task.graders.items must be a non-empty list")
        items = [_validate_grader_item(item, idx) for idx, item in enumerate(items_raw)]
        types = [item["type"] for item in items]
        if len(set(types)) != len(types):
            raise ConfigError("task.graders.items must not contain duplicate grader types")
        file_map = dict(files or {})
        for item in items:
            _validate_files_requirements(item, file_map)
    except ConfigError as exc:
        raise TasksError(str(exc)) from exc

    return {
        "id": task_id,
        "kinds": kinds,
        "input": input_value,
        "confirmation": normalized_confirmation,
        "graders": {"scoring": scoring, "items": items},
    }


def task_to_snapshot(task: dict[str, Any], files: dict[str, str] | None = None) -> dict[str, Any]:
    snapshot = {
        "id": task["id"],
        "kinds": task["kinds"],
        "input": task["input"],
        "confirmation": task.get("confirmation"),
        "graders": task["graders"],
        "files": dict(files or {}),
    }
    return snapshot


def validate_filename(filename: str) -> str:
    name = str(filename).replace("\\", "/").strip()
    name = name.lstrip("/")
    parts = [part for part in name.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        raise TasksError(f"invalid attachment filename: {filename!r}")
    return "/".join(parts)
