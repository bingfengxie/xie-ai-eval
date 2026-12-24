"""Storage contract used by the application layer.

The platform ships a PostgreSQL implementation, but any backend (an in-memory
fake, a remote API, ...) can implement this protocol without touching the
application service.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from ..domain import EvaluationRun, TrialResult


class RunStore(Protocol):
    def upsert_run(self, run: EvaluationRun) -> None: ...

    def save_run(self, run: EvaluationRun, trials: Iterable[TrialResult]) -> None: ...

    def get_run(self, run_id: str) -> EvaluationRun | None: ...

    def list_runs(self, limit: int = 50) -> list[EvaluationRun]: ...

    def get_trial_results(self, run_id: str) -> list[TrialResult]: ...

    def delete_run(self, run_id: str) -> bool: ...

    def count_runs(self) -> int: ...

    def close(self) -> None: ...
