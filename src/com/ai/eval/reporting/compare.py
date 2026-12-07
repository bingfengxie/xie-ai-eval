"""A/B comparison and its Markdown renderer."""

from __future__ import annotations

from typing import Any

from ..domain import RunRecord, SampleResult
from .formatting import (
    md_cell,
    metric_value,
    pct,
    sample_mean_score,
    score,
    truncate_text,
)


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
        base_mean = sample_mean_score(base_sample) if base_sample else None
        cand_mean = sample_mean_score(cand_sample) if cand_sample else None

        metric_deltas = {}
        for name in metric_names:
            base_score = metric_value(base_sample, name) if base_sample else None
            cand_score = metric_value(cand_sample, name) if cand_sample else None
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
            "input": (base_sample or cand_sample).sample.input
            if (base_sample or cand_sample)
            else None,
            "expected": (base_sample or cand_sample).sample.expected
            if (base_sample or cand_sample)
            else None,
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
        f"| Target | {md_cell(base['target_name'])} | {md_cell(cand['target_name'])} | - |",
        f"| Samples | {base['total']} | {cand['total']} | - |",
        (
            f"| Pass rate | {pct(base['pass_rate'])} | {pct(cand['pass_rate'])} | "
            f"{summary['pass_rate_delta']:+.2%} |"
        ),
        (
            f"| Weighted score | {score(base['overall_score'])} | "
            f"{score(cand['overall_score'])} | {summary['overall_score_delta']:+.4f} |"
        ),
        "",
        (
            f"**Verdict:** {summary['verdict'].upper()} "
            f"(improved {summary['improved_count']}, regressed {summary['regressed_count']}, "
            f"unchanged {summary['unchanged_count']})"
        ),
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
        base_pass_text = pct(base_pass) if base_pass is not None else "-"
        cand_pass_text = pct(cand_pass) if cand_pass is not None else "-"
        pass_delta_text = f"{pass_delta:+.2%}" if pass_delta is not None else "-"
        base_mean_text = score(base_mean) if base_mean is not None else "-"
        cand_mean_text = score(cand_mean) if cand_mean is not None else "-"
        mean_delta_text = f"{mean_delta:+.4f}" if mean_delta is not None else "-"
        lines.append(
            f"| {md_cell(metric['metric'])} | {base_pass_text} | {cand_pass_text} | "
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
            lines.append(f"- Input: {md_cell(truncate_text(row['input'], 500))}")
            lines.append(
                f"- Expected: `{md_cell(truncate_text(row['expected'], 500))}`"
            )
            lines.append(
                f"- Baseline ({row['baseline_status']}): {md_cell(truncate_text(row['baseline_output'], 500))}"
            )
            lines.append(
                f"- Candidate ({row['candidate_status']}): {md_cell(truncate_text(row['candidate_output'], 500))}"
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
