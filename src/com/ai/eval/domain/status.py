"""Lifecycle status literals shared by runs and samples."""

from __future__ import annotations

from typing import Literal

RunStatus = Literal["pending", "running", "completed", "partial", "failed"]
SampleStatus = Literal[
    "success",
    "error",
    "timeout",
    "skipped",
    "hitl_pending",
    "hitl_cancelled",
    "hitl_expired",
]
