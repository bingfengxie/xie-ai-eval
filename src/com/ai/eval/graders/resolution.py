"""Resolve Task-level Grader references/overrides from Task metadata."""

from __future__ import annotations

from typing import Any

from ..config import GraderConfig
from ..domain import Task
from ..errors import ConfigError
from .base import BaseGrader
from .registry import create_graders


def resolve_task_graders(
    suite_graders: list[GraderConfig], task: Task
) -> list[GraderConfig]:
    """Return the effective Grader configs for a Task.

    ``task.metadata["graders"]`` may be a list containing:
    - strings: names referencing Suite-level Graders;
    - dicts with ``type``: inline Grader definitions;
    - dicts with ``name`` only (plus overrides): partial overrides of a
      Suite-level Grader with the same name.
    When omitted, the Suite-level Grader list is used unchanged.
    """
    raw = task.metadata.get("graders")
    if raw is None:
        return list(suite_graders)
    if not isinstance(raw, list):
        raise ConfigError("task metadata.graders must be a list")
    if not raw:
        raise ConfigError("task metadata.graders must not be empty")

    by_name: dict[str, GraderConfig] = {}
    for config in suite_graders:
        name = config.name or config.type
        by_name[name] = config

    resolved: list[GraderConfig] = []
    seen: set[str] = set()
    for item in raw:
        config: GraderConfig
        if isinstance(item, str):
            name = item.strip()
            if name not in by_name:
                raise ConfigError(
                    f"unknown grader {name!r} in task metadata.graders"
                )
            config = by_name[name].model_copy(deep=True)
        elif isinstance(item, dict):
            payload: dict[str, Any] = dict(item)
            if "type" in payload:
                try:
                    config = GraderConfig.model_validate(payload)
                except Exception as exc:  # noqa: BLE001 - normalize to ConfigError
                    raise ConfigError(
                        f"invalid inline grader in task metadata.graders: {exc}"
                    ) from exc
            else:
                name = str(payload.get("name") or "").strip()
                if not name:
                    raise ConfigError(
                        "inline metadata.graders entry requires type or name"
                    )
                if name not in by_name:
                    raise ConfigError(
                        f"unknown grader {name!r} in task metadata.graders"
                    )
                base_config = by_name[name]
                merged = base_config.model_dump()
                if (
                    "assertion_mode" not in base_config.model_fields_set
                    and "assertion_mode" not in payload
                ):
                    merged.pop("assertion_mode", None)
                merged.update(payload)
                try:
                    config = GraderConfig.model_validate(merged)
                except Exception as exc:  # noqa: BLE001
                    raise ConfigError(
                        f"invalid grader override in task metadata.graders: {exc}"
                    ) from exc
        else:
            raise ConfigError(
                "task metadata.graders entries must be strings or mappings"
            )
        name = config.name or config.type
        if name in seen:
            raise ConfigError(
                f"duplicate grader name {name!r} in task metadata.graders"
            )
        seen.add(name)
        resolved.append(config)
    return resolved


def graders_for_task(
    suite_graders: list[BaseGrader], task: Task
) -> list[BaseGrader]:
    """Resolve Task-level Grader overrides into Grader instances."""
    if task.metadata.get("graders") is None:
        return list(suite_graders)
    configs = resolve_task_graders([g.config for g in suite_graders], task)
    return create_graders(configs)
