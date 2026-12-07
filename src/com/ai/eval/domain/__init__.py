"""Domain entities shared by all layers.

Sub-modules are grouped by meaning:
- ``sample``     : dataset input
- ``trace``      : execution trace and target result
- ``evaluation`` : evaluator verdicts
- ``run``        : aggregated run summary and persisted run
- ``status``     : lifecycle literals
"""

from .evaluation import MetricResult, SampleResult
from .run import Alert, MetricSummary, RunRecord, RunSummary
from .sample import EvalSample
from .status import RunStatus, SampleStatus
from .trace import RetrievedDoc, TargetResult, TargetTrace, ToolCallRecord, TraceStep

__all__ = [
    "Alert",
    "EvalSample",
    "MetricResult",
    "MetricSummary",
    "RetrievedDoc",
    "RunRecord",
    "RunStatus",
    "RunSummary",
    "SampleResult",
    "SampleStatus",
    "TargetResult",
    "TargetTrace",
    "ToolCallRecord",
    "TraceStep",
]
