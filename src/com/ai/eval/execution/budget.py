"""Budget tracking for one evaluation run."""

from __future__ import annotations

import time

from ..config import BudgetConfig
from ..domain import AgentRunResult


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
        if (
            self.budget.max_tokens is not None
            and self.tokens_used >= self.budget.max_tokens
        ):
            return f"token budget exhausted: {self.tokens_used} >= {self.budget.max_tokens}"
        if (
            self.budget.max_cost_usd is not None
            and self.cost_used >= self.budget.max_cost_usd
        ):
            return (
                f"cost budget exhausted: ${self.cost_used:.6f} >= "
                f"${self.budget.max_cost_usd:.6f}"
            )
        return None

    def record(self, result: AgentRunResult) -> None:
        self.tokens_used += result.total_tokens
        self.cost_used += result.cost_usd
