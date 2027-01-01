"""Trial evaluation entry point: run all graders and apply scoring."""

from __future__ import annotations

from typing import Any

from ..core.db import Database
from ..domain.trace import Transcript
from .graders import GraderContext, run_grader
from .scoring import compute_task_score
from .transcript import build_transcript


def load_trial_spans(db: Database, trial_id: int) -> list[dict[str, Any]]:
    return db.fetchall(
        "SELECT s.* FROM ingest_suite_span s "
        "JOIN ingest_suite_trace t ON t.trace_id = s.trace_id "
        "WHERE t.trial_id = %s "
        "ORDER BY s.start_time_unix_nano ASC, s.span_id ASC",
        (trial_id,),
    )


def build_trial_transcript(
    db: Database, trial: dict[str, Any], *, agent_name: str = ""
) -> Transcript:
    spans = load_trial_spans(db, int(trial["id"]))
    return build_transcript(
        spans,
        run_id=trial.get("run_id", ""),
        trial_id=trial.get("id", ""),
        agent_name=agent_name,
    )


def evaluate_trial(
    task_snapshot: dict[str, Any],
    *,
    output: str,
    transcript: Transcript,
    trial: dict[str, Any],
    deterministic_timeout_s: float = 60.0,
) -> dict[str, Any]:
    graders = task_snapshot.get("graders") or {}
    items = graders.get("items") or []
    scoring = graders.get("scoring") or {"mode": "hybrid", "threshold": 1.0}
    context = GraderContext(
        task=task_snapshot,
        output=output or "",
        transcript=transcript,
        trial=trial,
        files=task_snapshot.get("files") or {},
        deterministic_timeout_s=deterministic_timeout_s,
    )
    results = [run_grader(item, context) for item in items]
    passed, score = compute_task_score(results, items, scoring)
    return {"results": results, "passed": passed, "score": score}
