"""Lifecycle status literals shared by runs and Trials."""

from __future__ import annotations

from typing import Literal

RunStatus = Literal["pending", "running", "completed", "partial", "failed"]
SuiteKind = Literal["capability", "regression"]
TrialStatus = Literal[
    "success",
    "error",
    "timeout",
    "skipped",
    "hitl_pending",
    "hitl_cancelled",
    "hitl_expired",
]
