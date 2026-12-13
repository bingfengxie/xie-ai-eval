"""Human-in-the-loop (HITL) state attached to a sample result.

HITL is a first-class state, not an error: an agent may pause on a write tool
and wait for a human decision.  The decision can arrive immediately, be
rejected, or arrive hours later; the evaluation platform records the preview,
returns a ``hitl_pending`` sample in async mode, and reconciles the final
``/resume`` trace later.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, Field

HitlState = Literal["awaiting_confirmation", "approved", "cancelled", "expired"]


class HitlInfo(BaseModel):
    """One HITL decision point in a sample's business flow.

    A sample can pass through several of these (one per write batch).  They are
    ordered by ``seq`` and chained via ``previous_trace_id``; the same trace may
    be the ``final_trace_id`` of one interaction and the ``preview_trace_id``
    of the next (a resume turn that proposes another write).
    """

    seq: int = 1
    state: HitlState = "awaiting_confirmation"
    action: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    confirm_prompt: str | None = None
    previous_trace_id: str | None = None
    preview_trace_id: str | None = None
    final_trace_id: str | None = None
    interrupt_ids: list[str] = Field(default_factory=list)
    session_id: str | None = None
    thread_id: str | None = None
    received_at: float = Field(default_factory=time.time)
    decided_at: float | None = None
    reason: str | None = None
    # True when the preview interrupt trace was missing and the preceding flow
    # trace was used as the best-effort preview link.
    inferred: bool = False
