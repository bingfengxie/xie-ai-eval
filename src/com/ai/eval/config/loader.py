"""Load, expand and validate evaluation suite configuration files."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from ..errors import ConfigError
from .models import EvaluationSuiteConfig

_ENV_PATTERN = re.compile(
    r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-?(?P<default>[^}]*))?\}"
)


def _expand_env(value: Any, missing: list[str]) -> Any:
    if isinstance(value, str):

        def repl(match: re.Match[str]) -> str:
            name = match.group("name")
            default = match.group("default")
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            missing.append(name)
            return match.group(0)

        return _ENV_PATTERN.sub(repl, value)
    if isinstance(value, list):
        return [_expand_env(item, missing) for item in value]
    if isinstance(value, dict):
        return {key: _expand_env(item, missing) for key, item in value.items()}
    return value


def _read_mapping(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc

    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            data = json.loads(text)
        else:
            data = yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"invalid config syntax in {path}: {exc}") from exc

    if data is None:
        raise ConfigError(f"config {path} is empty")
    if not isinstance(data, dict):
        raise ConfigError(f"config {path} must be a mapping at the top level")
    return data


def _resolve_paths(config: EvaluationSuiteConfig, base_dir: Path) -> EvaluationSuiteConfig:
    def resolve(raw: str) -> str:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        return str(candidate.resolve())

    config.dataset.path = resolve(config.dataset.path)
    config.output_dir = resolve(config.output_dir)
    otel = config.agent_harness.otel
    if otel is not None:
        if otel.agent_cwd:
            otel.agent_cwd = resolve(otel.agent_cwd)
    return config


def load_suite_config(path: str | Path) -> EvaluationSuiteConfig:
    """Load, expand and validate a YAML/JSON evaluation suite configuration."""

    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(f"config file not found: {config_path}")

    raw = _read_mapping(config_path)
    missing: list[str] = []
    raw = _expand_env(raw, missing)
    if missing:
        names = ", ".join(sorted(set(missing)))
        raise ConfigError(
            f"missing environment variables referenced by config: {names}"
        )

    try:
        config = EvaluationSuiteConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"invalid evaluation suite config {config_path}:\n{exc}") from exc

    return _resolve_paths(config, config_path.parent)


def load_suite_config_from_dict(
    data: dict[str, Any], *, base_dir: str | Path | None = None
) -> EvaluationSuiteConfig:
    """Validate an in-memory config (used by tests and API callers)."""

    missing: list[str] = []
    expanded = _expand_env(data, missing)
    if missing:
        raise ConfigError(
            f"missing environment variables: {', '.join(sorted(set(missing)))}"
        )
    try:
        config = EvaluationSuiteConfig.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigError(f"invalid evaluation suite config:\n{exc}") from exc
    if base_dir is not None:
        config = _resolve_paths(config, Path(base_dir).resolve())
    return config


# Temporary compatibility aliases (removed in the contract ticket).
load_task_config = load_suite_config
load_task_config_from_dict = load_suite_config_from_dict
