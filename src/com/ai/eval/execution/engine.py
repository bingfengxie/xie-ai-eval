"""Execution engine: Task × Trial scheduling, retries, budgets, tracing and grading."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from ..agent_harness.base import AgentHarness, TrialContext, bind_trial, reset_trial
from ..config import BudgetConfig, ConcurrencyConfig, RetryConfig, ScoringConfig
from ..domain import (
    AgentRunResult,
    AssertionResult,
    GraderResult,
    Task,
    Transcript,
    TrialResult,
    make_trial_id,
)
from ..environments import (
    Environment,
    NoopEnvironment,
    bind_environment,
    reset_environment,
)
from ..errors import ConfigError
from ..graders.base import BaseGrader, EvalContext
from ..graders.resolution import graders_for_task
from ..graders.scoring import compute_task_score
from ..logging_setup import reset_run_id, reset_trace_id, set_run_id, set_trace_id
from .budget import BudgetTracker
from .scheduler import split_tasks

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, TrialResult], None]


class ExecutionEngine:
    """Runs Tasks × Trials: shard -> bounded concurrency -> retry -> grade."""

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
        trials: int = 1,
        environment: Environment | None = None,
    ) -> None:
        if trials < 1:
            raise ConfigError("trials must be >= 1")
        self.agent_harness = agent_harness
        self.graders = graders
        self.budget_config = budget or BudgetConfig()
        self.retry_config = retries or RetryConfig()
        self.concurrency = concurrency or ConcurrencyConfig()
        self.progress = progress
        self.scoring = scoring or ScoringConfig()
        self.trials = int(trials)
        self.environment = environment or NoopEnvironment()
        self.run_id = ""

    def _graders_for_task(self, task: Task) -> list[BaseGrader]:
        return graders_for_task(self.graders, task)

    def _trials_for_task(self, task: Task) -> int:
        raw = task.metadata.get("trials")
        if raw is None:
            return self.trials
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
            raise ConfigError(f"task metadata.trials must be an integer >= 1, got {raw!r}")
        return raw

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
        trials_by_task = {task.id: self._trials_for_task(task) for task in tasks}
        shards = split_tasks(tasks, self.concurrency.shards)
        total = sum(trials_by_task.values())
        completed = 0

        async def process_trial(
            task: Task, trial_index: int, task_graders: list[BaseGrader]
        ) -> TrialResult:
            nonlocal completed
            trace_token = set_trace_id(None)
            try:
                async with semaphore:
                    reason = budget.exhausted_reason()
                    if reason is not None:
                        result = self._skipped(task, trial_index, reason)
                    else:
                        result = await self._run_trial(
                            task, trial_index, budget, task_graders
                        )
                completed += 1
                logger.info(
                    "trial processed run_id=%s task_id=%s trial_index=%d "
                    "trial_id=%s status=%s passed=%s attempts=%d metrics=%s "
                    "latency_ms=%.1f tokens=%d cost_usd=%.6f error=%s",
                    self.run_id,
                    task.id,
                    trial_index,
                    result.trial_id,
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

        async def process_task(task: Task) -> list[TrialResult]:
            task_graders = self._graders_for_task(task)
            n = trials_by_task[task.id]
            try:
                try:
                    await self.environment.prepare(task)
                except Exception as exc:
                    logger.exception(
                        "environment prepare failed run_id=%s task_id=%s",
                        self.run_id,
                        task.id,
                    )
                    return [
                        self._environment_error(
                            task,
                            index,
                            f"environment prepare failed: {type(exc).__name__}: {exc}",
                        )
                        for index in range(1, n + 1)
                    ]
                if self.concurrency.parallel_trials and n > 1:
                    return list(
                        await asyncio.gather(
                            *(
                                process_trial(task, index, task_graders)
                                for index in range(1, n + 1)
                            )
                        )
                    )
                results: list[TrialResult] = []
                for index in range(1, n + 1):
                    results.append(await process_trial(task, index, task_graders))
                return results
            finally:
                try:
                    await self.environment.cleanup(task)
                except Exception:
                    logger.exception(
                        "environment cleanup failed run_id=%s task_id=%s",
                        self.run_id,
                        task.id,
                    )

        async def run_shard(shard: list[Task]) -> list[TrialResult]:
            results: list[TrialResult] = []
            for task in shard:
                results.extend(await process_task(task))
            return results

        shard_results = await asyncio.gather(*(run_shard(shard) for shard in shards))
        flattened = [item for shard in shard_results for item in shard]
        by_key = {(item.task_id, item.trial_index): item for item in flattened}
        return [
            by_key[(task.id, index)]
            for task in tasks
            for index in range(1, trials_by_task[task.id] + 1)
        ]

    async def _run_trial(
        self,
        task: Task,
        trial_index: int,
        budget: BudgetTracker,
        task_graders: list[BaseGrader],
    ) -> TrialResult:
        trial_id = make_trial_id(task.id, trial_index)
        trial_context = TrialContext(
            task_id=task.id,
            trial_index=trial_index,
            trial_id=trial_id,
        )
        context_token = bind_trial(trial_context)
        environment_token = bind_environment(self.environment)
        try:
            try:
                await self.environment.reset(task, trial_index)
            except Exception as exc:
                logger.exception(
                    "environment reset failed run_id=%s trial_id=%s",
                    self.run_id,
                    trial_id,
                )
                outcome = await self._observe_outcome(task)
                return self._environment_error(
                    task,
                    trial_index,
                    f"environment reset failed: {type(exc).__name__}: {exc}",
                    outcome=outcome,
                    context=trial_context,
                )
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
                        "trial execution timed out run_id=%s trial_id=%s timeout_s=%.1f",
                        self.run_id,
                        trial_id,
                        self.budget_config.per_trial_timeout_s,
                    )
                    result = AgentRunResult(
                        trial_id=trial_id,
                        status="timeout",
                        error=(
                            "trial timed out after "
                            f"{self.budget_config.per_trial_timeout_s:.1f}s"
                        ),
                        trace=Transcript(),
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception(
                        "agent harness raised run_id=%s trial_id=%s attempt=%d",
                        self.run_id,
                        trial_id,
                        attempt,
                    )
                    result = AgentRunResult(
                        trial_id=trial_id,
                        status="error",
                        error=f"{type(exc).__name__}: {exc}",
                        trace=Transcript(),
                    )
                result.trial_id = trial_id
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
                        "trial attempt failed, retrying run_id=%s trial_id=%s "
                        "attempt=%d/%d status=%s error=%s backoff_s=%.3f",
                        self.run_id,
                        trial_id,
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
            outcome = await self._observe_outcome(task)

            if last_result.status in {"hitl_pending", "hitl_expired"}:
                return self._make_trial_result(
                    task, trial_context, last_result, [], False, 0.0, outcome
                )

            if last_result.status not in {"success", "hitl_cancelled"}:
                return self._make_trial_result(
                    task, trial_context, last_result, [], False, 0.0, outcome
                )

            metrics = await evaluate_metrics(
                task, last_result, task_graders, outcome=outcome
            )
            passed, score = compute_task_score(
                metrics,
                [grader.config for grader in task_graders],
                self.scoring,
            )
            return self._make_trial_result(
                task, trial_context, last_result, metrics, passed, score, outcome
            )
        finally:
            reset_environment(environment_token)
            reset_trial(context_token)

    async def _observe_outcome(self, task: Task) -> dict[str, Any]:
        try:
            outcome = await self.environment.observe_outcome(task)
            # Outcome is persisted as JSON in TrialResult; reject values that
            # cannot round-trip through the storage layer.
            json.dumps(outcome, ensure_ascii=False)
            return outcome
        except Exception:
            logger.exception(
                "environment observe_outcome failed run_id=%s task_id=%s",
                self.run_id,
                task.id,
            )
            return {}

    @staticmethod
    def _make_trial_result(
        task: Task,
        context: TrialContext,
        agent_run: AgentRunResult,
        metrics: list[GraderResult],
        passed: bool,
        score: float,
        outcome: dict[str, Any],
    ) -> TrialResult:
        return TrialResult(
            task=task,
            task_id=context.task_id,
            trial_index=context.trial_index,
            trial_id=context.trial_id,
            agent_harness=agent_run,
            metrics=metrics,
            passed=passed,
            score=score,
            outcome=outcome,
        )

    @classmethod
    def _environment_error(
        cls,
        task: Task,
        trial_index: int,
        message: str,
        *,
        outcome: dict[str, Any] | None = None,
        context: TrialContext | None = None,
    ) -> TrialResult:
        context = context or TrialContext(
            task_id=task.id,
            trial_index=trial_index,
            trial_id=make_trial_id(task.id, trial_index),
        )
        return cls._make_trial_result(
            task,
            context,
            AgentRunResult(
                trial_id=context.trial_id,
                status="error",
                error=message,
                trace=Transcript(),
            ),
            [],
            False,
            0.0,
            outcome or {},
        )

    @staticmethod
    def _skipped(task: Task, trial_index: int, reason: str) -> TrialResult:
        trace = Transcript()
        trace.add_step("error", name="budget", error=reason)
        return TrialResult(
            task=task,
            task_id=task.id,
            trial_index=trial_index,
            trial_id=make_trial_id(task.id, trial_index),
            agent_harness=AgentRunResult(
                trial_id=make_trial_id(task.id, trial_index),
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
    *,
    outcome: dict[str, Any] | None = None,
) -> list[GraderResult]:
    """Run all Graders, isolating individual failures.

    Shared by the execution engine and the HITL reconcile command.
    """

    async def safe_evaluate(grader: BaseGrader) -> GraderResult:
        context = EvalContext(
            task=task, result=result, config=grader.config, outcome=outcome or {}
        )
        try:
            return await grader.evaluate(context)
        except Exception as exc:
            logger.exception(
                "grader failed task_id=%s grader=%s metric=%s",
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
