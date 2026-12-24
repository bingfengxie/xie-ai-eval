"""Markdown report renderer."""

from __future__ import annotations

from ..domain import EvaluationRun, TrialResult
from .formatting import (
    failed_assertion_names,
    fmt_time,
    md_cell,
    pct,
    score,
    trace_lines,
    truncate_text,
    unvalidated_task_ids,
    visible_pass_metrics,
)


def render_markdown(run: EvaluationRun, results: list[TrialResult]) -> str:
    summary = run.summary
    lines: list[str] = []
    lines.append(f"# AI Evaluation Report: {run.task_name}")
    lines.append("")
    if summary is None:
        lines.append("_No summary available for this run._")
        return "\n".join(lines)

    lines.extend(
        [
            "| Field | Value |",
            "| --- | --- |",
            f"| Run ID | `{run.id}` |",
            f"| Suite kind | {summary.kind} |",
            f"| Agent harness | {run.target_name} |",
            f"| Status | **{run.status}** |",
            f"| Started | {fmt_time(summary.started_at)} |",
            f"| Duration | {summary.duration_s:.2f}s |",
            f"| Trials | {summary.total} (success {summary.succeeded}, failed {summary.failed}, skipped {summary.skipped}, pending {summary.pending}) |",
            f"| Trial pass rate | {summary.passed} / {summary.total} ({pct(summary.pass_rate)}) |",
            f"| Tasks | {summary.task_count} |",
            f"| Task pass rate | {summary.task_passed} / {summary.task_count} ({pct(summary.task_pass_rate)}) |",
            f"| Weighted score | {score(summary.overall_score)} |",
            f"| Avg / P95 latency | {summary.avg_latency_ms:.1f} ms / {summary.p95_latency_ms:.1f} ms |",
            f"| Tokens / cost | {summary.total_tokens} / ${summary.total_cost_usd:.6f} |",
            "",
        ]
    )

    if summary.alerts:
        lines.append("## Alerts")
        lines.append("")
        for alert in summary.alerts:
            lines.append(f"- **{alert.level.upper()}** - {alert.message}")
        lines.append("")

    unvalidated = unvalidated_task_ids(results)
    if unvalidated:
        lines.append(f"## Unvalidated tasks ({len(unvalidated)})")
        lines.append("")
        lines.append(
            "_Normal runs do not execute reference solutions; these tasks have "
            "no `reference_solution`._"
        )
        lines.append("")
        for task_id in unvalidated:
            lines.append(f"- `{task_id}`")
        lines.append("")

    lines.append("## Metrics")
    lines.append("")
    lines.append(
        "| Metric | Grader | Required | Count | Passed | Pass rate | Mean score | Assertions |"
    )
    lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |")
    for metric in summary.metrics:
        lines.append(
            f"| {md_cell(metric.metric)} | {md_cell(metric.grader)} | "
            f"{'yes' if metric.required else 'no'} | {metric.count} | {metric.passed} | "
            f"{pct(metric.pass_rate)} | {score(metric.mean_score)} | "
            f"{metric.assertions_passed}/{metric.assertions_total} |"
        )
    lines.append("")

    pass_metrics = visible_pass_metrics(run, summary)
    if pass_metrics:
        lines.append("## pass@k / pass^k")
        lines.append("")
        lines.append(
            "| Metric | pass@k | pass^k | Evaluated tasks | Insufficient trials |"
        )
        lines.append("| ---: | ---: | ---: | ---: | ---: |")
        for item in pass_metrics:
            lines.append(
                f"| pass@{item.k} / pass^{item.k} | {pct(item.pass_at_k)} | {pct(item.pass_pow_k)} | "
                f"{item.evaluated_tasks} | {item.insufficient_trials} |"
            )
        lines.append("")

    hitl_trials = [
        trial
        for trial in results
        if trial.agent_harness.hitl is not None or trial.agent_harness.hitl_chain
    ]
    if hitl_trials:
        lines.append(f"## HITL interactions ({len(hitl_trials)} trial(s))")
        lines.append("")
        lines.append(
            "| Trial | Status | Seq | HITL state | Tools | Previous trace | "
            "Preview trace | Final trace | Reason |"
        )
        lines.append(
            "| --- | --- | ---: | --- | --- | --- | --- | --- | --- |"
        )
        for trial in hitl_trials:
            chain = trial.agent_harness.hitl_chain or (
                [trial.agent_harness.hitl] if trial.agent_harness.hitl else []
            )
            for hitl in chain:
                tools = ", ".join(
                    str(call.get("name"))
                    for call in hitl.tool_calls
                    if call.get("name")
                )
                lines.append(
                    f"| `{trial.task.id}` | `{trial.agent_harness.status}` | "
                    f"{hitl.seq} | `{hitl.state}` | {md_cell(tools or '-')} | "
                    f"`{hitl.previous_trace_id or '-'}` | "
                    f"`{hitl.preview_trace_id or '-'}` | "
                    f"`{hitl.final_trace_id or '-'}` | "
                    f"{md_cell(hitl.reason or '-')} |"
                )
        lines.append("")

    failures = [
        trial
        for trial in results
        if not trial.passed
        and trial.agent_harness.status not in {"hitl_pending", "hitl_expired"}
    ]
    lines.append(f"## Failed trials ({len(failures)})")
    lines.append("")
    if not failures:
        lines.append("_All trials passed._")
        lines.append("")
    for trial in failures[:25]:
        failed_metrics = [
            metric.metric for metric in trial.metrics if not metric.passed
        ]
        lines.append(f"### `{trial.task.id}`")
        lines.append("")
        lines.append(f"- Status: `{trial.agent_harness.status}`")
        lines.append(f"- Input: {md_cell(truncate_text(trial.task.input, 500))}")
        lines.append(
            f"- Expected: `{md_cell(truncate_text(trial.task.expected, 500))}`"
        )
        lines.append(f"- Output: {md_cell(truncate_text(trial.agent_harness.output, 800))}")
        if trial.agent_harness.error:
            lines.append(
                f"- Error: `{md_cell(truncate_text(trial.agent_harness.error, 500))}`"
            )
        if failed_metrics:
            lines.append(
                f"- Failed metrics: {', '.join(f'`{name}`' for name in failed_metrics)}"
            )
        failed_assertions = failed_assertion_names(trial)
        if failed_assertions:
            lines.append(
                "- Failed assertions: "
                + ", ".join(f"`{name}`" for name in failed_assertions)
            )
        lines.append("- Trace:")
        lines.append("")
        lines.append("```text")
        lines.extend(trace_lines(trial))
        lines.append("```")
        lines.append("")
    if len(failures) > 25:
        lines.append(
            f"_... {len(failures) - 25} more failed trials are available in CSV._"
        )
        lines.append("")

    lines.append("---")
    lines.append(
        "_Generated by xie-ai-eval. Scores, traces and configuration are persisted in PostgreSQL._"
    )
    return "\n".join(lines)
