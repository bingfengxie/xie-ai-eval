"""Self-contained HTML dashboards for runs and A/B comparisons."""

from __future__ import annotations

from typing import Any

from ..domain import EvaluationRun, TrialResult
from .formatting import (
    delta_text,
    failed_assertion_names,
    fmt_time,
    html_escape,
    optional_pct,
    optional_score,
    pct,
    score,
    trace_lines,
    truncate_text,
    unvalidated_task_ids,
    visible_pass_metrics,
)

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


def render_html(run: EvaluationRun, results: list[TrialResult]) -> str:
    summary = run.summary
    if summary is None:
        return (
            "<!doctype html><html><body><h1>No summary</h1>"
            f"<p>Run <code>{html_escape(run.id)}</code> has no summary.</p></body></html>"
        )

    cards = [
        ("Suite kind", summary.kind),
        ("Trials", str(summary.total)),
        ("Trial pass rate", pct(summary.pass_rate)),
        ("Tasks", str(summary.task_count)),
        ("Task pass rate", pct(summary.task_pass_rate)),
        ("Weighted score", score(summary.overall_score)),
        ("Failed / skipped", f"{summary.failed} / {summary.skipped}"),
        ("HITL pending", str(summary.pending)),
        ("Avg latency", f"{summary.avg_latency_ms:.1f} ms"),
        ("P95 latency", f"{summary.p95_latency_ms:.1f} ms"),
        ("Tokens", f"{summary.total_tokens}"),
        ("Cost", f"${summary.total_cost_usd:.6f}"),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{html_escape(label)}</div>'
        f'<div class="value">{html_escape(value)}</div></div>'
        for label, value in cards
    )

    alert_html = ""
    if summary.alerts:
        alert_html = "<h2>Alerts</h2>" + "".join(
            f'<div class="alert"><strong>{html_escape(alert.level.upper())}</strong> - {html_escape(alert.message)}</div>'
            for alert in summary.alerts
        )

    unvalidated = unvalidated_task_ids(results)
    unvalidated_html = ""
    if unvalidated:
        items = "".join(
            f"<li><code>{html_escape(task_id)}</code></li>"
            for task_id in unvalidated
        )
        unvalidated_html = (
            f"<h2>Unvalidated tasks ({len(unvalidated)})</h2>"
            '<p class="muted">Normal runs do not execute reference solutions; '
            "these tasks have no <code>reference_solution</code>.</p>"
            f"<ul>{items}</ul>"
        )

    metric_rows = "".join(
        "<tr>"
        f"<td>{html_escape(metric.metric)}</td>"
        f"<td>{html_escape(metric.grader)}</td>"
        f"<td>{'yes' if metric.required else 'no'}</td>"
        f"<td>{metric.count}</td>"
        f"<td>{metric.passed}</td>"
        f"<td>{pct(metric.pass_rate)}</td>"
        f"<td>{score(metric.mean_score)}</td>"
        f"<td>{metric.assertions_passed}/{metric.assertions_total}</td>"
        "</tr>"
        for metric in summary.metrics
    )

    pass_metrics = visible_pass_metrics(run, summary)
    pass_html = ""
    if pass_metrics:
        pass_rows = "".join(
            "<tr>"
            f"<td>pass@{item.k} / pass^{item.k}</td>"
            f"<td>{pct(item.pass_at_k)}</td>"
            f"<td>{pct(item.pass_pow_k)}</td>"
            f"<td>{item.evaluated_tasks}</td>"
            f"<td>{item.insufficient_trials}</td>"
            "</tr>"
            for item in pass_metrics
        )
        pass_html = (
            "<h2>pass@k / pass^k</h2>"
            "<table><thead><tr><th>Metric</th><th>pass@k</th><th>pass^k</th>"
            "<th>Evaluated tasks</th><th>Insufficient trials</th></tr></thead>"
            f"<tbody>{pass_rows}</tbody></table>"
        )

    hitl_html = ""
    hitl_trials = [
        trial
        for trial in results
        if trial.agent_harness.hitl is not None or trial.agent_harness.hitl_chain
    ]
    if hitl_trials:
        rows = []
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
                rows.append(
                    "<tr>"
                    f"<td><code>{html_escape(trial.task.id)}</code></td>"
                    f"<td>{html_escape(trial.agent_harness.status)}</td>"
                    f"<td>{hitl.seq}</td>"
                    f"<td>{html_escape(hitl.state)}</td>"
                    f"<td>{html_escape(tools or '-')}</td>"
                    f"<td><code>{html_escape(hitl.previous_trace_id or '-')}</code></td>"
                    f"<td><code>{html_escape(hitl.preview_trace_id or '-')}</code></td>"
                    f"<td><code>{html_escape(hitl.final_trace_id or '-')}</code></td>"
                    f"<td>{html_escape(hitl.reason or '-')}</td>"
                    "</tr>"
                )
        hitl_html = (
            f"<h2>HITL interactions ({len(hitl_trials)} trial(s))</h2>"
            "<table><thead><tr><th>Trial</th><th>Status</th><th>Seq</th>"
            "<th>HITL state</th><th>Tools</th><th>Previous trace</th>"
            "<th>Preview trace</th><th>Final trace</th><th>Reason</th>"
            "</tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table>"
        )

    failure_html = []
    for trial in results:
        if trial.passed or trial.agent_harness.status in {"hitl_pending", "hitl_expired"}:
            continue
        failed_metrics = [
            metric.metric for metric in trial.metrics if not metric.passed
        ]
        failed_assertions = failed_assertion_names(trial)
        trace = "\n".join(trace_lines(trial, limit=30))
        failure_html.append(
            "<details>"
            f"<summary>{html_escape(trial.task.id)} - {html_escape(trial.agent_harness.status)}</summary>"
            f"<p><strong>Input:</strong><br>{html_escape(truncate_text(trial.task.input, 1500))}</p>"
            f"<p><strong>Expected:</strong><br><code>{html_escape(truncate_text(trial.task.expected, 1500))}</code></p>"
            f"<p><strong>Output:</strong><br>{html_escape(truncate_text(trial.agent_harness.output, 2000))}</p>"
            + (
                f"<p><strong>Error:</strong> <code>{html_escape(truncate_text(trial.agent_harness.error, 1000))}</code></p>"
                if trial.agent_harness.error
                else ""
            )
            + (
                f"<p><strong>Failed metrics:</strong> {html_escape(', '.join(failed_metrics))}</p>"
                if failed_metrics
                else ""
            )
            + (
                f"<p><strong>Failed assertions:</strong> {html_escape(', '.join(failed_assertions))}</p>"
                if failed_assertions
                else ""
            )
            + f"<h4>Trace</h4><pre>{html_escape(trace)}</pre></details>"
        )

    failure_count = sum(
        1
        for item in results
        if not item.passed
        and item.agent_harness.status not in {"hitl_pending", "hitl_expired"}
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI Evaluation Report - {html_escape(run.task_name)}</title><style>{_HTML_STYLE}</style></head>
<body><div class="container">
<h1>AI Evaluation Report: {html_escape(run.task_name)}</h1>
<div class="sub">Run <code>{html_escape(run.id)}</code> · agent harness <strong>{html_escape(run.target_name)}</strong>
 · status <strong>{html_escape(run.status)}</strong> · started {html_escape(fmt_time(summary.started_at))}
 · duration {summary.duration_s:.2f}s</div>
<div class="cards">{card_html}</div>
{alert_html}
{unvalidated_html}
<h2>Metrics</h2>
<table><thead><tr><th>Metric</th><th>Grader</th><th>Required</th><th>Trials</th>
<th>Passed</th><th>Pass rate</th><th>Mean score</th><th>Assertions</th></tr></thead>
<tbody>{metric_rows}</tbody></table>
{pass_html}
{hitl_html}
<h2>Failed trials ({failure_count})</h2>
{"".join(failure_html) or '<p class="muted">All trials passed.</p>'}
<p class="muted">Generated by xie-ai-eval. Full traces and metrics are stored in PostgreSQL
 and exported alongside this report.</p>
</div></body></html>"""


def render_comparison_html(comparison: dict[str, Any]) -> str:
    """Self-contained HTML view of an A/B comparison."""

    base = comparison["baseline"]
    cand = comparison["candidate"]
    summary = comparison["summary"]

    cards = [
        (
            "Suite kind",
            (
                f"{base.get('suite_kind', 'capability')} -> "
                f"{cand.get('suite_kind', 'capability')}"
            ),
        ),
        ("Baseline trial pass rate", pct(base["trial_pass_rate"])),
        ("Candidate trial pass rate", pct(cand["trial_pass_rate"])),
        (
            "Trial pass delta",
            delta_text(summary["trial_pass_rate_delta"], percent=True),
        ),
        ("Baseline task pass rate", pct(base["task_pass_rate"])),
        ("Candidate task pass rate", pct(cand["task_pass_rate"])),
        (
            "Task pass delta",
            delta_text(summary["task_pass_rate_delta"], percent=True),
        ),
        ("Baseline score", score(base["overall_score"])),
        ("Candidate score", score(cand["overall_score"])),
        ("Score delta", delta_text(summary["overall_score_delta"])),
        (
            "Improved / regressed",
            f"{summary['improved_count']} / {summary['regressed_count']}",
        ),
        ("Verdict", summary["verdict"].upper()),
    ]
    card_html = "".join(
        f'<div class="card"><div class="label">{html_escape(label)}</div>'
        f'<div class="value">{html_escape(value)}</div></div>'
        for label, value in cards
    )

    metric_rows = "".join(
        "<tr>"
        f"<td>{html_escape(metric['metric'])}</td>"
        f"<td>{optional_pct(metric['baseline_pass_rate'])}</td>"
        f"<td>{optional_pct(metric['candidate_pass_rate'])}</td>"
        f"<td>{delta_text(metric['pass_rate_delta'], percent=True)}</td>"
        f"<td>{optional_score(metric['baseline_mean_score'])}</td>"
        f"<td>{optional_score(metric['candidate_mean_score'])}</td>"
        f"<td>{delta_text(metric['mean_score_delta'])}</td>"
        "</tr>"
        for metric in comparison["metrics"]
    )

    pass_metrics_html = ""
    pass_metrics = comparison.get("pass_metrics") or []
    if pass_metrics:
        pass_rows = "".join(
            "<tr>"
            f"<td>pass@{row['k']} / pass^{row['k']}</td>"
            f"<td>{optional_pct(row['baseline_pass_at_k'])}</td>"
            f"<td>{optional_pct(row['candidate_pass_at_k'])}</td>"
            f"<td>{delta_text(row['pass_at_k_delta'], percent=True)}</td>"
            f"<td>{optional_pct(row['baseline_pass_pow_k'])}</td>"
            f"<td>{optional_pct(row['candidate_pass_pow_k'])}</td>"
            f"<td>{delta_text(row['pass_pow_k_delta'], percent=True)}</td>"
            f"<td>{row['baseline_insufficient_trials']} / "
            f"{row['candidate_insufficient_trials']}</td>"
            "</tr>"
            for row in pass_metrics
        )
        pass_metrics_html = (
            "<h2>pass@k / pass^k</h2>"
            "<table><thead><tr><th>Metric</th><th>Baseline pass@k</th>"
            "<th>Candidate pass@k</th><th>Δ pass@k</th>"
            "<th>Baseline pass^k</th><th>Candidate pass^k</th><th>Δ pass^k</th>"
            "<th>Insufficient trials (base / cand)</th></tr></thead>"
            f"<tbody>{pass_rows}</tbody></table>"
        )

    def section(title: str, rows: list[dict[str, Any]], *, opened: bool = False) -> str:
        if not rows:
            return f'<h2>{html_escape(title)} (0)</h2><p class="muted">None.</p>'
        blocks = []
        for row in rows[:50]:
            base_rate = row.get("baseline_trial_pass_rate")
            cand_rate = row.get("candidate_trial_pass_rate")
            rate_text = (
                f"baseline {pct(base_rate) if base_rate is not None else '-'}, "
                f"candidate {pct(cand_rate) if cand_rate is not None else '-'}"
            )
            blocks.append(
                f"<details{' open' if opened else ''}>"
                f"<summary>{html_escape(row['task_id'])}</summary>"
                f"<p><strong>Input:</strong><br>{html_escape(truncate_text(row.get('input'), 1200))}</p>"
                f"<p><strong>Expected:</strong><br><code>{html_escape(truncate_text(row.get('expected'), 1200))}</code></p>"
                f"<p><strong>Trial pass rate:</strong> {html_escape(rate_text)}</p>"
                f"<p><strong>Baseline ({html_escape(row.get('baseline_status'))}):</strong><br>"
                f"{html_escape(truncate_text(row.get('baseline_output'), 1600))}</p>"
                f"<p><strong>Candidate ({html_escape(row.get('candidate_status'))}):</strong><br>"
                f"{html_escape(truncate_text(row.get('candidate_output'), 1600))}</p>"
                "</details>"
            )
        more = (
            f'<p class="muted">... {len(rows) - 50} more in comparison.json.</p>'
            if len(rows) > 50
            else ""
        )
        return f"<h2>{html_escape(title)} ({len(rows)})</h2>{''.join(blocks)}{more}"

    baseline_id = html_escape(base["run_id"])
    candidate_id = html_escape(cand["run_id"])
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>A/B Comparison - {html_escape(base["task_name"])}</title><style>{_HTML_STYLE}</style></head>
<body><div class="container">
<h1>A/B Comparison: {html_escape(base["task_name"])}</h1>
<div class="sub">Baseline <code>{baseline_id}</code> ({html_escape(base["target_name"])})
 vs candidate <code>{candidate_id}</code> ({html_escape(cand["target_name"])})</div>
<div class="cards">{card_html}</div>
{pass_metrics_html}
<h2>Metric deltas</h2>
<table><thead><tr><th>Metric</th><th>Baseline pass</th><th>Candidate pass</th><th>Pass delta</th>
<th>Baseline score</th><th>Candidate score</th><th>Score delta</th></tr></thead>
<tbody>{metric_rows}</tbody></table>
{section("Regressed tasks", comparison["regressed"], opened=True)}
{section("Improved tasks", comparison["improved"], opened=True)}
{section("Added tasks", comparison["added"])}
{section("Removed tasks", comparison["removed"])}
<p class="muted">Generated by xie-ai-eval. See comparison.json for the full machine-readable diff.</p>
</div></body></html>"""
