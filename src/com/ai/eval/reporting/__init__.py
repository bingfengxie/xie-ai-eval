"""Result aggregation, report rendering, comparison and bad-case export."""

from .artifacts import write_comparison_artifacts, write_run_artifacts
from .badcases import export_badcases
from .compare import compare_runs, render_comparison_markdown
from .csv_export import (
    render_metrics_csv,
    render_samples_csv,
    render_trials_csv,
)
from .html import render_comparison_html, render_html
from .markdown import render_markdown
from .summary import (
    MetricMeta,
    build_summary,
    derive_run_status,
    metric_metas_from_config,
)

__all__ = [
    "MetricMeta",
    "build_summary",
    "compare_runs",
    "derive_run_status",
    "export_badcases",
    "metric_metas_from_config",
    "render_comparison_html",
    "render_comparison_markdown",
    "render_html",
    "render_markdown",
    "render_metrics_csv",
    "render_trials_csv",
    "render_samples_csv",
    "write_comparison_artifacts",
    "write_run_artifacts",
]
