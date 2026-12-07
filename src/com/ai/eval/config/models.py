"""Pydantic schema for a complete, reproducible evaluation task."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    embedder: dict[str, Any] = Field(
        default_factory=lambda: {"provider": "hashing", "dimensions": 1024}
    )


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
    def _check_rag(self) -> TargetConfig:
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
                raise ValueError(
                    f"alert threshold for {metric!r} must be within [0, 1]"
                )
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
    def _unique_evaluator_names(self) -> TaskConfig:
        seen: set[str] = set()
        for config in self.evaluators:
            name = config.name or config.type
            if name in seen:
                raise ValueError(
                    f"duplicate evaluator/metric name {name!r}; "
                    "give each evaluator an explicit name"
                )
            seen.add(name)
        if self.target.type == "rag" and self.target.retriever is None:
            raise ValueError("target.type=rag requires target.retriever")
        return self
