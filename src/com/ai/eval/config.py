"""Task configuration schema and loader.

A task is fully described by one YAML/JSON document.  Everything that affects
the result of an evaluation run - dataset, system under test, evaluators,
budget, retries, concurrency and alerts - lives here so a run can be
reproduced from its stored configuration.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .errors import ConfigError

_ENV_PATTERN = re.compile(r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*)(?::-?(?P<default>[^}]*))?\}")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class DatasetConfig(_StrictModel):
    path: str
    format: Literal["jsonl", "json", "yaml"] | None = None
    limit: int | None = Field(default=None, ge=1)
    id_field: str = "id"
    input_field: str = "input"
    expected_field: str = "expected"
    context_field: str = "context"
    metadata_field: str = "metadata"
    encoding: str = "utf-8"


class BudgetConfig(_StrictModel):
    """Hard stops for one evaluation run."""

    max_tokens: int | None = Field(default=None, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0)
    max_seconds: float | None = Field(default=None, ge=0)
    per_sample_timeout_s: float = Field(default=120.0, gt=0)


class RetryConfig(_StrictModel):
    max_attempts: int = Field(default=2, ge=1, le=10)
    initial_backoff_s: float = Field(default=0.5, ge=0)
    backoff_multiplier: float = Field(default=2.0, ge=1)
    retry_on: list[Literal["error", "timeout"]] = Field(
        default_factory=lambda: ["error", "timeout"]
    )


class ConcurrencyConfig(_StrictModel):
    #: Logical shards; samples are round-robin distributed over shards.
    shards: int = Field(default=4, ge=1, le=1024)
    #: Global ceiling of concurrently running samples across all shards.
    max_concurrency: int = Field(default=8, ge=1, le=1024)


class RetrieverConfig(_StrictModel):
    knowledge_base: str
    top_k: int = Field(default=3, ge=1, le=100)
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)
    embedder: dict[str, Any] = Field(default_factory=lambda: {"provider": "hashing", "dimensions": 1024})


class TargetConfig(_StrictModel):
    """Description of the system under test."""

    type: Literal["model", "react_agent", "rag"]
    name: str | None = None
    provider: str = "offline"
    model: str = "offline"
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    system_prompt: str | None = None
    prompt_template: str | None = None
    tools: list[str] = Field(default_factory=lambda: ["calculator"])
    max_steps: int = Field(default=6, ge=1, le=50)
    retriever: RetrieverConfig | None = None
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_rag(self) -> "TargetConfig":
        if self.type == "rag" and self.retriever is None:
            raise ValueError("target.type=rag requires target.retriever")
        return self


class EvaluatorConfig(_StrictModel):
    type: str
    name: str | None = None
    weight: float = Field(default=1.0, gt=0)
    required: bool = True
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    params: dict[str, Any] = Field(default_factory=dict)


class AlertingConfig(_StrictModel):
    #: metric name -> minimum pass rate (0..1).  The special key
    #: ``overall_pass_rate`` checks the run-level pass rate.
    thresholds: dict[str, float] = Field(default_factory=dict)
    webhook_url: str | None = None
    fail_on_alert: bool = False

    @field_validator("thresholds")
    @classmethod
    def _thresholds_in_range(cls, value: dict[str, float]) -> dict[str, float]:
        for metric, threshold in value.items():
            if not 0.0 <= float(threshold) <= 1.0:
                raise ValueError(f"alert threshold for {metric!r} must be within [0, 1]")
        return value


class TaskConfig(_StrictModel):
    """A complete, reproducible evaluation task."""

    name: str
    description: str = ""
    dataset: DatasetConfig
    target: TargetConfig
    evaluators: list[EvaluatorConfig] = Field(min_length=1)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    retries: RetryConfig = Field(default_factory=RetryConfig)
    concurrency: ConcurrencyConfig = Field(default_factory=ConcurrencyConfig)
    alerting: AlertingConfig = Field(default_factory=AlertingConfig)
    output_dir: str = "runs"
    priority: int = Field(default=5, ge=0, le=100)
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _unique_evaluator_names(self) -> "TaskConfig":
        seen: set[str] = set()
        for cls in self.evaluators:
            name = cls.name or cls.type
            if name in seen:
                raise ValueError(
                    f"duplicate evaluator/metric name {name!r}; give each evaluator an explicit name"
                )
            seen.add(name)
        if self.target.type == "rag" and self.target.retriever is None:
            raise ValueError("target.type=rag requires target.retriever")
        return self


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


def _resolve_paths(config: TaskConfig, base_dir: Path) -> TaskConfig:
    def resolve(raw: str) -> str:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = base_dir / candidate
        return str(candidate.resolve())

    config.dataset.path = resolve(config.dataset.path)
    config.output_dir = resolve(config.output_dir)
    if config.target.retriever is not None:
        config.target.retriever.knowledge_base = resolve(
            config.target.retriever.knowledge_base
        )
    return config


def load_task_config(path: str | Path) -> TaskConfig:
    """Load, expand and validate a YAML/JSON task configuration."""

    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise ConfigError(f"config file not found: {config_path}")

    raw = _read_mapping(config_path)
    missing: list[str] = []
    raw = _expand_env(raw, missing)
    if missing:
        names = ", ".join(sorted(set(missing)))
        raise ConfigError(f"missing environment variables referenced by config: {names}")

    try:
        config = TaskConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"invalid task config {config_path}:\n{exc}") from exc

    return _resolve_paths(config, config_path.parent)


def load_task_config_from_dict(
    data: dict[str, Any], *, base_dir: str | Path | None = None
) -> TaskConfig:
    """Validate an in-memory config (used by tests and API callers)."""

    missing: list[str] = []
    expanded = _expand_env(data, missing)
    if missing:
        raise ConfigError(f"missing environment variables: {', '.join(sorted(set(missing)))}")
    try:
        config = TaskConfig.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigError(f"invalid task config:\n{exc}") from exc
    if base_dir is not None:
        config = _resolve_paths(config, Path(base_dir).resolve())
    return config


_SENSITIVE_KEY = re.compile(r"(api[_-]?key|secret|password|token)$", re.IGNORECASE)


def redact_config(value: Any) -> Any:
    """Recursively redact likely secrets before persisting a run config."""

    if isinstance(value, dict):
        return {
            key: ("***redacted***" if _SENSITIVE_KEY.search(str(key)) else redact_config(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_config(item) for item in value]
    return value
