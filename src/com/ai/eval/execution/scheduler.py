"""Task splitting, bounded concurrency and priority scheduling."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from ..domain import Task

T = TypeVar("T")


def split_tasks(tasks: list[Task], shards: int) -> list[list[Task]]:
    """Round-robin split into at most ``shards`` balanced shards.

    Round-robin keeps tasks ordered inside a shard while giving every shard
    a similar amount of work even when the dataset size is not divisible.
    """

    if shards < 1:
        raise ValueError("shards must be >= 1")
    if not tasks:
        return []
    shard_count = min(shards, len(tasks))
    return [tasks[index::shard_count] for index in range(shard_count)]


async def run_concurrently(awaitables: Iterable[Awaitable[T]], limit: int) -> list[T]:
    """Await all awaitables with a global concurrency ceiling.

    Results preserve input order.  Exceptions propagate after all tasks finish,
    matching ``asyncio.gather`` semantics without ``return_exceptions``.
    """

    if limit < 1:
        raise ValueError("limit must be >= 1")
    semaphore = asyncio.Semaphore(limit)
    items = list(awaitables)

    async def guard(awaitable: Awaitable[T]) -> T:
        async with semaphore:
            return await awaitable

    return list(await asyncio.gather(*(guard(item) for item in items)))


@dataclass
class ScheduledJob:
    key: str
    func: Callable[[], Awaitable[Any]]
    priority: int = 5
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class JobOutcome:
    key: str
    priority: int
    result: Any = None
    error: str | None = None
    started_at: float = 0.0
    finished_at: float = 0.0

    @property
    def succeeded(self) -> bool:
        return self.error is None


class PriorityScheduler:
    """A small in-process priority queue with a fixed worker pool.

    Higher ``priority`` values run first; equal priorities run FIFO.  This is
    the seam where a production deployment would swap in Celery/RQ/Kafka.
    """

    def __init__(self, workers: int = 1) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.workers = workers

    async def run(self, jobs: list[ScheduledJob]) -> list[JobOutcome]:
        if not jobs:
            return []
        keys = [job.key for job in jobs]
        if len(set(keys)) != len(keys):
            raise ValueError("job keys must be unique")

        queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        for sequence, job in enumerate(jobs):
            queue.put_nowait((-job.priority, sequence, job))
        for _ in range(self.workers):
            queue.put_nowait((10_000, 0, None))  # sentinel, runs last

        outcomes: dict[str, JobOutcome] = {}
        start_order: list[str] = []

        async def worker() -> None:
            while True:
                _, _, job = await queue.get()
                try:
                    if job is None:
                        return
                    outcome = JobOutcome(
                        key=job.key,
                        priority=job.priority,
                        started_at=time.time(),
                    )
                    start_order.append(job.key)
                    try:
                        outcome.result = await job.func()
                    except Exception as exc:  # noqa: BLE001 - reported per job
                        outcome.error = f"{type(exc).__name__}: {exc}"
                    outcome.finished_at = time.time()
                    outcomes[job.key] = outcome
                finally:
                    queue.task_done()

        await asyncio.gather(*(worker() for _ in range(self.workers)))
        return [outcomes[key] for key in start_order]

# Temporary compatibility alias (removed in the contract ticket).
split_samples = split_tasks
