"""Execution engine: scheduling, retries, budgets, tracing and evaluation."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ..config import BudgetConfig, ConcurrencyConfig, RetryConfig
from ..domain import (
    EvalSample,
    MetricResult,
    SampleResult,
    TargetResult,
    TargetTrace,
)
from ..evaluators.base import BaseEvaluator, EvalContext
from ..logging_setup import reset_run_id, reset_trace_id, set_run_id, set_trace_id
from ..targets.base import BaseTarget
from .budget import BudgetTracker
from .scheduler import split_samples

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, SampleResult], None]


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
        self.run_id = ""

    async def run(self, samples: list[EvalSample]) -> list[SampleResult]:
        token = set_run_id(self.run_id)
        try:
            return await self._run(samples)
        finally:
            reset_run_id(token)

    async def _run(self, samples: list[EvalSample]) -> list[SampleResult]:
        if not samples:
            return []
        budget = BudgetTracker(self.budget_config)
        semaphore = asyncio.Semaphore(self.concurrency.max_concurrency)
        shards = split_samples(samples, self.concurrency.shards)
        total = len(samples)
        completed = 0

        async def process(sample: EvalSample) -> SampleResult:
            nonlocal completed
            # Trace ids belong to one sample; clear any id leaked by a
            # previous sample before the target correlates a new trace.
            trace_token = set_trace_id(None)
            try:
                async with semaphore:
                    reason = budget.exhausted_reason()
                    if reason is not None:
                        result = self._skipped(sample, reason)
                    else:
                        result = await self._run_sample(sample, budget)
                completed += 1
                logger.info(
                    "sample processed run_id=%s sample_id=%s status=%s passed=%s "
                    "attempts=%d metrics=%s latency_ms=%.1f tokens=%d cost_usd=%.6f "
                    "error=%s",
                    self.run_id,
                    result.sample.id,
                    result.target.status,
                    result.passed,
                    result.target.attempts,
                    ",".join(
                        f"{metric.metric}={metric.score:.4f}"
                        for metric in result.metrics
                    )
                    or "-",
                    result.target.latency_ms,
                    result.target.total_tokens,
                    result.target.cost_usd,
                    result.target.error or "-",
                )
                if self.progress is not None:
                    try:
                        self.progress(completed, total, result)
                    except Exception:  # progress must never break a run
                        logger.debug("progress callback failed", exc_info=True)
                return result
            finally:
                reset_trace_id(trace_token)

        async def run_shard(shard: list[EvalSample]) -> list[SampleResult]:
            results = []
            for sample in shard:
                results.append(await process(sample))
            return results

        shard_results = await asyncio.gather(*(run_shard(shard) for shard in shards))
        flattened = [item for shard in shard_results for item in shard]
        by_id = {item.sample.id: item for item in flattened}
        return [by_id[sample.id] for sample in samples]

    async def _run_sample(
        self, sample: EvalSample, budget: BudgetTracker
    ) -> SampleResult:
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
                logger.error(
                    "sample target timed out run_id=%s sample_id=%s timeout_s=%.1f",
                    self.run_id,
                    sample.id,
                    self.budget_config.per_sample_timeout_s,
                )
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
            except Exception as exc:
                logger.exception(
                    "target raised run_id=%s sample_id=%s attempt=%d",
                    self.run_id,
                    sample.id,
                    attempt,
                )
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
                logger.warning(
                    "sample attempt failed, retrying run_id=%s sample_id=%s "
                    "attempt=%d/%d status=%s error=%s backoff_s=%.3f",
                    self.run_id,
                    sample.id,
                    attempt,
                    self.retry_config.max_attempts,
                    result.status,
                    result.error,
                    delay,
                )
                if delay > 0:
                    await asyncio.sleep(delay)

        assert last_result is not None
        last_result.attempts = attempts
        last_result.prompt_tokens = prompt_tokens
        last_result.completion_tokens = completion_tokens
        last_result.total_tokens = total_tokens
        last_result.cost_usd = cost

        if last_result.status in {"hitl_pending", "hitl_expired"}:
            # Waiting for a human decision (or a resume trace) is not a
            # failure; metrics are evaluated after `xie-eval reconcile`.
            return SampleResult(
                sample=sample,
                target=last_result,
                metrics=[],
                passed=False,
            )

        if last_result.status not in {"success", "hitl_cancelled"}:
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

    async def _evaluate(
        self, sample: EvalSample, result: TargetResult
    ) -> list[MetricResult]:
        return await evaluate_metrics(sample, result, self.evaluators)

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


async def evaluate_metrics(
    sample: EvalSample,
    result: TargetResult,
    evaluators: list[BaseEvaluator],
) -> list[MetricResult]:
    """Run all evaluators, isolating individual failures.

    Shared by the execution engine and the HITL reconcile command.
    """

    async def safe_evaluate(evaluator: BaseEvaluator) -> MetricResult:
        context = EvalContext(sample=sample, result=result, config=evaluator.config)
        try:
            return await evaluator.evaluate(context)
        except Exception as exc:
            logger.exception(
                "evaluator failed sample_id=%s evaluator=%s metric=%s",
                sample.id,
                evaluator.config.type,
                evaluator.metric,
            )
            return MetricResult(
                evaluator=evaluator.config.type,
                metric=evaluator.metric,
                score=0.0,
                passed=False,
                reason=f"evaluator error: {type(exc).__name__}: {exc}",
                details={"error": str(exc)},
            )

    return list(
        await asyncio.gather(*(safe_evaluate(evaluator) for evaluator in evaluators))
    )
