"""Contract implemented by every Agent access pattern."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..config import AgentHarnessConfig
from ..domain import AgentRunResult, Task


class AgentHarness(ABC):
    """Interface for any way to run an external Agent and collect its trace.

    Concrete subclass:
      * :class:`OtelAgentHarness`  — receive OpenTelemetry spans from the Agent process
      * :class:`HttpAgentHarness`  — call the Agent over HTTP and parse the response
    """

    kind = "base"

    def __init__(self, config: AgentHarnessConfig) -> None:
        self.config = config
        self.name = config.name or config.type

    def attach_store(self, store: Any) -> None:
        """Optionally receive the platform store (collector targets use it)."""

    @abstractmethod
    async def run(self, task: Task) -> AgentRunResult:
        """Run one Task and return output + full transcript.

        Implementations should prefer returning a ``AgentRunResult`` with
        ``status='error'`` over raising, so the trace is preserved and the
        execution engine can apply retry policy.
        """


# Temporary compatibility alias (removed in the contract ticket).
BaseTarget = AgentHarness
