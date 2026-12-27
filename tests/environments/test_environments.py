"""Environment protocol, registry and lifecycle / Outcome capture."""

from __future__ import annotations

import pytest

from com.ai.eval.agent_harness import AgentHarness, current_trial
from com.ai.eval.config import (
    ConcurrencyConfig,
    EnvironmentConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    RetryConfig,
    ScoringConfig,
    load_suite_config,
)
from com.ai.eval.domain import AgentRunResult, GraderResult, Task, Transcript
from com.ai.eval.environments import (
    Environment,
    NoopEnvironment,
    build_environment,
    current_environment,
    register_environment_type,
)
from com.ai.eval.errors import ConfigError
from com.ai.eval.execution.engine import (
    ExecutionEngine,
    evaluate_metrics,
)
from com.ai.eval.graders import create_graders


def _graders():
    return create_graders(
        [GraderConfig(type="contains", name="answer", params={"expected": "ok"})]
    )


def test_config_default_and_yaml_environment(tmp_path) -> None:
    config = EvaluationSuiteConfig(
        name="env",
        version="1.0.0",
        tasks=[{"path": "data.jsonl"}],
        agent_harness={"type": "otel"},
        graders=[{"type": "contains"}],
    )
    assert isinstance(config.environment, EnvironmentConfig)
    assert config.environment.type == "noop"
    assert config.environment.options == {}

    path = tmp_path / "suite.yaml"
    path.write_text(
        """
name: env
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
graders: [{type: contains}]
environment:
  type: custom-env
  options: {foo: bar}
""",
        encoding="utf-8",
    )
    loaded = load_suite_config(path)
    assert loaded.environment.type == "custom-env"
    assert loaded.environment.options == {"foo": "bar"}


def test_environment_registry_default_and_custom() -> None:
    default = build_environment(EnvironmentConfig())
    assert isinstance(default, NoopEnvironment)
    assert default.type == "noop"

    name = "unit-test-env"
    class UnitEnv(Environment):
        type = name

    register_environment_type(name, lambda cfg: UnitEnv(cfg.options))
    built = build_environment(EnvironmentConfig(type=name, options={"x": 1}))
    assert isinstance(built, UnitEnv)
    assert built.options == {"x": 1}

    with pytest.raises(ConfigError, match="unknown environment"):
        build_environment(EnvironmentConfig(type="does-not-exist"))


class LifecycleHarness(AgentHarness):
    def __init__(self, *, fail: bool = False, fail_trial: int | None = None):
        self.config = None
        self.name = "lifecycle"
        self.fail = fail
        self.fail_trial = fail_trial
        self.events: list[tuple] = []
        self.seen_environment: list[Environment | None] = []

    async def run(self, task: Task) -> AgentRunResult:
        context = current_trial()
        assert context is not None
        self.seen_environment.append(current_environment())
        self.events.append(("run", context.trial_id))
        if self.fail or self.fail_trial == context.trial_index:
            raise RuntimeError("agent exploded")
        return AgentRunResult(
            trial_id=context.trial_id,
            output="ok",
            status="success",
            trace=Transcript(final_answer="ok"),
        )


class LifecycleEnvironment(Environment):
    type = "lifecycle"

    def __init__(self, options=None):
        super().__init__(options)
        self.events: list[tuple] = []
        self.harness: LifecycleHarness | None = None

    async def prepare(self, task: Task) -> None:
        self.events.append(("prepare", task.id))

    async def reset(self, task: Task, trial_index: int) -> None:
        self.events.append(("reset", task.id, trial_index))

    async def observe_outcome(self, task: Task) -> dict:
        context = current_trial()
        index = context.trial_index if context is not None else None
        self.events.append(("observe", task.id, index))
        if self.harness is not None:
            self.harness.events.append(("observe", context.trial_id if context else None))
        return {"task_id": task.id, "trial_index": index}

    async def cleanup(self, task: Task) -> None:
        self.events.append(("cleanup", task.id))


def _engine(harness, environment, *, trials: int = 1):
    return ExecutionEngine(
        harness,
        _graders(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        scoring=ScoringConfig(),
        trials=trials,
        environment=environment,
    )


async def test_engine_environment_lifecycle_order_and_outcome() -> None:
    harness = LifecycleHarness()
    env = LifecycleEnvironment()
    env.harness = harness
    engine = _engine(harness, env, trials=2)
    results = await engine.run([Task(id="t1", input="q", expected="ok")])

    assert env.events == [
        ("prepare", "t1"),
        ("reset", "t1", 1),
        ("observe", "t1", 1),
        ("reset", "t1", 2),
        ("observe", "t1", 2),
        ("cleanup", "t1"),
    ]
    # Harness sees the Environment handle and runs between reset and observe.
    assert harness.seen_environment == [env, env]
    assert [event[0] for event in harness.events] == ["run", "observe", "run", "observe"]
    assert [result.outcome for result in results] == [
        {"task_id": "t1", "trial_index": 1},
        {"task_id": "t1", "trial_index": 2},
    ]
    assert all(result.passed for result in results)


async def test_failed_trial_still_observes_outcome_and_cleans_up() -> None:
    harness = LifecycleHarness(fail=True)
    env = LifecycleEnvironment()
    env.harness = harness
    results = await _engine(harness, env, trials=2).run(
        [Task(id="t1", input="q", expected="ok")]
    )

    assert env.events == [
        ("prepare", "t1"),
        ("reset", "t1", 1),
        ("observe", "t1", 1),
        ("reset", "t1", 2),
        ("observe", "t1", 2),
        ("cleanup", "t1"),
    ]
    assert all(result.status == "error" for result in results)
    assert all(result.passed is False for result in results)
    assert [result.outcome for result in results] == [
        {"task_id": "t1", "trial_index": 1},
        {"task_id": "t1", "trial_index": 2},
    ]


async def test_noop_environment_is_default_and_does_not_change_behavior() -> None:
    harness = LifecycleHarness()
    engine = ExecutionEngine(
        harness,
        _graders(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        scoring=ScoringConfig(),
        trials=1,
    )
    results = await engine.run([Task(id="t1", input="q", expected="ok")])
    assert results[0].passed is True
    assert results[0].outcome == {}
    assert harness.seen_environment and isinstance(harness.seen_environment[0], NoopEnvironment)


async def test_outcome_is_exposed_to_grader_context() -> None:
    from com.ai.eval.graders.base import BaseGrader, EvalContext

    class OutcomeProbeGrader(BaseGrader):
        type = "outcome_probe"

        async def evaluate(self, context: EvalContext) -> GraderResult:
            value = context.outcome.get("answer")
            return self.result(
                1.0 if value == 42 else 0.0,
                f"outcome answer={value}",
                passed=value == 42,
            )

    grader = OutcomeProbeGrader(GraderConfig(type="outcome_probe"))
    result = AgentRunResult(trial_id="t1#trial-1", output="ok", status="success")
    metrics = await evaluate_metrics(
        Task(id="t1", input="q"),
        result,
        [grader],
        outcome={"answer": 42},
    )
    assert metrics[0].passed is True
    assert metrics[0].reason == "outcome answer=42"
