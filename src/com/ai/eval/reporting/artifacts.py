"""Filesystem artifact writers for run reports and comparisons."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..domain import EvaluationRun, TrialResult
from .badcases import export_badcases
from .compare import render_comparison_markdown
from .csv_export import render_metrics_csv, render_summary_csv, render_trials_csv
from .html import render_comparison_html, render_html
from .markdown import render_markdown


def write_run_artifacts(
    run: EvaluationRun,
    results: list[TrialResult],
    output_root: str | Path,
) -> dict[str, str]:
    run_dir = Path(output_root).expanduser().resolve() / run.id
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {
        "report_md": run_dir / "report.md",
        "report_html": run_dir / "report.html",
        "trials_csv": run_dir / "trials.csv",
        "metrics_csv": run_dir / "metrics.csv",
        "summary_csv": run_dir / "summary.csv",
        "badcases_jsonl": run_dir / "badcases.jsonl",
    }
    artifacts["report_md"].write_text(render_markdown(run, results), encoding="utf-8")
    artifacts["report_html"].write_text(render_html(run, results), encoding="utf-8")
    artifacts["trials_csv"].write_text(render_trials_csv(results), encoding="utf-8")
    artifacts["metrics_csv"].write_text(render_metrics_csv(results), encoding="utf-8")
    artifacts["summary_csv"].write_text(render_summary_csv(run), encoding="utf-8")
    artifacts["badcases_jsonl"].write_text(export_badcases(results), encoding="utf-8")
    return {name: str(path) for name, path in artifacts.items()}


def write_comparison_artifacts(
    comparison: dict[str, Any],
    output_root: str | Path,
) -> dict[str, str]:
    baseline_id = comparison["baseline"]["run_id"]
    candidate_id = comparison["candidate"]["run_id"]
    out_dir = (
        Path(output_root).expanduser().resolve() / f"{baseline_id}__vs__{candidate_id}"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = out_dir / "comparison.md"
    html_path = out_dir / "comparison.html"
    json_path = out_dir / "comparison.json"
    markdown_path.write_text(render_comparison_markdown(comparison), encoding="utf-8")
    html_path.write_text(render_comparison_html(comparison), encoding="utf-8")
    json_path.write_text(
        json.dumps(comparison, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return {
        "comparison_md": str(markdown_path),
        "comparison_html": str(html_path),
        "comparison_json": str(json_path),
    }
