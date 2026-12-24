"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : Task input
- ``trace``      : Transcript and AgentRunResult (OpenTelemetry-aligned)
- ``evaluation`` : Grader verdicts and TrialResult
- ``run``        : aggregated run summary and persisted EvaluationRun
- ``status``     : lifecycle literals
"""

from .evaluation import AssertionResult, GraderResult, TrialResult
from .hitl import HitlInfo, HitlState
from .run import Alert, EvaluationRun, MetricSummary, RunSummary
from .sample import Task
from .status import RunStatus, SampleStatus
from .trace import AgentRunResult, Transcript, TranscriptStep

__all__ = [
    "AgentRunResult",
    "Alert",
    "AssertionResult",
    "EvaluationRun",
    "GraderResult",
    "HitlInfo",
    "HitlState",
    "MetricSummary",
    "RunStatus",
    "RunSummary",
    "SampleStatus",
    "Task",
    "Transcript",
    "TranscriptStep",
    "TrialResult",
]
