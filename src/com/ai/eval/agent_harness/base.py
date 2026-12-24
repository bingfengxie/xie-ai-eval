"""Contract implemented by every Agent access pattern."""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from ..config import AgentHarnessConfig
from ..domain import AgentRunResult, Task, make_trial_id


@dataclass(frozen=True)
class TrialContext:
    task_id: str
    trial_index: int
    trial_id: str


_current_trial: ContextVar[TrialContext | None] = ContextVar(
    "xie_eval_current_trial", default=None
)


def bind_trial(context: TrialContext) -> Token[TrialContext | None]:
    return _current_trial.set(context)


def reset_trial(token: Token[TrialContext | None]) -> None:
    _current_trial.reset(token)


def current_trial() -> TrialContext | None:
    return _current_trial.get()


def current_trial_id(task: Task) -> str:
    context = current_trial()
    if context is not None and context.task_id == task.id:
        return context.trial_id
    return make_trial_id(task.id, 1)


def current_trial_index(task: Task) -> int:
    context = current_trial()
    if context is not None and context.task_id == task.id:
        return context.trial_index
    return 1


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
