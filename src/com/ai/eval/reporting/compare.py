"""A/B comparison and its Markdown renderer."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..domain import EvaluationRun, TrialResult
from .formatting import (
    delta_text,
    md_cell,
    metric_value,
    optional_pct,
    pct,
    run_pass_k,
    score,
    trial_mean_score,
    truncate_text,
)
from .pass_metrics import compute_pass_metrics

# Matches RunSummary.pass_rate: pending/expired HITL Trials have no verdict yet.
_UNDECIDED_STATUSES = {"hitl_pending", "hitl_expired"}


def _group_by_task(results: list[TrialResult]) -> dict[str, list[TrialResult]]:
    grouped: dict[str, list[TrialResult]] = defaultdict(list)
    for trial in results:
        grouped[trial.task_id].append(trial)
    return grouped


def _task_passed(group: list[TrialResult]) -> bool:
    return bool(group) and all(trial.passed for trial in group)


def _trial_pass_rate(group: list[TrialResult]) -> float:
    evaluated = [
        trial
        for trial in group
        if trial.agent_harness.status not in _UNDECIDED_STATUSES
    ]
    if not evaluated:
        return 0.0
    return sum(1 for trial in evaluated if trial.passed) / len(evaluated)


def _mean_trial_score(group: list[TrialResult]) -> float | None:
    values = [
        value
        for trial in group
        if (value := trial_mean_score(trial)) is not None
    ]
    return sum(values) / len(values) if values else None


def _mean_metric_score(group: list[TrialResult], name: str) -> float | None:
    values = [
        value
        for trial in group
        if (value := metric_value(trial, name)) is not None
    ]
    return sum(values) / len(values) if values else None


def _group_output(group: list[TrialResult] | None) -> str | None:
    if not group:
        return None
    return "\n---\n".join(trial.agent_harness.output for trial in group)


def _group_status(group: list[TrialResult] | None) -> str | None:
    if not group:
        return None
    statuses = list(dict.fromkeys(trial.agent_harness.status for trial in group))
    return statuses[0] if len(statuses) == 1 else "mixed"


def _delta(baseline: float | None, candidate: float | None) -> float | None:
    if baseline is None or candidate is None:
        return None
    return round(candidate - baseline, 6)


def _pass_metric_rows(
    baseline: EvaluationRun,
    baseline_results: list[TrialResult],
    candidate: EvaluationRun,
    candidate_results: list[TrialResult],
) -> list[dict[str, Any]]:
    base_k = run_pass_k(baseline)
    cand_k = run_pass_k(candidate)
    ks = sorted({base_k, cand_k})
    max_k = max(ks)
    if max_k == 0:
        return []
    baseline_metrics = compute_pass_metrics(baseline_results, max_k=max_k)
    candidate_metrics = compute_pass_metrics(candidate_results, max_k=max_k)
    base_by_k = {item.k: item for item in baseline_metrics.pass_metrics}
    cand_by_k = {item.k: item for item in candidate_metrics.pass_metrics}
    rows: list[dict[str, Any]] = []
    for k in ks:
        base = base_by_k.get(k)
        cand = cand_by_k.get(k)
        base_at = base.pass_at_k if base else None
        cand_at = cand.pass_at_k if cand else None
        base_pow = base.pass_pow_k if base else None
        cand_pow = cand.pass_pow_k if cand else None
        rows.append(
            {
                "k": k,
                "baseline_pass_at_k": base_at,
                "candidate_pass_at_k": cand_at,
                "pass_at_k_delta": _delta(base_at, cand_at),
                "baseline_pass_pow_k": base_pow,
                "candidate_pass_pow_k": cand_pow,
                "pass_pow_k_delta": _delta(base_pow, cand_pow),
                "baseline_insufficient_trials": (
                    base.insufficient_trials if base else 0
                ),
                "candidate_insufficient_trials": (
                    cand.insufficient_trials if cand else 0
                ),
            }
        )
    return rows


def compare_runs(
    baseline: EvaluationRun,
    baseline_results: list[TrialResult],
    candidate: EvaluationRun,
    candidate_results: list[TrialResult],
    *,
    score_epsilon: float = 1e-9,
) -> dict[str, Any]:
    """Compare two runs aligned by task_id across all Trials of each Task."""

    baseline_groups = _group_by_task(baseline_results)
    candidate_groups = _group_by_task(candidate_results)
    all_task_ids = list(
        dict.fromkeys([*baseline_groups.keys(), *candidate_groups.keys()])
    )

    task_rows: list[dict[str, Any]] = []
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
                    for trial in baseline_results
                    for metric in trial.metrics
                ),
                *(
                    metric.metric
                    for trial in candidate_results
                    for metric in trial.metrics
                ),
            ]
        )
    )

    for task_id in all_task_ids:
        base_group = baseline_groups.get(task_id)
        cand_group = candidate_groups.get(task_id)
        base_rate = _trial_pass_rate(base_group) if base_group else None
        cand_rate = _trial_pass_rate(cand_group) if cand_group else None
        base_passed = _task_passed(base_group) if base_group else None
        cand_passed = _task_passed(cand_group) if cand_group else None
        base_mean = _mean_trial_score(base_group) if base_group else None
        cand_mean = _mean_trial_score(cand_group) if cand_group else None

        metric_deltas: dict[str, dict[str, Any]] = {}
        for name in metric_names:
            base_score = _mean_metric_score(base_group, name) if base_group else None
            cand_score = _mean_metric_score(cand_group, name) if cand_group else None
            if base_score is None and cand_score is None:
                continue
            metric_deltas[name] = {
                "baseline": base_score,
                "candidate": cand_score,
                "delta": _delta(base_score, cand_score),
            }

        representative = (base_group or cand_group or [None])[0]
        row: dict[str, Any] = {
            "task_id": task_id,
            "baseline_trial_count": len(base_group or []),
            "candidate_trial_count": len(cand_group or []),
            "baseline_trial_pass_rate": base_rate,
            "candidate_trial_pass_rate": cand_rate,
            "trial_pass_rate_delta": _delta(base_rate, cand_rate),
            "baseline_passed": base_passed,
            "candidate_passed": cand_passed,
            "baseline_mean_score": base_mean,
            "candidate_mean_score": cand_mean,
            "mean_score_delta": _delta(base_mean, cand_mean),
            "status": "unchanged",
            "input": representative.task.input if representative else None,
            "expected": representative.task.expected if representative else None,
            "baseline_output": _group_output(base_group),
            "candidate_output": _group_output(cand_group),
            "baseline_status": _group_status(base_group),
            "candidate_status": _group_status(cand_group),
            "metric_deltas": metric_deltas,
        }

        if base_group is None:
            row["status"] = "added"
            added.append(row)
        elif cand_group is None:
            row["status"] = "removed"
            removed.append(row)
        elif base_passed and not cand_passed:
            row["status"] = "regressed"
            regressed.append(row)
        elif not base_passed and cand_passed:
            row["status"] = "improved"
            improved.append(row)
        elif (
            base_rate is not None
            and cand_rate is not None
            and cand_rate < base_rate - score_epsilon
        ):
            row["status"] = "regressed"
            regressed.append(row)
        elif (
            base_rate is not None
            and cand_rate is not None
            and cand_rate > base_rate + score_epsilon
        ):
            row["status"] = "improved"
            improved.append(row)
        else:
            row["status"] = "unchanged"
            unchanged.append(row)
        task_rows.append(row)

    metric_rows = []
    for name in metric_names:
        base_values = [
            metric
            for trial in baseline_results
            for metric in trial.metrics
            if metric.metric == name
        ]
        cand_values = [
            metric
            for trial in candidate_results
            for metric in trial.metrics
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
                "pass_rate_delta": _delta(base_pass, cand_pass),
                "baseline_mean_score": base_mean,
                "candidate_mean_score": cand_mean,
                "mean_score_delta": _delta(base_mean, cand_mean),
            }
        )

    baseline_summary = baseline.summary
    candidate_summary = candidate.summary
    baseline_trial_rate = (
        baseline_summary.pass_rate
        if baseline_summary
        else _trial_pass_rate(baseline_results)
    )
    candidate_trial_rate = (
        candidate_summary.pass_rate
        if candidate_summary
        else _trial_pass_rate(candidate_results)
    )
    baseline_task_rate = (
        baseline_summary.task_pass_rate
        if baseline_summary
        else compute_pass_metrics(baseline_results).task_pass_rate
    )
    candidate_task_rate = (
        candidate_summary.task_pass_rate
        if candidate_summary
        else compute_pass_metrics(candidate_results).task_pass_rate
    )
    baseline_score = baseline_summary.overall_score if baseline_summary else 0.0
    candidate_score = candidate_summary.overall_score if candidate_summary else 0.0
    pass_metrics = _pass_metric_rows(
        baseline, baseline_results, candidate, candidate_results
    )

    return {
        "baseline": {
            "run_id": baseline.id,
            "task_name": baseline.task_name,
            "target_name": baseline.target_name,
            "suite_kind": (
                baseline_summary.kind
                if baseline_summary
                else baseline.config.get("kind", "capability")
            ),
            "trial_pass_rate": baseline_trial_rate,
            "task_pass_rate": baseline_task_rate,
            "overall_score": baseline_score,
            "total": baseline_summary.total if baseline_summary else 0,
        },
        "candidate": {
            "run_id": candidate.id,
            "task_name": candidate.task_name,
            "target_name": candidate.target_name,
            "suite_kind": (
                candidate_summary.kind
                if candidate_summary
                else candidate.config.get("kind", "capability")
            ),
            "trial_pass_rate": candidate_trial_rate,
            "task_pass_rate": candidate_task_rate,
            "overall_score": candidate_score,
            "total": candidate_summary.total if candidate_summary else 0,
        },
        "summary": {
            "trial_pass_rate_delta": round(
                candidate_trial_rate - baseline_trial_rate, 6
            ),
            "task_pass_rate_delta": round(
                candidate_task_rate - baseline_task_rate, 6
            ),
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
        "pass_metrics": pass_metrics,
        "tasks": task_rows,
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
        (
            f"| Suite kind | {md_cell(base.get('suite_kind', 'capability'))} | "
            f"{md_cell(cand.get('suite_kind', 'capability'))} | - |"
        ),
        f"| Agent harness | {md_cell(base['target_name'])} | {md_cell(cand['target_name'])} | - |",
        f"| Trials | {base['total']} | {cand['total']} | - |",
        (
            f"| Trial pass rate | {pct(base['trial_pass_rate'])} | {pct(cand['trial_pass_rate'])} | "
            f"{summary['trial_pass_rate_delta']:+.2%} |"
        ),
        (
            f"| Task pass rate | {pct(base['task_pass_rate'])} | "
            f"{pct(cand['task_pass_rate'])} | {summary['task_pass_rate_delta']:+.2%} |"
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
    ]

    if comparison.get("pass_metrics"):
        lines.extend(
            [
                "## pass@k / pass^k",
                "",
                (
                    "| Metric | Baseline pass@k | Candidate pass@k | Δ pass@k | "
                    "Baseline pass^k | Candidate pass^k | Δ pass^k | "
                    "Insufficient trials (base / cand) |"
                ),
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in comparison["pass_metrics"]:
            lines.append(
                f"| pass@{row['k']} / pass^{row['k']} | "
                f"{optional_pct(row['baseline_pass_at_k'])} | "
                f"{optional_pct(row['candidate_pass_at_k'])} | "
                f"{delta_text(row['pass_at_k_delta'], percent=True)} | "
                f"{optional_pct(row['baseline_pass_pow_k'])} | "
                f"{optional_pct(row['candidate_pass_pow_k'])} | "
                f"{delta_text(row['pass_pow_k_delta'], percent=True)} | "
                f"{row['baseline_insufficient_trials']} / {row['candidate_insufficient_trials']} |"
            )
        lines.append("")

    lines.extend(
        [
            "## Metric deltas",
            "",
            "| Metric | Baseline pass | Candidate pass | Pass delta | Baseline score | Candidate score | Score delta |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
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
            task_id = row["task_id"]
            base_rate = row.get("baseline_trial_pass_rate")
            cand_rate = row.get("candidate_trial_pass_rate")
            lines.append(f"### `{task_id}`")
            lines.append("")
            lines.append(f"- Input: {md_cell(truncate_text(row['input'], 500))}")
            lines.append(
                f"- Expected: `{md_cell(truncate_text(row['expected'], 500))}`"
            )
            lines.append(
                f"- Trial pass rate: "
                f"{pct(base_rate) if base_rate is not None else '-'} "
                f"({row.get('baseline_trial_count', 1)} trials) -> "
                f"{pct(cand_rate) if cand_rate is not None else '-'} "
                f"({row.get('candidate_trial_count', 1)} trials)"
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

    _section("Regressed tasks", comparison["regressed"])
    _section("Improved tasks", comparison["improved"])
    if comparison["added"]:
        _section("Added tasks", comparison["added"])
    if comparison["removed"]:
        _section("Removed tasks", comparison["removed"])

    return "\n".join(lines)
