from __future__ import annotations

from com.ai.eval.config import (
    BudgetConfig,
    ConcurrencyConfig,
    GraderConfig,
    RetryConfig,
)
from com.ai.eval.domain import Task, GraderResult
from com.ai.eval.graders.base import BaseGrader, EvalContext
from com.ai.eval.graders.rules import ExactMatchGrader
from com.ai.eval.execution.engine import ExecutionEngine
from tests.support import FixedAgentHarness, FlakyAgentHarness


def _samples(count: int, expected: str = "ok") -> list[Task]:
    return [
        Task(id=f"s{index}", input=f"q{index}", expected=expected)
        for index in range(count)
    ]


def _exact_config() -> GraderConfig:
    return GraderConfig(type="exact_match")


class BoomGrader(BaseGrader):
    type = "boom"
    default_threshold = 0.0

    async def evaluate(
        self, context: EvalContext
    ) -> GraderResult:  # pragma: no cover - raises
        raise RuntimeError("grader exploded")


async def test_retry_succeeds_and_aggregates_usage() -> None:
    target = FlakyAgentHarness(fail_times=1, output="ok", tokens=10, cost=0.001)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        retries=RetryConfig(max_attempts=2, initial_backoff_s=0),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    results = await engine.run(_samples(1))
    result = results[0]
    assert result.agent_harness.status == "success"
    assert result.agent_harness.attempts == 2
    assert result.agent_harness.total_tokens == 20
    assert result.agent_harness.cost_usd == 0.002
    assert result.passed is True


async def test_retry_disabled_returns_failure() -> None:
    target = FlakyAgentHarness(fail_times=1, output="ok", tokens=10)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    result = (await engine.run(_samples(1)))[0]
    assert result.agent_harness.status == "error"
    assert result.agent_harness.attempts == 1
    assert result.metrics == []
    assert result.passed is False


async def test_timeout_is_reported() -> None:
    target = FixedAgentHarness(output="ok", delay=0.2)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        budget=BudgetConfig(per_trial_timeout_s=0.01),
        retries=RetryConfig(max_attempts=2, initial_backoff_s=0),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    result = (await engine.run(_samples(1)))[0]
    assert result.agent_harness.status == "timeout"
    assert "timed out" in (result.agent_harness.error or "")
    assert result.agent_harness.attempts == 2
    assert result.passed is False


async def test_token_budget_skips_remaining_samples() -> None:
    target = FixedAgentHarness(output="ok", tokens=10)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        budget=BudgetConfig(max_tokens=10),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    results = await engine.run(_samples(4))
    assert [result.agent_harness.status for result in results] == [
        "success",
        "skipped",
        "skipped",
        "skipped",
    ]
    assert results[1].metrics == []
    assert "token budget" in (results[1].agent_harness.error or "")


async def test_cost_budget_skips_remaining_samples() -> None:
    target = FixedAgentHarness(output="ok", cost=0.5)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        budget=BudgetConfig(max_cost_usd=0.5),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    results = await engine.run(_samples(2))
    assert results[0].agent_harness.status == "success"
    assert results[1].agent_harness.status == "skipped"
    assert "cost budget" in (results[1].agent_harness.error or "")


async def test_zero_wall_clock_budget_skips_all() -> None:
    target = FixedAgentHarness(output="ok")
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        budget=BudgetConfig(max_seconds=0),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=2, max_concurrency=2),
    )
    results = await engine.run(_samples(3))
    assert all(result.agent_harness.status == "skipped" for result in results)


async def test_concurrency_is_bounded_and_order_preserved() -> None:
    tracker: dict = {}
    target = FixedAgentHarness(output="ok", delay=0.02, tracker=tracker)
    engine = ExecutionEngine(
        target,
        [ExactMatchGrader(_exact_config())],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=3, max_concurrency=2),
    )
    results = await engine.run(_samples(6))
    assert tracker["max_active"] == 2
    assert [result.task.id for result in results] == [
        f"s{index}" for index in range(6)
    ]


async def test_evaluator_error_is_isolated() -> None:
    target = FixedAgentHarness(output="ok")
    engine = ExecutionEngine(
        target,
        [BoomGrader(GraderConfig(type="boom"))],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    result = (await engine.run(_samples(1)))[0]
    assert result.agent_harness.status == "success"
    assert result.passed is False
    assert result.metrics[0].passed is False
    assert "grader error" in result.metrics[0].reason


async def test_optional_metric_does_not_fail_sample() -> None:
    target = FixedAgentHarness(output="wrong")
    required = ExactMatchGrader(GraderConfig(type="exact_match", name="required"))
    optional = ExactMatchGrader(
        GraderConfig(type="exact_match", name="optional", required=False)
    )
    engine = ExecutionEngine(
        target,
        [required, optional],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    result = (await engine.run(_samples(1, expected="ok")))[0]
    assert result.metrics[0].passed is False
    assert result.metrics[1].passed is False
    assert result.passed is False

    matching = FixedAgentHarness(output="ok")
    engine = ExecutionEngine(
        matching,
        [required, optional],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    passing = (await engine.run(_samples(1, expected="ok")))[0]
    assert passing.passed is True


async def test_optional_only_metrics_pass_sample() -> None:
    target = FixedAgentHarness(output="wrong")
    optional = ExactMatchGrader(
        GraderConfig(type="exact_match", name="optional", required=False)
    )
    engine = ExecutionEngine(
        target,
        [optional],
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    result = (await engine.run(_samples(1, expected="ok")))[0]
    assert result.metrics[0].passed is False
    assert result.passed is True


async def test_empty_samples_returns_empty() -> None:
    engine = ExecutionEngine(
        FixedAgentHarness(),
        [ExactMatchGrader(_exact_config())],
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    assert await engine.run([]) == []
