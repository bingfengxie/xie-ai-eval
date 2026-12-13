"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : dataset input
- ``trace``      : execution trace and target result (OpenTelemetry-aligned)
- ``evaluation`` : evaluator verdicts
- ``run``        : aggregated run summary and persisted run
- ``status``     : lifecycle literals
"""

from .evaluation import MetricResult, SampleResult
from .hitl import HitlInfo, HitlState
from .run import Alert, MetricSummary, RunRecord, RunSummary
from .sample import EvalSample
from .status import RunStatus, SampleStatus
from .trace import TargetResult, TargetTrace, TraceStep

__all__ = [
    "Alert",
    "EvalSample",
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
    "TraceStep",
]
