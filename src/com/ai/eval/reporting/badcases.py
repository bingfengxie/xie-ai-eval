"""Bad-case export as a regression-ready JSONL file."""

from __future__ import annotations

import json

from ..domain import SampleResult


def export_badcases(
    results: list[SampleResult],
    *,
    include_passed: bool = False,
    limit: int | None = None,
) -> str:
    """Serialise failing samples as JSONL ready for a regression dataset."""

    selected = [
        sample
        for sample in results
        if (include_passed or not sample.passed)
        and sample.target.status not in {"hitl_pending", "hitl_expired"}
    ]
    if limit is not None:
        selected = selected[: max(0, limit)]
    lines = []
    for sample in selected:
        record = {
            "id": sample.sample.id,
            "input": sample.sample.input,
            "expected": sample.sample.expected,
            "context": sample.sample.context,
            "metadata": sample.sample.metadata,
            "output": sample.target.output,
            "status": sample.target.status,
            "error": sample.target.error,
            "passed": sample.passed,
            "failed_metrics": [
                metric.metric for metric in sample.metrics if not metric.passed
            ],
            "metrics": [metric.model_dump(mode="json") for metric in sample.metrics],
            "trace": sample.target.trace.model_dump(mode="json"),
            "attempts": sample.target.attempts,
            "latency_ms": round(sample.target.latency_ms, 3),
            "total_tokens": sample.target.total_tokens,
            "cost_usd": round(sample.target.cost_usd, 8),
            "hitl": (
                sample.target.hitl.model_dump(mode="json")
                if sample.target.hitl is not None
                else None
            ),
            "hitl_chain": [
                interaction.model_dump(mode="json")
                for interaction in sample.target.hitl_chain
            ],
        }
        lines.append(json.dumps(record, ensure_ascii=False, default=str))
    return "\n".join(lines) + ("\n" if lines else "")
