"""Execution engine: scheduling, retries, budgets, tracing and grading."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from ..config import BudgetConfig, ConcurrencyConfig, RetryConfig, ScoringConfig
from ..domain import (
    AgentRunResult,
    AssertionResult,
    GraderResult,
    Task,
    Transcript,
    TrialResult,
)
from ..graders.base import BaseGrader, EvalContext
from ..graders.resolution import graders_for_task
from ..graders.scoring import compute_task_score
from ..logging_setup import reset_run_id, reset_trace_id, set_run_id, set_trace_id
from ..agent_harness.base import AgentHarness
from .budget import BudgetTracker
from .scheduler import split_tasks

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, TrialResult], None]


class ExecutionEngine:
    """Runs one task: shard -> bounded concurrency -> retry -> evaluate."""

    def __init__(
        self,
        agent_harness: AgentHarness,
        graders: list[BaseGrader],
        *,
        budget: BudgetConfig | None = None,
        retries: RetryConfig | None = None,
        concurrency: ConcurrencyConfig | None = None,
        progress: ProgressCallback | None = None,
        scoring: ScoringConfig | None = None,
    ) -> None:
        self.agent_harness = agent_harness
        self.graders = graders
        self.budget_config = budget or BudgetConfig()
        self.retry_config = retries or RetryConfig()
        self.concurrency = concurrency or ConcurrencyConfig()
        self.progress = progress
        self.scoring = scoring or ScoringConfig()
        self.run_id = ""

    def _graders_for_task(self, task: Task) -> list[BaseGrader]:
        return graders_for_task(self.graders, task)

    async def run(self, tasks: list[Task]) -> list[TrialResult]:
        token = set_run_id(self.run_id)
        try:
            return await self._run(tasks)
        finally:
            reset_run_id(token)

    async def _run(self, tasks: list[Task]) -> list[TrialResult]:
        if not tasks:
            return []
        budget = BudgetTracker(self.budget_config)
        semaphore = asyncio.Semaphore(self.concurrency.max_concurrency)
        shards = split_tasks(tasks, self.concurrency.shards)
        total = len(tasks)
        completed = 0

        async def process(task: Task) -> TrialResult:
            nonlocal completed
            # Trace ids belong to one task; clear any id leaked by a
            # previous task before the target correlates a new trace.
            trace_token = set_trace_id(None)
            try:
                async with semaphore:
                    reason = budget.exhausted_reason()
                    if reason is not None:
                        result = self._skipped(task, reason)
                    else:
                        result = await self._run_task(task, budget)
                completed += 1
                logger.info(
                    "trial processed run_id=%s sample_id=%s status=%s passed=%s "
                    "attempts=%d metrics=%s latency_ms=%.1f tokens=%d cost_usd=%.6f "
                    "error=%s",
                    self.run_id,
                    result.task.id,
                    result.agent_harness.status,
                    result.passed,
                    result.agent_harness.attempts,
                    ",".join(
                        f"{metric.metric}={metric.score:.4f}"
                        for metric in result.metrics
                    )
                    or "-",
                    result.agent_harness.latency_ms,
                    result.agent_harness.total_tokens,
                    result.agent_harness.cost_usd,
                    result.agent_harness.error or "-",
                )
                if self.progress is not None:
                    try:
                        self.progress(completed, total, result)
                    except Exception:  # progress must never break a run
                        logger.debug("progress callback failed", exc_info=True)
                return result
            finally:
                reset_trace_id(trace_token)

        async def run_shard(shard: list[Task]) -> list[TrialResult]:
            results = []
            for task in shard:
                results.append(await process(task))
            return results

        shard_results = await asyncio.gather(*(run_shard(shard) for shard in shards))
        flattened = [item for shard in shard_results for item in shard]
        by_id = {item.task.id: item for item in flattened}
        return [by_id[task.id] for task in tasks]

    async def _run_task(
        self, task: Task, budget: BudgetTracker
    ) -> TrialResult:
        task_graders = self._graders_for_task(task)
        attempts = 0
        last_result: AgentRunResult | None = None
        prompt_tokens = completion_tokens = total_tokens = 0
        cost = 0.0

        for attempt in range(1, self.retry_config.max_attempts + 1):
            attempts = attempt
            if attempt > 1 and budget.exhausted_reason() is not None:
                break
            try:
                result = await asyncio.wait_for(
                    self.agent_harness.run(task),
                    timeout=self.budget_config.per_trial_timeout_s,
                )
            except asyncio.TimeoutError:
                logger.error(
                    "task execution timed out run_id=%s sample_id=%s timeout_s=%.1f",
                    self.run_id,
                    task.id,
                    self.budget_config.per_trial_timeout_s,
                )
                result = AgentRunResult(
                    sample_id=task.id,
                    status="timeout",
                    error=(
                        "task timed out after "
                        f"{self.budget_config.per_trial_timeout_s:.1f}s"
                    ),
                    trace=Transcript(),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(
                    "agent harness raised run_id=%s sample_id=%s attempt=%d",
                    self.run_id,
                    task.id,
                    attempt,
                )
                result = AgentRunResult(
                    sample_id=task.id,
                    status="error",
                    error=f"{type(exc).__name__}: {exc}",
                    trace=Transcript(),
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
                    "trial attempt failed, retrying run_id=%s sample_id=%s "
                    "attempt=%d/%d status=%s error=%s backoff_s=%.3f",
                    self.run_id,
                    task.id,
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
            return TrialResult(
                task=task,
                agent_harness=last_result,
                metrics=[],
                passed=False,
            )

        if last_result.status not in {"success", "hitl_cancelled"}:
            return TrialResult(
                task=task,
                agent_harness=last_result,
                metrics=[],
                passed=False,
            )

        metrics = await evaluate_metrics(task, last_result, task_graders)
        passed, score = compute_task_score(
            metrics,
            [grader.config for grader in task_graders],
            self.scoring,
        )
        return TrialResult(
            task=task,
            agent_harness=last_result,
            metrics=metrics,
            passed=passed,
            score=score,
        )

    @staticmethod
    def _skipped(task: Task, reason: str) -> TrialResult:
        trace = Transcript()
        trace.add_step("error", name="budget", error=reason)
        return TrialResult(
            task=task,
            agent_harness=AgentRunResult(
                sample_id=task.id,
                status="skipped",
                error=reason,
                trace=trace,
            ),
            metrics=[],
            passed=False,
        )


async def evaluate_metrics(
    task: Task,
    result: AgentRunResult,
    graders: list[BaseGrader],
) -> list[GraderResult]:
    """Run all Graders, isolating individual failures.

    Shared by the execution engine and the HITL reconcile command.
    """

    async def safe_evaluate(grader: BaseGrader) -> GraderResult:
        context = EvalContext(task=task, result=result, config=grader.config)
        try:
            return await grader.evaluate(context)
        except Exception as exc:
            logger.exception(
                "grader failed sample_id=%s grader=%s metric=%s",
                task.id,
                grader.config.type,
                grader.metric,
            )
            reason = f"grader error: {type(exc).__name__}: {exc}"
            return GraderResult(
                grader=grader.config.type,
                metric=grader.metric,
                score=0.0,
                passed=False,
                reason=reason,
                assertions=[
                    AssertionResult(
                        name="grader_error",
                        passed=False,
                        score=0.0,
                        reason=reason,
                    )
                ],
                details={"error": str(exc)},
            )

    return list(
        await asyncio.gather(*(safe_evaluate(grader) for grader in graders))
    )
