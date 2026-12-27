"""Pydantic schema for a complete, reproducible evaluation suite."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from ..domain.status import SuiteKind


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class TasksConfig(_StrictModel):
    """A reference to one standard-format ``tasks.jsonl`` file.

    Only ``path`` is supported; the file is resolved relative to the suite
    configuration directory by the loader.  Legacy dataset options such as
    ``field_map`` / ``format`` / ``limit`` / ``encoding`` are rejected.
    """

    path: str


class BudgetConfig(_StrictModel):
    """Hard stops for one evaluation run."""

    max_tokens: int | None = Field(default=None, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0)
    max_seconds: float | None = Field(default=None, ge=0)
    per_trial_timeout_s: float = Field(default=120.0, gt=0)


class RetryConfig(_StrictModel):
    max_attempts: int = Field(default=2, ge=1, le=10)
    initial_backoff_s: float = Field(default=0.5, ge=0)
    backoff_multiplier: float = Field(default=2.0, ge=1)
    retry_on: list[Literal["error", "timeout"]] = Field(
        default_factory=lambda: ["error", "timeout"]
    )


class ConcurrencyConfig(_StrictModel):
    shards: int = Field(default=4, ge=1, le=1024)
    max_concurrency: int = Field(default=8, ge=1, le=1024)
    parallel_trials: bool = False


# ---------------------------------------------------------------------------
# Access-pattern configs  (otel / http)
# ---------------------------------------------------------------------------


class OtelReceiverConfig(_StrictModel):
    """Configuration for the built-in OTLP/HTTP receiver."""

    host: str = "127.0.0.1"
    port: int = Field(default=4318, ge=0, le=65535)
    paths: list[str] = Field(
        default_factory=lambda: ["/v1/traces", "/otel/v1/traces"]
    )
    auth_token: str | None = None
    auth_header: str = "authorization"
    auth_scheme: str = "Bearer"
    auto_start: bool = True
    max_body_bytes: int = Field(default=32 * 1024 * 1024, ge=1024)


class HitlConfig(_StrictModel):
    """HITL lifecycle settings.

    HITL decisions are non-continuous events: an unresolved preview is recorded
    as ``hitl_pending`` and later attached to a ``/resume`` trace by
    ``xie-eval reconcile``.  A fixed in-run wait is deliberately not supported.
    """

    expire_after_s: float = Field(default=86400.0, ge=0)


class OtelCorrelationConfig(_StrictModel):
    """How incoming traces are matched to evaluation Trials.

    Correlation is intentionally two-phase:

    1. **Primary** — exact match on ``trial_id_attribute`` (default
       ``xie_eval.trial_id``) against the Trial id
       (``{task_id}#trial-{trial_index}``).  act-agent maps the
       ``X-Xie-Eval-Trial-Id`` request header to this span attribute.
    2. **Fallback** — after ``fallback_after_s`` seconds without a primary
       trace, match ``fallback_attributes`` (session / thread / request ids)
       against task metadata or the agent command's JSON stdout.

    ``claim`` mode consumes the oldest unclaimed trace for the configured
    service and is kept for agents that cannot expose any correlation id.
    """

    mode: Literal["attribute", "claim"] = "attribute"
    trial_id_attribute: str = "xie_eval.trial_id"
    fallback_attributes: list[str] = Field(
        default_factory=lambda: [
            "session_id",
            "thread_id",
            "request_id",
            "langsmith.metadata.session_id",
            "langsmith.metadata.thread_id",
            "langsmith.metadata.request_id",
        ]
    )
    fallback_after_s: float = Field(default=5.0, ge=0)
    # A matching trace is only claimed after it has been quiet (no new span
    # batch) for this long.  Multi-turn agents (e.g. act-agent HITL preview ->
    # /resume) export several traces for the same task; the early preview
    # trace can look successful until the later turn is exported.  Keep 0 to
    # claim the first acceptable trace immediately.
    settle_s: float = Field(default=0.0, ge=0)
    hitl: HitlConfig = Field(default_factory=HitlConfig)
    # Deprecated: retained only so older configs still load.  The priority
    # fields above are authoritative.
    match_attributes: list[str] = Field(default_factory=list)
    metadata_keys: list[str] = Field(
        default_factory=lambda: ["trace_id", "session_id", "thread_id", "request_id"]
    )
    wait_for_status: Literal["any", "ok"] = "any"
    allow_claim_fallback: bool = False


class OtelConfig(_StrictModel):
    """Config for an ``otel`` type AgentHarness.

    In-process ``buffer`` mode is the default — the Agent code imports
    :func:`com.ai.eval.agent_harness.otel_harness.get_global_span_buffer` and
    pushes spans into the buffer while running.  ``collector`` mode receives
    standard OTLP/HTTP spans (optionally starting the built-in receiver),
    optionally triggers an agent command, then correlates the trace to the
    current task.
    """

    service_name: str = ""
    endpoint: str | None = None              # OTLP endpoint if needed
    mode: Literal["buffer", "collector"] = "buffer"
    receiver: OtelReceiverConfig | None = None
    correlation: OtelCorrelationConfig | None = None
    agent_command: str | list[str] | None = None
    agent_cwd: str | None = None
    agent_env: dict[str, str] = Field(default_factory=dict)
    wait_timeout_s: float = Field(default=120.0, gt=0)
    poll_interval_s: float = Field(default=0.25, gt=0)
    options: dict[str, Any] = Field(default_factory=dict)



class HttpConfig(_StrictModel):
    """Config for an ``http`` type AgentHarness (Agent-as-a-Service)."""

    endpoint: str
    method: str = "POST"
    timeout_s: float = Field(default=60.0, gt=0)
    headers: dict[str, str] = Field(default_factory=dict)
    request_template: str | None = None
    request_path: str | None = None
    response_path: str = "$"
    usage_path: str | None = None
    trace_path: str | None = None
    trace_mapping: dict[str, Any] | None = None
    options: dict[str, Any] = Field(default_factory=dict)


class AgentHarnessConfig(_StrictModel):
    """Description of the Agent harness under test.

    ``type`` selects the access pattern.  Exactly one of ``otel`` / ``http``
    must be supplied matching that type.
    """

    type: Literal["otel", "http"]
    name: str | None = None
    otel: OtelConfig | None = None
    http: HttpConfig | None = None
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _exactly_one_access_pattern(self) -> AgentHarnessConfig:
        if self.type == "otel" and self.otel is None:
            # Allow options-only for programmatic use; YAML users must set otel:
            pass
        if self.type == "http" and self.http is None:
            raise ValueError("agent harness type=http requires http config")
        return self

    def effective_options(self) -> dict[str, Any]:
        """Flatten the sub-config into a single ``options`` dict consumed by AgentHarnesses."""
        opts: dict[str, Any] = dict(self.options)
        if self.type == "otel" and self.otel is not None:
            opts.update(self.otel.model_dump(exclude_none=True))
        if self.type == "http" and self.http is not None:
            opts.update(self.http.model_dump(exclude_none=True))
        return opts


# The article-aligned Grader set.  No aliases and no legacy types.
GRADER_TYPES = {
    "tool_calls",
    "state_check",
    "llm_rubric",
    "transcript",
    "deterministic_tests",
}

# Grader-type-specific configuration fields.  Everything else is rejected,
# including the legacy ``params`` / ``threshold`` / ``assertion_mode`` /
# boolean ``required`` / structured ``assertions`` fields.
_TYPE_SPECIFIC_FIELDS: dict[str, set[str]] = {
    "tool_calls": {"required"},
    "state_check": {"expect"},
    "llm_rubric": {"rubric", "assertions", "model", "endpoint", "api_key"},
    "transcript": {"max_turns"},
    "deterministic_tests": {"required"},
}

_ALL_TYPE_FIELDS = {"required", "expect", "rubric", "assertions", "model", "endpoint", "api_key", "max_turns"}


class GraderConfig(_StrictModel):
    """One inline Grader configuration owned by a Task.

    Common fields are ``type`` (required), optional ``name`` (defaults to
    ``type``) and optional ``weight`` (default 1.0).  Each Grader type exposes
    its own typed configuration below; unknown types and legacy fields are
    rejected.
    """

    type: str
    name: str | None = None
    weight: float = Field(default=1.0, gt=0)

    # tool_calls / deterministic_tests
    required: list[Any] | None = None
    # state_check
    expect: dict[str, Any] | None = None
    # llm_rubric
    rubric: str | None = None
    assertions: list[str] | None = None
    model: str | None = None
    endpoint: str | None = None
    api_key: str | None = None
    # transcript
    max_turns: int | None = None

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        key = str(value).strip()
        if key not in GRADER_TYPES:
            available = ", ".join(sorted(GRADER_TYPES))
            raise ValueError(f"unknown grader type {value!r}; available: {available}")
        return key

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("grader name must not be empty")
        return value.strip() if value is not None else None

    @field_validator("max_turns", mode="before")
    @classmethod
    def _max_turns_not_bool(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("max_turns must be a non-negative integer")  # noqa: TRY004
        return value

    @model_validator(mode="after")
    def _validate_type_specific(self) -> GraderConfig:
        allowed = _TYPE_SPECIFIC_FIELDS[self.type]
        foreign = sorted(
            field
            for field in _ALL_TYPE_FIELDS - allowed
            if getattr(self, field) is not None
        )
        if foreign:
            raise ValueError(
                f"grader type {self.type!r} does not accept field(s): "
                f"{', '.join(foreign)}"
            )

        if self.type == "tool_calls":
            self._validate_tool_calls()
        elif self.type == "state_check":
            if not isinstance(self.expect, dict) or not self.expect:
                raise ValueError("state_check grader requires a non-empty expect mapping")
        elif self.type == "llm_rubric":
            self._validate_llm_rubric()
        elif self.type == "transcript":
            if self.max_turns is None:
                raise ValueError("transcript grader requires max_turns")
            if isinstance(self.max_turns, bool) or self.max_turns < 0:
                raise ValueError("transcript grader max_turns must be a non-negative integer")
        elif self.type == "deterministic_tests":
            self._validate_deterministic_tests()
        return self

    def _validate_tool_calls(self) -> None:
        required = self.required
        if not isinstance(required, list) or not required:
            raise ValueError("tool_calls grader requires a non-empty required list")
        for index, item in enumerate(required):
            if not isinstance(item, dict):
                raise ValueError(  # noqa: TRY004
                    f"tool_calls grader required[{index}] must be an object "
                    "with tool and optional params"
                )
            tool = item.get("tool")
            if not isinstance(tool, str) or not tool.strip():
                raise ValueError(
                    f"tool_calls grader required[{index}].tool must be a "
                    "non-empty string"
                )
            unknown = set(item) - {"tool", "params"}
            if unknown:
                raise ValueError(
                    f"tool_calls grader required[{index}] has unknown field(s): "
                    f"{', '.join(sorted(unknown))}"
                )
            if "params" in item and item["params"] is not None and not isinstance(
                item["params"], dict
            ):
                raise ValueError(
                    f"tool_calls grader required[{index}].params must be an object"
                )

    def _validate_llm_rubric(self) -> None:
        if not isinstance(self.rubric, str) or not self.rubric.strip():
            raise ValueError("llm_rubric grader requires a non-empty rubric")
        assertions = self.assertions
        if not isinstance(assertions, list) or not assertions:
            raise ValueError(
                "llm_rubric grader requires a non-empty assertions list"
            )
        for index, criterion in enumerate(assertions):
            if not isinstance(criterion, str) or not criterion.strip():
                raise ValueError(
                    f"llm_rubric grader assertions[{index}] must be a "
                    "non-empty string"
                )

    def _validate_deterministic_tests(self) -> None:
        required = self.required
        if not isinstance(required, list) or not required:
            raise ValueError(
                "deterministic_tests grader requires a non-empty required list"
            )
        cleaned: list[str] = []
        for index, item in enumerate(required):
            if not isinstance(item, str) or not item.strip():
                raise ValueError(
                    f"deterministic_tests grader required[{index}] must be a "
                    "non-empty string"
                )
            cleaned.append(item.strip())
        if len(set(cleaned)) != len(cleaned):
            raise ValueError(
                "deterministic_tests grader required entries must be unique"
            )

    def effective_name(self) -> str:
        return self.name or self.type


def coerce_grader_config(value: Any) -> GraderConfig:
    """Return ``value`` as a :class:`GraderConfig`, validating plain mappings.

    ``Task.graders`` is stored loosely, so graders that round-trip through the
    persistence layer may arrive as dicts rather than model instances.
    """
    if isinstance(value, GraderConfig):
        return value
    return GraderConfig.model_validate(value)


class ScoringConfig(_StrictModel):
    mode: Literal["binary", "weighted", "hybrid"] = "binary"
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_threshold(self) -> ScoringConfig:
        if self.mode in {"weighted", "hybrid"} and self.threshold is None:
            raise ValueError(
                "scoring.threshold is required when scoring.mode is weighted or hybrid"
            )
        if self.mode == "binary" and self.threshold is not None:
            raise ValueError("scoring.threshold is not used with binary mode")
        return self


class AlertingConfig(_StrictModel):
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


class EnvironmentConfig(_StrictModel):
    type: str = "noop"
    options: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def _type_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("environment.type must not be empty")
        return value.strip()


class TrialsConfig(_StrictModel):
    """Suite-level Trial count and the single pass@k / pass^k reporting k."""

    passK: int = Field(default=1, ge=1)

    @field_validator("passK", mode="before")
    @classmethod
    def _reject_bool(cls, value: Any) -> Any:
        if isinstance(value, bool):
            # Pydantic turns this into a ValidationError; ValueError is the
            # correct signal for a validator (not TypeError).
            raise ValueError("trials.passK must be an integer >= 1")  # noqa: TRY004
        return value


class EvaluationSuiteConfig(_StrictModel):
    """A complete, reproducible evaluation suite."""

    name: str
    description: str = ""
    version: str
    kind: SuiteKind = "capability"
    tasks: list[TasksConfig] = Field(min_length=1)
    agent_harness: AgentHarnessConfig
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    retries: RetryConfig = Field(default_factory=RetryConfig)
    concurrency: ConcurrencyConfig = Field(default_factory=ConcurrencyConfig)
    alerting: AlertingConfig = Field(default_factory=AlertingConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    trials: TrialsConfig = Field(default_factory=TrialsConfig)
    environment: EnvironmentConfig = Field(default_factory=EnvironmentConfig)
    output_dir: str = "runs"
    priority: int = Field(default=5, ge=0, le=100)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("version", mode="before")
    @classmethod
    def _version_must_be_non_empty_string(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("version must be a non-empty string")
        return value.strip()
