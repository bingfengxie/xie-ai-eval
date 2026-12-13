"""Markdown report renderer."""

from __future__ import annotations

from ..domain import RunRecord, SampleResult
from .formatting import fmt_time, md_cell, pct, score, trace_lines, truncate_text


def render_markdown(run: RunRecord, results: list[SampleResult]) -> str:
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
            f"| Target | {run.target_name} |",
            f"| Status | **{run.status}** |",
            f"| Started | {fmt_time(summary.started_at)} |",
            f"| Duration | {summary.duration_s:.2f}s |",
            f"| Samples | {summary.total} (success {summary.succeeded}, failed {summary.failed}, skipped {summary.skipped}, pending {summary.pending}) |",
            f"| Passed samples | {summary.passed} / {summary.total} ({pct(summary.pass_rate)}) |",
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

    lines.append("## Metrics")
    lines.append("")
    lines.append(
        "| Metric | Evaluator | Required | Count | Passed | Pass rate | Mean score |"
    )
    lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: |")
    for metric in summary.metrics:
        lines.append(
            f"| {md_cell(metric.metric)} | {md_cell(metric.evaluator)} | "
            f"{'yes' if metric.required else 'no'} | {metric.count} | {metric.passed} | "
            f"{pct(metric.pass_rate)} | {score(metric.mean_score)} |"
        )
    lines.append("")

    hitl_samples = [
        sample
        for sample in results
        if sample.target.hitl is not None or sample.target.hitl_chain
    ]
    if hitl_samples:
        lines.append(f"## HITL interactions ({len(hitl_samples)} sample(s))")
        lines.append("")
        lines.append(
            "| Sample | Status | Seq | HITL state | Tools | Previous trace | "
            "Preview trace | Final trace | Reason |"
        )
        lines.append(
            "| --- | --- | ---: | --- | --- | --- | --- | --- | --- |"
        )
        for sample in hitl_samples:
            chain = sample.target.hitl_chain or (
                [sample.target.hitl] if sample.target.hitl else []
            )
            for hitl in chain:
                tools = ", ".join(
                    str(call.get("name"))
                    for call in hitl.tool_calls
                    if call.get("name")
                )
                lines.append(
                    f"| `{sample.sample.id}` | `{sample.target.status}` | "
                    f"{hitl.seq} | `{hitl.state}` | {md_cell(tools or '-')} | "
                    f"`{hitl.previous_trace_id or '-'}` | "
                    f"`{hitl.preview_trace_id or '-'}` | "
                    f"`{hitl.final_trace_id or '-'}` | "
                    f"{md_cell(hitl.reason or '-')} |"
                )
        lines.append("")

    failures = [
        sample
        for sample in results
        if not sample.passed
        and sample.target.status not in {"hitl_pending", "hitl_expired"}
    ]
    lines.append(f"## Failed samples ({len(failures)})")
    lines.append("")
    if not failures:
        lines.append("_All samples passed._")
        lines.append("")
    for sample in failures[:25]:
        failed_metrics = [
            metric.metric for metric in sample.metrics if not metric.passed
        ]
        lines.append(f"### `{sample.sample.id}`")
        lines.append("")
        lines.append(f"- Status: `{sample.target.status}`")
        lines.append(f"- Input: {md_cell(truncate_text(sample.sample.input, 500))}")
        lines.append(
            f"- Expected: `{md_cell(truncate_text(sample.sample.expected, 500))}`"
        )
        lines.append(f"- Output: {md_cell(truncate_text(sample.target.output, 800))}")
        if sample.target.error:
            lines.append(
                f"- Error: `{md_cell(truncate_text(sample.target.error, 500))}`"
            )
        if failed_metrics:
            lines.append(
                f"- Failed metrics: {', '.join(f'`{name}`' for name in failed_metrics)}"
            )
        lines.append("- Trace:")
        lines.append("")
        lines.append("```text")
        lines.extend(trace_lines(sample))
        lines.append("```")
        lines.append("")
    if len(failures) > 25:
        lines.append(
            f"_... {len(failures) - 25} more failed samples are available in CSV._"
        )
        lines.append("")

    lines.append("---")
    lines.append(
        "_Generated by xie-ai-eval. Scores, traces and configuration are persisted in PostgreSQL._"
    )
    return "\n".join(lines)
