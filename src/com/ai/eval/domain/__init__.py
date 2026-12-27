"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``task``       : Task input
- ``trace``      : Transcript and AgentRunResult (OpenTelemetry-aligned)
- ``evaluation`` : Grader verdicts and TrialResult
- ``run``        : aggregated run summary and persisted EvaluationRun
- ``status``     : lifecycle literals
"""

from .evaluation import AssertionResult, GraderResult, TrialResult, make_trial_id
from .hitl import HitlInfo, HitlState
from .run import Alert, EvaluationRun, MetricSummary, PassMetricSummary, RunSummary
from .status import RunStatus, SuiteKind, TrialStatus
from .task import Task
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
    "PassMetricSummary",
    "RunStatus",
    "RunSummary",
    "SuiteKind",
    "Task",
    "Transcript",
    "TranscriptStep",
    "TrialResult",
    "TrialStatus",
    "make_trial_id",
]
