"""Convenience public API for library users."""

from .application import EvalPlatform, RunOutcome
from .config import TaskConfig, load_task_config
from .domain import EvalSample, MetricResult, RunRecord, SampleResult, TargetResult

__all__ = [
    "EvalPlatform",
    "EvalSample",
    "MetricResult",
    "RunOutcome",
    "RunRecord",
    "SampleResult",
    "TargetResult",
    "TaskConfig",
    "load_task_config",
]
