"""Storage contract used by the application layer.

The MVP ships a SQLite implementation, but any backend (PostgreSQL, a remote
API, an in-memory fake) can implement this protocol without touching the
application service.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from ..domain import RunRecord, SampleResult


class RunStore(Protocol):
    def upsert_run(self, run: RunRecord) -> None: ...

    def save_run(self, run: RunRecord, samples: Iterable[SampleResult]) -> None: ...

    def get_run(self, run_id: str) -> RunRecord | None: ...

    def list_runs(self, limit: int = 50) -> list[RunRecord]: ...

    def get_sample_results(self, run_id: str) -> list[SampleResult]: ...

    def delete_run(self, run_id: str) -> bool: ...

    def count_runs(self) -> int: ...

    def close(self) -> None: ...
