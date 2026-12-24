"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : Task input
- ``trace``      : Transcript and AgentRunResult (OpenTelemetry-aligned)
- ``evaluation`` : Grader verdicts and TrialResult
- ``run``        : aggregated run summary and persisted EvaluationRun
- ``status``     : lifecycle literals
"""

from .evaluation import GraderResult, MetricResult, SampleResult, TrialResult
from .hitl import HitlInfo, HitlState
from .run import Alert, EvaluationRun, MetricSummary, RunRecord, RunSummary
from .sample import EvalSample, Task
from .status import RunStatus, SampleStatus
from .trace import (
    AgentRunResult,
    TargetResult,
    TargetTrace,
    TraceStep,
    Transcript,
    TranscriptStep,
)

__all__ = [
    "AgentRunResult",
    "Alert",
    "EvalSample",
    "EvaluationRun",
    "GraderResult",
    "HitlInfo",
    "HitlState",
    "MetricResult",
    "MetricSummary",
    "RunRecord",
    "RunStatus",
    "RunSummary",
    "SampleResult",
    "SampleStatus",
    "TargetResult",
    "TargetTrace",
    "Task",
    "TraceStep",
    "Transcript",
    "TranscriptStep",
    "TrialResult",
]
