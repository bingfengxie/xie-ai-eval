from __future__ import annotations

import asyncio

import pytest

from com.ai.eval.domain import EvalSample
from com.ai.eval.execution.scheduler import (
    PriorityScheduler,
    ScheduledJob,
    run_concurrently,
    split_samples,
)


def _samples(count: int) -> list[EvalSample]:
    return [EvalSample(id=str(index), input=f"q{index}") for index in range(count)]


def test_split_samples_round_robin() -> None:
    shards = split_samples(_samples(5), 3)
    assert [[sample.id for sample in shard] for shard in shards] == [
        ["0", "3"],
        ["1", "4"],
        ["2"],
    ]


def test_split_samples_handles_small_and_empty_inputs() -> None:
    assert split_samples([], 4) == []
    assert len(split_samples(_samples(2), 8)) == 2


def test_split_samples_invalid_shards() -> None:
    with pytest.raises(ValueError):
        split_samples(_samples(2), 0)


async def test_run_concurrently_respects_limit_and_order() -> None:
    state = {"active": 0, "max": 0}

    async def work(value: int) -> int:
        state["active"] += 1
        state["max"] = max(state["max"], state["active"])
        try:
            await asyncio.sleep(0.01)
            return value * 2
        finally:
            state["active"] -= 1

    results = await run_concurrently([work(index) for index in range(6)], limit=2)
    assert results == [0, 2, 4, 6, 8, 10]
    assert state["max"] == 2


async def test_run_concurrently_invalid_limit() -> None:
    with pytest.raises(ValueError):
        await run_concurrently([], 0)


async def test_priority_scheduler_runs_high_priority_first() -> None:
    started: list[str] = []

    def job(name: str, priority: int) -> ScheduledJob:
        async def run() -> str:
            started.append(name)
            await asyncio.sleep(0)
            return name

        return ScheduledJob(key=name, priority=priority, func=run)

    outcomes = await PriorityScheduler(workers=1).run(
        [job("low", 1), job("high", 9), job("medium", 5)]
    )
    assert started == ["high", "medium", "low"]
    assert [outcome.key for outcome in outcomes] == ["high", "medium", "low"]
    assert all(outcome.succeeded for outcome in outcomes)


async def test_priority_scheduler_captures_errors() -> None:
    async def boom() -> None:
        raise RuntimeError("kaboom")

    async def fine() -> str:
        return "ok"

    outcomes = await PriorityScheduler(workers=2).run(
        [
            ScheduledJob(key="bad", priority=1, func=boom),
            ScheduledJob(key="good", priority=2, func=fine),
        ]
    )
    by_key = {outcome.key: outcome for outcome in outcomes}
    assert by_key["bad"].succeeded is False
    assert "kaboom" in (by_key["bad"].error or "")
    assert by_key["good"].result == "ok"


async def test_priority_scheduler_rejects_duplicate_keys() -> None:
    async def noop() -> None:
        return None

    with pytest.raises(ValueError, match="unique"):
        await PriorityScheduler(workers=1).run(
            [
                ScheduledJob(key="same", priority=1, func=noop),
                ScheduledJob(key="same", priority=2, func=noop),
            ]
        )


async def test_priority_scheduler_empty_jobs() -> None:
    assert await PriorityScheduler(workers=2).run([]) == []
