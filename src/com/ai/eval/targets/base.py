"""Contract implemented by every Agent access pattern."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..config import TargetConfig
from ..domain import EvalSample, TargetResult


class BaseTarget(ABC):
    """Interface for any way to run an external Agent and collect its trace.

    Concrete subclass:
      * :class:`OtelTarget`  — receive OpenTelemetry spans from the Agent process
      * :class:`HttpTarget`  — call the Agent over HTTP and parse the response
    """

    kind = "base"

    def __init__(self, config: TargetConfig) -> None:
        self.config = config
        self.name = config.name or config.type

    def attach_store(self, store: Any) -> None:
        """Optionally receive the platform store (collector targets use it)."""

    @abstractmethod
    async def run(self, sample: EvalSample) -> TargetResult:
        """Run one sample and return output + full trace.

        Implementations should prefer returning a ``TargetResult`` with
        ``status='error'`` over raising, so the trace is preserved and the
        execution engine can apply retry policy.
        """
