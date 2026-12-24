"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : dataset input
- ``trace``      : execution trace and target result (OpenTelemetry-aligned)
- ``evaluation`` : evaluator verdicts
- ``run``        : aggregated run summary and persisted run
- ``status``     : lifecycle literals
"""

from .evaluation import (
    GraderResult,
    MetricResult,
    SampleResult,
    TrialResult,
)
from .hitl import HitlInfo, HitlState
from .run import Alert, EvaluationRun, MetricSummary, RunRecord, RunSummary
from .sample import EvalSample, Task
from .status import RunStatus, SampleStatus
from .trace import (
    TargetResult,
    TargetTrace,
    TraceStep,
    Transcript,
    TranscriptStep,
)

__all__ = [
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
