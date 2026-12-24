"""Bad-case export as a regression-ready JSONL file."""

from __future__ import annotations

import json

from ..domain import TrialResult
from .formatting import failed_assertion_entries


def export_badcases(
    results: list[TrialResult],
    *,
    include_passed: bool = False,
    limit: int | None = None,
) -> str:
    """Serialise failing trials as JSONL ready for a regression dataset."""

    selected = [
        trial
        for trial in results
        if (include_passed or not trial.passed)
        and trial.agent_harness.status not in {"hitl_pending", "hitl_expired"}
    ]
    if limit is not None:
        selected = selected[: max(0, limit)]
    lines = []
    for trial in selected:
        record = {
            "id": trial.task.id,
            "task_id": trial.task_id,
            "trial_index": trial.trial_index,
            "trial_id": trial.trial_id,
            "input": trial.task.input,
            "expected": trial.task.expected,
            "context": trial.task.context,
            "metadata": trial.task.metadata,
            "output": trial.agent_harness.output,
            "outcome": trial.outcome,
            "status": trial.agent_harness.status,
            "error": trial.agent_harness.error,
            "passed": trial.passed,
            "score": trial.score,
            "failed_metrics": [
                metric.metric for metric in trial.metrics if not metric.passed
            ],
            "failed_assertions": [
                {
                    "metric": metric_name,
                    "name": assertion.name,
                    "passed": assertion.passed,
                    "score": assertion.score,
                    "reason": assertion.reason,
                }
                for metric_name, assertion in failed_assertion_entries(trial)
            ],
            "metrics": [metric.model_dump(mode="json") for metric in trial.metrics],
            "trace": trial.agent_harness.trace.model_dump(mode="json"),
            "attempts": trial.agent_harness.attempts,
            "latency_ms": round(trial.agent_harness.latency_ms, 3),
            "total_tokens": trial.agent_harness.total_tokens,
            "cost_usd": round(trial.agent_harness.cost_usd, 8),
            "hitl": (
                trial.agent_harness.hitl.model_dump(mode="json")
                if trial.agent_harness.hitl is not None
                else None
            ),
            "hitl_chain": [
                interaction.model_dump(mode="json")
                for interaction in trial.agent_harness.hitl_chain
            ],
        }
        lines.append(json.dumps(record, ensure_ascii=False, default=str))
    return "\n".join(lines) + ("\n" if lines else "")
