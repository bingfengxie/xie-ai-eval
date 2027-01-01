"""Lifecycle state literals for the service architecture."""

from __future__ import annotations

from typing import Literal

SuiteKind = Literal["capability", "regression"]
VALID_KINDS = frozenset({"capability", "regression"})

TargetSystemState = Literal["enabled", "disabled"]
RunState = Literal["init", "processing", "completed"]
TrialState = Literal[
    "init",
    "updated",
    "completed",
    "timeout_failed",
    "hitl_pending",
    "hitl_timeout",
]
InvokeStatus = Literal["pending", "success", "error", "timeout", "hitl_pending"]

COMPLETION_TRIAL_STATES = frozenset(
    {"completed", "timeout_failed", "hitl_pending", "hitl_timeout"}
)
