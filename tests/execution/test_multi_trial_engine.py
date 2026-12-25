"""ExecutionEngine Multi-Trial behavior."""

from __future__ import annotations

import asyncio

import pytest

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.config import (
    ConcurrencyConfig,
    GraderConfig,
    RetryConfig,
    ScoringConfig,
)
from com.ai.eval.domain import AgentRunResult, Task, Transcript
from com.ai.eval.errors import ConfigError
from com.ai.eval.execution.engine import ExecutionEngine
from com.ai.eval.graders import create_graders
from tests.support import FixedAgentHarness, FlakyAgentHarness


class ScriptedHarness(AgentHarness):
    def __init__(self, outputs: list[str], delay: float = 0.0):
        self.config = None
        self.name = "scripted"
        self.outputs = list(outputs)
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []

    async def run(self, task: Task) -> AgentRunResult:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.calls.append(task.id)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            output = self.outputs.pop(0) if self.outputs else "ok"
            return AgentRunResult(
                trial_id=task.id,
                output=output,
                status="success",
                trace=Transcript(final_answer=output),
            )
        finally:
            self.active -= 1


def _graders() -> list:
    return create_graders(
        [GraderConfig(type="contains", name="answer", params={"expected": "ok"})]
    )


def _engine(harness, *, trials: int = 1, parallel_trials: bool = False, max_concurrency: int = 4):
    return ExecutionEngine(
        harness,
        _graders(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(
            shards=1,
            max_concurrency=max_concurrency,
            parallel_trials=parallel_trials,
        ),
        scoring=ScoringConfig(),
        trials=trials,
    )


async def test_trials_config_expands_task_and_assigns_identity() -> None:
    harness = ScriptedHarness(["ok", "ok", "ok"])
    engine = _engine(harness, trials=3)
    results = await engine.run([Task(id="t1", input="q", expected="ok")])
    assert len(results) == 3
    assert [r.task_id for r in results] == ["t1", "t1", "t1"]
    assert [r.trial_index for r in results] == [1, 2, 3]
    assert [r.trial_id for r in results] == [
        "t1#trial-1",
        "t1#trial-2",
        "t1#trial-3",
    ]
    assert all(r.passed for r in results)


async def test_task_metadata_trials_override_and_ordering() -> None:
    harness = ScriptedHarness(["ok"] * 4)
    engine = _engine(harness, trials=1)
    tasks = [
        Task(id="t1", input="q", expected="ok", metadata={"trials": 2}),
        Task(id="t2", input="q", expected="ok"),
        Task(id="t3", input="q", expected="ok", metadata={"trials": 1}),
    ]
    results = await engine.run(tasks)
    assert [r.trial_id for r in results] == [
        "t1#trial-1",
        "t1#trial-2",
        "t2#trial-1",
        "t3#trial-1",
    ]


async def test_invalid_task_trials_override_is_rejected() -> None:
    engine = _engine(ScriptedHarness(["ok"]), trials=1)
    with pytest.raises(ConfigError, match="trials"):
        await engine.run(
            [Task(id="t1", input="q", expected="ok", metadata={"trials": 0})]
        )


async def test_trials_serial_by_default_and_parallel_when_configured() -> None:
    serial_harness = ScriptedHarness(["ok", "ok", "ok"], delay=0.03)
    serial = await _engine(serial_harness, trials=3).run(
        [Task(id="t1", input="q", expected="ok")]
    )
    assert len(serial) == 3
    assert serial_harness.max_active == 1

    parallel_harness = ScriptedHarness(["ok", "ok", "ok"], delay=0.03)
    parallel = await _engine(
        parallel_harness, trials=3, parallel_trials=True, max_concurrency=3
    ).run([Task(id="t1", input="q", expected="ok")])
    assert len(parallel) == 3
    assert parallel_harness.max_active > 1


async def test_retry_stays_inside_one_trial() -> None:
    harness = FlakyAgentHarness(fail_times=1, output="ok")
    engine = ExecutionEngine(
        harness,
        _graders(),
        retries=RetryConfig(max_attempts=2, initial_backoff_s=0),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        scoring=ScoringConfig(),
        trials=2,
    )
    results = await engine.run([Task(id="t1", input="q", expected="ok")])
    assert len(results) == 2
    assert [r.trial_id for r in results] == ["t1#trial-1", "t1#trial-2"]
    assert all(r.passed for r in results)
    assert [r.agent_harness.attempts for r in results] == [2, 1]


async def test_progress_callback_reports_trial_identity() -> None:
    events: list[tuple[int, int, str]] = []
    engine = _engine(ScriptedHarness(["ok", "ok"]), trials=2)
    engine.progress = lambda completed, total, result: events.append(
        (completed, total, result.trial_id)
    )
    await engine.run([Task(id="t1", input="q", expected="ok")])
    assert events == [(1, 2, "t1#trial-1"), (2, 2, "t1#trial-2")]


async def test_engine_binds_trial_context_for_each_trial() -> None:
    from com.ai.eval.agent_harness.base import AgentHarness, current_trial
    from com.ai.eval.domain import AgentRunResult, Transcript

    class ContextHarness(AgentHarness):
        def __init__(self):
            self.config = None
            self.name = "context"
            self.seen: list[tuple[int, str]] = []

        async def run(self, task: Task) -> AgentRunResult:
            context = current_trial()
            assert context is not None
            self.seen.append((context.trial_index, context.trial_id))
            return AgentRunResult(
                trial_id=context.trial_id,
                output=context.trial_id,
                status="success",
                trace=Transcript(final_answer=context.trial_id),
            )

    harness = ContextHarness()
    results = await _engine(harness, trials=2).run(
        [Task(id="t1", input="q", expected="t1#trial-1")]
    )
    assert sorted(harness.seen) == [(1, "t1#trial-1"), (2, "t1#trial-2")]
    assert sorted(result.agent_harness.output for result in results) == [
        "t1#trial-1",
        "t1#trial-2",
    ]
    assert [result.agent_harness.trial_id for result in results] == [
        "t1#trial-1",
        "t1#trial-2",
    ]
