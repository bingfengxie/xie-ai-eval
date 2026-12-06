"""Report generation, CSV export, bad-case export and A/B comparison."""

from __future__ import annotations

import csv
import html
import io
import json
from datetime import datetime
from typing import Any

from .models import RunRecord, SampleResult


def _fmt_time(timestamp: float | None) -> str:
    if timestamp is None:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _score(value: float) -> str:
    return f"{value:.4f}"


def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", "<br>")


def _truncate(value: Any, limit: int = 1200) -> str:
    text = "" if value is None else str(value)
    return text if len(text) <= limit else text[:limit] + f"\n... <truncated {len(text) - limit} chars>"


def _metric_value(sample: SampleResult, name: str) -> float | None:
    for metric in sample.metrics:
        if metric.metric == name:
            return metric.score
    return None


def _sample_mean_score(sample: SampleResult) -> float | None:
    if not sample.metrics:
        return None
    return sum(metric.score for metric in sample.metrics) / len(sample.metrics)


def _trace_lines(sample: SampleResult, limit: int = 12) -> list[str]:
    lines = []
    for step in sample.target.trace.steps[:limit]:
        detail = step.output if step.output is not None else step.error
        lines.append(
            f"[{step.type}] {step.name or '-'} ({step.latency_ms:.1f} ms): "
            f"{_truncate(detail, 300)}"
        )
    if len(sample.target.trace.steps) > limit:
        lines.append(f"... {len(sample.target.trace.steps) - limit} more steps")
    return lines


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
            f"| Started | {_fmt_time(summary.started_at)} |",
            f"| Duration | {summary.duration_s:.2f}s |",
            f"| Samples | {summary.total} (success {summary.succeeded}, failed {summary.failed}, skipped {summary.skipped}) |",
            f"| Passed samples | {summary.passed} / {summary.total} ({_pct(summary.pass_rate)}) |",
            f"| Weighted score | {_score(summary.overall_score)} |",
            f"| Avg / P95 latency | {summary.avg_latency_ms:.1f} ms / {summary.p95_latency_ms:.1f} ms |",
            f"| Tokens / cost | {summary.total_tokens} / ${summary.total_cost_usd:.6f} |",
            "",
        ]
    )

    if summary.alerts:
        lines.append("## Alerts")
        lines.append("")
        for alert in summary.alerts:
            lines.append(
                f"- **{alert.level.upper()}** - {alert.message}"
            )
        lines.append("")

    lines.append("## Metrics")
    lines.append("")
    lines.append("| Metric | Evaluator | Required | Count | Passed | Pass rate | Mean score |")
    lines.append("| --- | --- | --- | ---: | ---: | ---: | ---: |")
    for metric in summary.metrics:
        lines.append(
            f"| {_md_cell(metric.metric)} | {_md_cell(metric.evaluator)} | "
            f"{'yes' if metric.required else 'no'} | {metric.count} | {metric.passed} | "
            f"{_pct(metric.pass_rate)} | {_score(metric.mean_score)} |"
        )
    lines.append("")

    failures = [sample for sample in results if not sample.passed]
    lines.append(f"## Failed samples ({len(failures)})")
    lines.append("")
    if not failures:
        lines.append("_All samples passed._")
        lines.append("")
    for sample in failures[:25]:
        failed_metrics = [metric.metric for metric in sample.metrics if not metric.passed]
        lines.append(f"### `{sample.sample.id}`")
        lines.append("")
        lines.append(f"- Status: `{sample.target.status}`")
        lines.append(f"- Input: {_md_cell(_truncate(sample.sample.input, 500))}")
        lines.append(f"- Expected: `{_md_cell(_truncate(sample.sample.expected, 500))}`")
        lines.append(f"- Output: {_md_cell(_truncate(sample.target.output, 800))}")
        if sample.target.error:
            lines.append(f"- Error: `{_md_cell(_truncate(sample.target.error, 500))}`")
        if failed_metrics:
            lines.append(f"- Failed metrics: {', '.join(f'`{name}`' for name in failed_metrics)}")
        lines.append("- Trace:")
        lines.append("")
        lines.append("```text")
        lines.extend(_trace_lines(sample))
        lines.append("```")
        lines.append("")
    if len(failures) > 25:
        lines.append(f"_... {len(failures) - 25} more failed samples are available in CSV._")
        lines.append("")

    lines.append("---")
    lines.append(
        "_Generated by xie-ai-eval. Scores, traces and configuration are persisted in SQLite._"
    )
    return "\n".join(lines)


_HTML_STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
       margin: 0; background: #f5f7fb; color: #1c2430; }
.container { max-width: 1180px; margin: 0 auto; padding: 32px 24px 64px; }
h1 { font-size: 28px; margin: 0 0 6px; }
h2 { font-size: 20px; margin: 32px 0 12px; }
.sub { color: #64748b; margin-bottom: 24px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; }
.card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 14px 16px; }
.card .label { color: #64748b; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; }
.card .value { font-size: 22px; font-weight: 650; margin-top: 4px; }
table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden; }
th, td { padding: 9px 12px; border-bottom: 1px solid #eef2f7; text-align: left; font-size: 13px; vertical-align: top; }
th { background: #f8fafc; color: #475569; font-weight: 600; }
tr:last-child td { border-bottom: none; }
.pass { color: #15803d; font-weight: 600; }
.fail { color: #b91c1c; font-weight: 600; }
.alert { background: #fff7ed; border: 1px solid #fed7aa; color: #9a3412; padding: 12px 14px; border-radius: 10px; margin: 8px 0; }
details { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; margin: 10px 0; }
summary { cursor: pointer; font-weight: 600; }
pre { white-space: pre-wrap; word-break: break-word; background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; font-size: 12px; overflow-x: auto; }
code { background: #eef2f7; padding: 1px 5px; border-radius: 4px; font-size: 12px; }
.muted { color: #64748b; }
"""


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def render_html(run: RunRecord, results: list[SampleResult]) -> str:
    summary = run.summary
    if summary is None:
        return (
            "<!doctype html><html><body><h1>No summary</h1>"
            f"<p>Run <code>{_e(run.id)}</code> has no summary.</p></body></html>"
        )

    cards = [
        ("Samples", str(summary.total)),
        ("Pass rate", _pct(summary.pass_rate)),
        ("Weighted score", _score(summary.overall_score)),
        ("Failed / skipped", f"{summary.failed} / {summary.skipped}"),
        ("Avg latency", f"{summary.avg_latency_ms:.1f} ms"),
        ("P95 latency", f"{summary.p95_latency_ms:.1f} ms"),
        ("Tokens", f"{summary.total_tokens}"),
        ("Cost", f"${summary.total_cost_usd:.6f}"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{_e(label)}</div>'
        f'<div class="value">{_e(value)}</div></div>'
        for label, value in cards
    )

    alert_html = ""
    if summary.alerts:
        alert_html = "<h2>Alerts</h2>" + "".join(
            f'<div class="alert"><strong>{_e(alert.level.upper())}</strong> - {_e(alert.message)}</div>'
            for alert in summary.alerts
        )

    metric_rows = "".join(
        "<tr>"
        f"<td>{_e(metric.metric)}</td>"
        f"<td>{_e(metric.evaluator)}</td>"
        f"<td>{'yes' if metric.required else 'no'}</td>"
        f"<td>{metric.count}</td>"
        f"<td>{metric.passed}</td>"
        f"<td>{_pct(metric.pass_rate)}</td>"
        f"<td>{_score(metric.mean_score)}</td>"
        "</tr>"
        for metric in summary.metrics
    )

    failure_html = []
    for sample in results:
        if sample.passed:
            continue
        failed_metrics = [metric.metric for metric in sample.metrics if not metric.passed]
        trace = "\n".join(_trace_lines(sample, limit=30))
        failure_html.append(
            "<details>"
            f"<summary>{_e(sample.sample.id)} - {_e(sample.target.status)}</summary>"
            f"<p><strong>Input:</strong><br>{_e(_truncate(sample.sample.input, 1500))}</p>"
            f"<p><strong>Expected:</strong><br><code>{_e(_truncate(sample.sample.expected, 1500))}</code></p>"
            f"<p><strong>Output:</strong><br>{_e(_truncate(sample.target.output, 2000))}</p>"
            + (
                f"<p><strong>Error:</strong> <code>{_e(_truncate(sample.target.error, 1000))}</code></p>"
                if sample.target.error
                else ""
            )
            + (
                f"<p><strong>Failed metrics:</strong> {_e(', '.join(failed_metrics))}</p>"
                if failed_metrics
                else ""
            )
            + f"<h4>Trace</h4><pre>{_e(trace)}</pre></details>"
        )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Evaluation Report - {_e(run.task_name)}</title><style>{_HTML_STYLE}</style></head>
<body><div class="container">
<h1>AI Evaluation Report: {_e(run.task_name)}</h1>
<div class="sub">Run <code>{_e(run.id)}</code> · target <strong>{_e(run.target_name)}</strong>
 · status <strong>{_e(run.status)}</strong> · started {_e(_fmt_time(summary.started_at))}
 · duration {summary.duration_s:.2f}s</div>
<div class="cards">{card_html}</div>
{alert_html}
<h2>Metrics</h2>
<table><thead><tr><th>Metric</th><th>Evaluator</th><th>Required</th><th>Samples</th>
<th>Passed</th><th>Pass rate</th><th>Mean score</th></tr></thead>
<tbody>{metric_rows}</tbody></table>
<h2>Failed samples ({sum(1 for item in results if not item.passed)})</h2>
{''.join(failure_html) or '<p class="muted">All samples passed.</p>'}
<p class="muted">Generated by xie-ai-eval. Full traces and metrics are stored in SQLite
 and exported alongside this report.</p>
</div></body></html>"""


def render_samples_csv(results: list[SampleResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "sample_id",
        "status",
        "passed",
        "attempts",
        "latency_ms",
        "total_tokens",
        "cost_usd",
        "input",
        "expected",
        "output",
        "error",
        "metrics",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for sample in results:
        metrics = "; ".join(
            f"{metric.metric}={metric.score:.4f}:{'pass' if metric.passed else 'fail'}"
            for metric in sample.metrics
        )
        writer.writerow(
            {
                "sample_id": sample.sample.id,
                "status": sample.target.status,
                "passed": "yes" if sample.passed else "no",
                "attempts": sample.target.attempts,
                "latency_ms": f"{sample.target.latency_ms:.2f}",
                "total_tokens": sample.target.total_tokens,
                "cost_usd": f"{sample.target.cost_usd:.8f}",
                "input": sample.sample.input,
                "expected": json.dumps(sample.sample.expected, ensure_ascii=False, default=str),
                "output": sample.target.output,
                "error": sample.target.error or "",
                "metrics": metrics,
            }
        )
    return buffer.getvalue()


def render_metrics_csv(results: list[SampleResult]) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "sample_id",
        "metric",
        "evaluator",
        "score",
        "passed",
        "reason",
        "details",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for sample in results:
        for metric in sample.metrics:
            writer.writerow(
                {
                    "sample_id": sample.sample.id,
                    "metric": metric.metric,
                    "evaluator": metric.evaluator,
                    "score": f"{metric.score:.6f}",
                    "passed": "yes" if metric.passed else "no",
                    "reason": metric.reason,
                    "details": json.dumps(metric.details, ensure_ascii=False, default=str),
                }
            )
    return buffer.getvalue()


def export_badcases(
    results: list[SampleResult], *, include_passed: bool = False, limit: int | None = None
) -> str:
    """Serialise failing samples as JSONL ready for a regression dataset."""

    selected = [
        sample for sample in results if include_passed or not sample.passed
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
        }
        lines.append(json.dumps(record, ensure_ascii=False, default=str))
    return "\n".join(lines) + ("\n" if lines else "")


def compare_runs(
    baseline: RunRecord,
    baseline_results: list[SampleResult],
    candidate: RunRecord,
    candidate_results: list[SampleResult],
    *,
    score_epsilon: float = 1e-9,
) -> dict[str, Any]:
    """Compare two runs sample-by-sample and metric-by-metric."""

    baseline_by_id = {sample.sample.id: sample for sample in baseline_results}
    candidate_by_id = {sample.sample.id: sample for sample in candidate_results}
    all_ids = list(dict.fromkeys([*baseline_by_id, *candidate_by_id]))

    sample_rows: list[dict[str, Any]] = []
    improved: list[dict[str, Any]] = []
    regressed: list[dict[str, Any]] = []
    unchanged: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []

    metric_names = list(
        dict.fromkeys(
            [
                *(
                    metric.metric
                    for sample in baseline_results
                    for metric in sample.metrics
                ),
                *(
                    metric.metric
                    for sample in candidate_results
                    for metric in sample.metrics
                ),
            ]
        )
    )

    for sample_id in all_ids:
        base_sample = baseline_by_id.get(sample_id)
        cand_sample = candidate_by_id.get(sample_id)
        base_mean = _sample_mean_score(base_sample) if base_sample else None
        cand_mean = _sample_mean_score(cand_sample) if cand_sample else None

        metric_deltas = {}
        for name in metric_names:
            base_score = _metric_value(base_sample, name) if base_sample else None
            cand_score = _metric_value(cand_sample, name) if cand_sample else None
            if base_score is None and cand_score is None:
                continue
            metric_deltas[name] = {
                "baseline": base_score,
                "candidate": cand_score,
                "delta": (
                    round(cand_score - base_score, 6)
                    if base_score is not None and cand_score is not None
                    else None
                ),
            }

        row = {
            "sample_id": sample_id,
            "baseline_passed": base_sample.passed if base_sample else None,
            "candidate_passed": cand_sample.passed if cand_sample else None,
            "baseline_mean_score": base_mean,
            "candidate_mean_score": cand_mean,
            "mean_score_delta": (
                round(cand_mean - base_mean, 6)
                if base_mean is not None and cand_mean is not None
                else None
            ),
            "status": "unchanged",
            "input": (base_sample or cand_sample).sample.input if (base_sample or cand_sample) else None,
            "expected": (base_sample or cand_sample).sample.expected if (base_sample or cand_sample) else None,
            "baseline_output": base_sample.target.output if base_sample else None,
            "candidate_output": cand_sample.target.output if cand_sample else None,
            "baseline_status": base_sample.target.status if base_sample else None,
            "candidate_status": cand_sample.target.status if cand_sample else None,
            "metric_deltas": metric_deltas,
        }

        if base_sample is None:
            row["status"] = "added"
            added.append(row)
        elif cand_sample is None:
            row["status"] = "removed"
            removed.append(row)
        elif base_sample.passed and not cand_sample.passed:
            row["status"] = "regressed"
            regressed.append(row)
        elif not base_sample.passed and cand_sample.passed:
            row["status"] = "improved"
            improved.append(row)
        else:
            row["status"] = "unchanged"
            unchanged.append(row)
        sample_rows.append(row)

    metric_rows = []
    for name in metric_names:
        base_values = [
            metric
            for sample in baseline_results
            for metric in sample.metrics
            if metric.metric == name
        ]
        cand_values = [
            metric
            for sample in candidate_results
            for metric in sample.metrics
            if metric.metric == name
        ]
        base_pass = (
            sum(1 for metric in base_values if metric.passed) / len(base_values)
            if base_values
            else None
        )
        cand_pass = (
            sum(1 for metric in cand_values if metric.passed) / len(cand_values)
            if cand_values
            else None
        )
        base_mean = (
            sum(metric.score for metric in base_values) / len(base_values)
            if base_values
            else None
        )
        cand_mean = (
            sum(metric.score for metric in cand_values) / len(cand_values)
            if cand_values
            else None
        )
        metric_rows.append(
            {
                "metric": name,
                "baseline_count": len(base_values),
                "candidate_count": len(cand_values),
                "baseline_pass_rate": base_pass,
                "candidate_pass_rate": cand_pass,
                "pass_rate_delta": (
                    round(cand_pass - base_pass, 6)
                    if base_pass is not None and cand_pass is not None
                    else None
                ),
                "baseline_mean_score": base_mean,
                "candidate_mean_score": cand_mean,
                "mean_score_delta": (
                    round(cand_mean - base_mean, 6)
                    if base_mean is not None and cand_mean is not None
                    else None
                ),
            }
        )

    baseline_summary = baseline.summary
    candidate_summary = candidate.summary
    baseline_pass_rate = baseline_summary.pass_rate if baseline_summary else 0.0
    candidate_pass_rate = candidate_summary.pass_rate if candidate_summary else 0.0
    baseline_score = baseline_summary.overall_score if baseline_summary else 0.0
    candidate_score = candidate_summary.overall_score if candidate_summary else 0.0

    return {
        "baseline": {
            "run_id": baseline.id,
            "task_name": baseline.task_name,
            "target_name": baseline.target_name,
            "pass_rate": baseline_pass_rate,
            "overall_score": baseline_score,
            "total": baseline_summary.total if baseline_summary else 0,
        },
        "candidate": {
            "run_id": candidate.id,
            "task_name": candidate.task_name,
            "target_name": candidate.target_name,
            "pass_rate": candidate_pass_rate,
            "overall_score": candidate_score,
            "total": candidate_summary.total if candidate_summary else 0,
        },
        "summary": {
            "pass_rate_delta": round(candidate_pass_rate - baseline_pass_rate, 6),
            "overall_score_delta": round(candidate_score - baseline_score, 6),
            "improved_count": len(improved),
            "regressed_count": len(regressed),
            "unchanged_count": len(unchanged),
            "added_count": len(added),
            "removed_count": len(removed),
            "verdict": (
                "regression"
                if len(regressed) > len(improved)
                else "improvement"
                if len(improved) > len(regressed)
                else "neutral"
            ),
            "score_epsilon": score_epsilon,
        },
        "metrics": metric_rows,
        "samples": sample_rows,
        "improved": improved,
        "regressed": regressed,
        "unchanged": unchanged,
        "added": added,
        "removed": removed,
    }


def render_comparison_markdown(comparison: dict[str, Any]) -> str:
    base = comparison["baseline"]
    cand = comparison["candidate"]
    summary = comparison["summary"]
    lines = [
        "# A/B Comparison Report",
        "",
        "| | Baseline | Candidate | Delta |",
        "| --- | --- | --- | --- |",
        f"| Run ID | `{base['run_id']}` | `{cand['run_id']}` | - |",
        f"| Target | {_md_cell(base['target_name'])} | {_md_cell(cand['target_name'])} | - |",
        f"| Samples | {base['total']} | {cand['total']} | - |",
        f"| Pass rate | {_pct(base['pass_rate'])} | {_pct(cand['pass_rate'])} | "
        f"{summary['pass_rate_delta']:+.2%} |",
        f"| Weighted score | {_score(base['overall_score'])} | {_score(cand['overall_score'])} | "
        f"{summary['overall_score_delta']:+.4f} |",
        "",
        f"**Verdict:** {summary['verdict'].upper()} "
        f"(improved {summary['improved_count']}, regressed {summary['regressed_count']}, "
        f"unchanged {summary['unchanged_count']})",
        "",
        "## Metric deltas",
        "",
        "| Metric | Baseline pass | Candidate pass | Pass delta | Baseline score | Candidate score | Score delta |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for metric in comparison["metrics"]:
        base_pass = metric["baseline_pass_rate"]
        cand_pass = metric["candidate_pass_rate"]
        pass_delta = metric["pass_rate_delta"]
        base_mean = metric["baseline_mean_score"]
        cand_mean = metric["candidate_mean_score"]
        mean_delta = metric["mean_score_delta"]
        base_pass_text = _pct(base_pass) if base_pass is not None else "-"
        cand_pass_text = _pct(cand_pass) if cand_pass is not None else "-"
        pass_delta_text = f"{pass_delta:+.2%}" if pass_delta is not None else "-"
        base_mean_text = _score(base_mean) if base_mean is not None else "-"
        cand_mean_text = _score(cand_mean) if cand_mean is not None else "-"
        mean_delta_text = f"{mean_delta:+.4f}" if mean_delta is not None else "-"
        lines.append(
            f"| {_md_cell(metric['metric'])} | {base_pass_text} | {cand_pass_text} | "
            f"{pass_delta_text} | {base_mean_text} | {cand_mean_text} | {mean_delta_text} |"
        )
    lines.append("")

    def _section(title: str, rows: list[dict[str, Any]], limit: int = 15) -> None:
        lines.append(f"## {title} ({len(rows)})")
        lines.append("")
        if not rows:
            lines.append("_None._")
            lines.append("")
            return
        for row in rows[:limit]:
            lines.append(f"### `{row['sample_id']}`")
            lines.append("")
            lines.append(f"- Input: {_md_cell(_truncate(row['input'], 500))}")
            lines.append(f"- Expected: `{_md_cell(_truncate(row['expected'], 500))}`")
            lines.append(
                f"- Baseline ({row['baseline_status']}): {_md_cell(_truncate(row['baseline_output'], 500))}"
            )
            lines.append(
                f"- Candidate ({row['candidate_status']}): {_md_cell(_truncate(row['candidate_output'], 500))}"
            )
            lines.append("")
        if len(rows) > limit:
            lines.append(f"_... {len(rows) - limit} more in comparison.json._")
            lines.append("")

    _section("Regressed samples", comparison["regressed"])
    _section("Improved samples", comparison["improved"])
    if comparison["added"]:
        _section("Added samples", comparison["added"])
    if comparison["removed"]:
        _section("Removed samples", comparison["removed"])

    return "\n".join(lines)


def _optional_pct(value: float | None) -> str:
    return _pct(value) if value is not None else "-"


def _optional_score(value: float | None) -> str:
    return _score(value) if value is not None else "-"


def _delta_text(value: float | None, *, percent: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.2%}" if percent else f"{value:+.4f}"


def render_comparison_html(comparison: dict[str, Any]) -> str:
    """Self-contained HTML view of an A/B comparison."""

    base = comparison["baseline"]
    cand = comparison["candidate"]
    summary = comparison["summary"]

    cards = [
        ("Baseline pass rate", _pct(base["pass_rate"])),
        ("Candidate pass rate", _pct(cand["pass_rate"])),
        ("Pass delta", _delta_text(summary["pass_rate_delta"], percent=True)),
        ("Baseline score", _score(base["overall_score"])),
        ("Candidate score", _score(cand["overall_score"])),
        ("Score delta", _delta_text(summary["overall_score_delta"])),
        (
            "Improved / regressed",
            f"{summary['improved_count']} / {summary['regressed_count']}",
        ),
        ("Verdict", summary["verdict"].upper()),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{_e(label)}</div>'
        f'<div class="value">{_e(value)}</div></div>'
        for label, value in cards
    )

    metric_rows = "".join(
        "<tr>"
        f"<td>{_e(metric['metric'])}</td>"
        f"<td>{_optional_pct(metric['baseline_pass_rate'])}</td>"
        f"<td>{_optional_pct(metric['candidate_pass_rate'])}</td>"
        f"<td>{_delta_text(metric['pass_rate_delta'], percent=True)}</td>"
        f"<td>{_optional_score(metric['baseline_mean_score'])}</td>"
        f"<td>{_optional_score(metric['candidate_mean_score'])}</td>"
        f"<td>{_delta_text(metric['mean_score_delta'])}</td>"
        "</tr>"
        for metric in comparison["metrics"]
    )

    def section(title: str, rows: list[dict[str, Any]], *, opened: bool = False) -> str:
        if not rows:
            return f"<h2>{_e(title)} (0)</h2><p class=\"muted\">None.</p>"
        blocks = []
        for row in rows[:50]:
            blocks.append(
                f"<details{' open' if opened else ''}>"
                f"<summary>{_e(row['sample_id'])}</summary>"
                f"<p><strong>Input:</strong><br>{_e(_truncate(row.get('input'), 1200))}</p>"
                f"<p><strong>Expected:</strong><br><code>{_e(_truncate(row.get('expected'), 1200))}</code></p>"
                f"<p><strong>Baseline ({_e(row.get('baseline_status'))}):</strong><br>"
                f"{_e(_truncate(row.get('baseline_output'), 1600))}</p>"
                f"<p><strong>Candidate ({_e(row.get('candidate_status'))}):</strong><br>"
                f"{_e(_truncate(row.get('candidate_output'), 1600))}</p>"
                "</details>"
            )
        more = (
            f'<p class="muted">... {len(rows) - 50} more in comparison.json.</p>'
            if len(rows) > 50
            else ""
        )
        return f"<h2>{_e(title)} ({len(rows)})</h2>{''.join(blocks)}{more}"

    baseline_id = _e(base["run_id"])
    candidate_id = _e(cand["run_id"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>A/B Comparison - {_e(base['task_name'])}</title><style>{_HTML_STYLE}</style></head>
<body><div class="container">
<h1>A/B Comparison: {_e(base['task_name'])}</h1>
<div class="sub">Baseline <code>{baseline_id}</code> ({_e(base['target_name'])})
 vs candidate <code>{candidate_id}</code> ({_e(cand['target_name'])})</div>
<div class="cards">{card_html}</div>
<h2>Metric deltas</h2>
<table><thead><tr><th>Metric</th><th>Baseline pass</th><th>Candidate pass</th><th>Pass delta</th>
<th>Baseline score</th><th>Candidate score</th><th>Score delta</th></tr></thead>
<tbody>{metric_rows}</tbody></table>
{section('Regressed samples', comparison['regressed'], opened=True)}
{section('Improved samples', comparison['improved'], opened=True)}
{section('Added samples', comparison['added'])}
{section('Removed samples', comparison['removed'])}
<p class="muted">Generated by xie-ai-eval. See comparison.json for the full machine-readable diff.</p>
</div></body></html>"""
