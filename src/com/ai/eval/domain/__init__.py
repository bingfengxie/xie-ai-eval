"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : Task input
- ``trace``      : Transcript and AgentRunResult (OpenTelemetry-aligned)
- ``evaluation`` : Grader verdicts and TrialResult
- ``run``        : aggregated run summary and persisted EvaluationRun
- ``status``     : lifecycle literals
"""

from .evaluation import AssertionResult, GraderResult, TrialResult, make_trial_id
from .hitl import HitlInfo, HitlState
from .run import Alert, EvaluationRun, MetricSummary, PassMetricSummary, RunSummary
from .sample import Task
from .status import RunStatus, SampleStatus, SuiteKind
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
    "SampleStatus",
    "SuiteKind",
    "Task",
    "Transcript",
    "TranscriptStep",
    "TrialResult",
    "make_trial_id",
]
