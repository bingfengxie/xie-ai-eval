"""Small text template helpers (``{{run_id}}`` etc.) and ``${ENV}`` expansion."""

from __future__ import annotations

import os
import re
from typing import Any

_ENV_PATTERN = re.compile(
    r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-?(?P<default>[^}]*))?\}"
)


def render_text(text: str, values: dict[str, Any]) -> str:
    result = str(text)
    for key, value in values.items():
        result = result.replace("{{" + key + "}}", "" if value is None else str(value))
    return result


def render_value(value: Any, values: dict[str, Any]) -> Any:
    if isinstance(value, str):
        return render_text(value, values)
    if isinstance(value, list):
        return [render_value(item, values) for item in value]
    if isinstance(value, dict):
        return {key: render_value(item, values) for key, item in value.items()}
    return value


def expand_env(value: Any, *, strict: bool = False) -> Any:
    """Expand ``${NAME}`` / ``${NAME:-default}`` placeholders."""

    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        name = match.group("name")
        default = match.group("default")
        if name in os.environ:
            return os.environ[name]
        if default is not None:
            return default
        missing.append(name)
        return match.group(0)

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            return _ENV_PATTERN.sub(repl, item)
        if isinstance(item, list):
            return [walk(x) for x in item]
        if isinstance(item, dict):
            return {key: walk(x) for key, x in item.items()}
        return item

    result = walk(value)
    if strict and missing:
        names = ", ".join(sorted(set(missing)))
        raise ValueError(f"missing environment variables: {names}")
    return result


def task_template_values(
    *, run_id: Any, task_id: str, trial_id: Any, trial_index: int | None = None
) -> dict[str, Any]:
    values: dict[str, Any] = {
        "run_id": str(run_id),
        "task_id": str(task_id),
        "trial_id": str(trial_id),
    }
    if trial_index is not None:
        values["trial_index"] = str(trial_index)
    return values
