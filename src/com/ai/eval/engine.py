"""Execution engine: scheduling, retries, budgets, tracing and evaluation."""

from __future__ import annotations

import asyncio
import time
from typing import Callable

from .config import BudgetConfig, ConcurrencyConfig, RetryConfig
from .evaluators.base import BaseEvaluator, EvalContext
from .models import (
    EvalSample,
    MetricResult,
    SampleResult,
    TargetResult,
    TargetTrace,
)
from .scheduling import split_samples
from .targets.base import BaseTarget

ProgressCallback = Callable[[int, int, SampleResult], None]


class BudgetTracker:
    """Tracks token/cost/wall-clock budgets for one run."""

    def __init__(self, budget: BudgetConfig, started_at: float | None = None) -> None:
        self.budget = budget
        self.started_at = started_at if started_at is not None else time.monotonic()
        self.tokens_used = 0
        self.cost_used = 0.0

    def exhausted_reason(self) -> str | None:
        if self.budget.max_seconds is not None:
            elapsed = time.monotonic() - self.started_at
            if elapsed >= self.budget.max_seconds:
                return (
                    f"wall-clock budget exhausted: {elapsed:.2f}s >= "
                    f"{self.budget.max_seconds:.2f}s"
                )
        if self.budget.max_tokens is not None and self.tokens_used >= self.budget.max_tokens:
            return (
                f"token budget exhausted: {self.tokens_used} >= {self.budget.max_tokens}"
            )
        if self.budget.max_cost_usd is not None and self.cost_used >= self.budget.max_cost_usd:
            return (
                f"cost budget exhausted: ${self.cost_used:.6f} >= "
                f"${self.budget.max_cost_usd:.6f}"
            )
        return None

    def record(self, result: TargetResult) -> None:
        self.tokens_used += result.total_tokens
        self.cost_used += result.cost_usd


class ExecutionEngine:
    """Runs one task: shard -> bounded concurrency -> retry -> evaluate."""

    def __init__(
        self,
        target: BaseTarget,
        evaluators: list[BaseEvaluator],
        *,
        budget: BudgetConfig | None = None,
        retries: RetryConfig | None = None,
        concurrency: ConcurrencyConfig | None = None,
        progress: ProgressCallback | None = None,
    ) -> None:
        self.target = target
        self.evaluators = evaluators
        self.budget_config = budget or BudgetConfig()
        self.retry_config = retries or RetryConfig()
        self.concurrency = concurrency or ConcurrencyConfig()
        self.progress = progress

    async def run(self, samples: list[EvalSample]) -> list[SampleResult]:
        if not samples:
            return []
        budget = BudgetTracker(self.budget_config)
        semaphore = asyncio.Semaphore(self.concurrency.max_concurrency)
        shards = split_samples(samples, self.concurrency.shards)
        total = len(samples)
        completed = 0

        async def process(sample: EvalSample) -> SampleResult:
            nonlocal completed
            async with semaphore:
                reason = budget.exhausted_reason()
                if reason is not None:
                    result = self._skipped(sample, reason)
                else:
                    result = await self._run_sample(sample, budget)
            completed += 1
            if self.progress is not None:
                try:
                    self.progress(completed, total, result)
                except Exception:  # noqa: BLE001 - progress must never break a run
                    pass
            return result

        async def run_shard(shard: list[EvalSample]) -> list[SampleResult]:
            results = []
            for sample in shard:
                results.append(await process(sample))
            return results

        shard_results = await asyncio.gather(*(run_shard(shard) for shard in shards))
        flattened = [item for shard in shard_results for item in shard]
        by_id = {item.sample.id: item for item in flattened}
        return [by_id[sample.id] for sample in samples]

    async def _run_sample(self, sample: EvalSample, budget: BudgetTracker) -> SampleResult:
        attempts = 0
        last_result: TargetResult | None = None
        prompt_tokens = completion_tokens = total_tokens = 0
        cost = 0.0

        for attempt in range(1, self.retry_config.max_attempts + 1):
            attempts = attempt
            if attempt > 1 and budget.exhausted_reason() is not None:
                break
            try:
                result = await asyncio.wait_for(
                    self.target.run(sample),
                    timeout=self.budget_config.per_sample_timeout_s,
                )
            except asyncio.TimeoutError:
                result = TargetResult(
                    sample_id=sample.id,
                    status="timeout",
                    error=(
                        "sample timed out after "
                        f"{self.budget_config.per_sample_timeout_s:.1f}s"
                    ),
                    trace=TargetTrace(),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - recorded as a failed attempt
                result = TargetResult(
                    sample_id=sample.id,
                    status="error",
                    error=f"{type(exc).__name__}: {exc}",
                    trace=TargetTrace(),
                )

            budget.record(result)
            prompt_tokens += result.prompt_tokens
            completion_tokens += result.completion_tokens
            total_tokens += result.total_tokens
            cost += result.cost_usd
            last_result = result

            if result.status == "success":
                break
            if result.status not in self.retry_config.retry_on:
                break
            if attempt < self.retry_config.max_attempts:
                delay = self.retry_config.initial_backoff_s * (
                    self.retry_config.backoff_multiplier ** (attempt - 1)
                )
                if delay > 0:
                    await asyncio.sleep(delay)

        assert last_result is not None
        last_result.attempts = attempts
        last_result.prompt_tokens = prompt_tokens
        last_result.completion_tokens = completion_tokens
        last_result.total_tokens = total_tokens
        last_result.cost_usd = cost

        if last_result.status != "success":
            return SampleResult(
                sample=sample,
                target=last_result,
                metrics=[],
                passed=False,
            )

        metrics = await self._evaluate(sample, last_result)
        required = [
            metric
            for metric, evaluator in zip(metrics, self.evaluators)
            if evaluator.required
        ]
        passed = all(metric.passed for metric in required)
        return SampleResult(
            sample=sample,
            target=last_result,
            metrics=metrics,
            passed=passed,
        )

    async def _evaluate(self, sample: EvalSample, result: TargetResult) -> list[MetricResult]:
        async def safe_evaluate(evaluator: BaseEvaluator) -> MetricResult:
            context = EvalContext(sample=sample, result=result, config=evaluator.config)
            try:
                return await evaluator.evaluate(context)
            except Exception as exc:  # noqa: BLE001 - isolate evaluator failures
                return MetricResult(
                    evaluator=evaluator.config.type,
                    metric=evaluator.metric,
                    score=0.0,
                    passed=False,
                    reason=f"evaluator error: {type(exc).__name__}: {exc}",
                    details={"error": str(exc)},
                )

        return list(
            await asyncio.gather(*(safe_evaluate(evaluator) for evaluator in self.evaluators))
        )

    @staticmethod
    def _skipped(sample: EvalSample, reason: str) -> SampleResult:
        trace = TargetTrace()
        trace.add_step("error", name="budget", error=reason)
        return SampleResult(
            sample=sample,
            target=TargetResult(
                sample_id=sample.id,
                status="skipped",
                error=reason,
                trace=trace,
            ),
            metrics=[],
            passed=False,
        )
