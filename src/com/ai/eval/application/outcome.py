"""Result object returned by a platform run."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..domain import EvaluationRun, TrialResult


@dataclass
class RunOutcome:
    run: EvaluationRun
    trials: list[TrialResult]
    artifacts: dict[str, str] = field(default_factory=dict)

    @property
    def samples(self) -> list[TrialResult]:
        """Temporary compatibility alias for ``trials``."""
        return self.trials

    @property
    def alerts(self):
        return self.run.summary.alerts if self.run.summary else []
