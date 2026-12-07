"""Contract implemented by every system under test."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..config import TargetConfig
from ..domain import EvalSample, TargetResult


class BaseTarget(ABC):
    """Interface implemented by every system under test."""

    kind = "base"

    def __init__(self, config: TargetConfig) -> None:
        self.config = config
        self.name = config.name or config.type

    @abstractmethod
    async def run(self, sample: EvalSample) -> TargetResult:
        """Run one sample and return output + full trace.

        Implementations should prefer returning a ``TargetResult`` with
        ``status='error'`` over raising, so the trace is preserved and the
        execution engine can apply retry policy.
        """
