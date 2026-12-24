from __future__ import annotations

import csv
import io
import json

import pytest

from com.ai.eval.domain import (
    Task,
    GraderResult,
    EvaluationRun,
    TrialResult,
    AgentRunResult,
    Transcript,
    TranscriptStep,
)
from com.ai.eval.reporting import (
    MetricMeta,
    build_summary,
    compare_runs,
    export_badcases,
    render_comparison_html,
    render_comparison_markdown,
    render_html,
    render_markdown,
    render_metrics_csv,
    render_trials_csv,
)


def _result(
    sample_id: str,
    passed: bool,
    *,
    output: str | None = None,
    score: float | None = None,
    status: str = "success",
    metric: str = "answer",
) -> TrialResult:
    metric_result = GraderResult(
        grader="contains",
        metric=metric,
        score=(1.0 if passed else 0.0) if score is None else score,
        passed=passed,
        reason="pass" if passed else "missing expected fragment",
        details={"k": "v"},
    )
    return TrialResult(
        task=Task(
            id=sample_id, input=f"input-{sample_id}", expected="expected"
        ),
        agent_harness=AgentRunResult(
            sample_id=sample_id,
            output=output
            if output is not None
            else ("expected" if passed else "wrong"),
            status=status,  # type: ignore[arg-type]
            error="boom" if status == "error" else None,
            latency_ms=5.0,
            total_tokens=3,
            cost_usd=0.001,
            trace=Transcript(final_answer="expected" if passed else "wrong"),
            attempts=1,
        ),
        metrics=[metric_result] if status == "success" else [],
        passed=passed,
    )


def _run(run_id: str, results: list[TrialResult]) -> EvaluationRun:
    summary = build_summary(
        results,
        [MetricMeta(metric="answer", grader="contains")],
        thresholds={"answer": 1.0},
        started_at=100.0,
        finished_at=101.0,
    )
    return EvaluationRun(
        id=run_id,
        task_name="report-task",
        target_name="target-x",
        status="completed",
        started_at=100.0,
        finished_at=101.0,
        config={},
        summary=summary,
    )


def test_render_markdown_includes_metrics_failures_and_alerts() -> None:
    results = [_result("s1", True), _result("s2", False)]
    run = _run("run-1", results)
    markdown = render_markdown(run, results)
    assert "# AI Evaluation Report: report-task" in markdown
    assert "run-1" in markdown
    assert "answer" in markdown
    assert "s2" in markdown
    assert "ALERT" not in markdown  # alert section is sentence case
    assert "Alerts" in markdown
    assert "50.00%" in markdown


def test_render_markdown_renders_trace_steps() -> None:
    result = _result("s1", False)
    result.agent_harness.trace.steps.append(
        TranscriptStep(
            step_id="tool-1",
            kind="TOOL",
            name="create_big_activity_with_products",
            output={"ok": True},
            duration_ms=12.5,
        )
    )
    run = _run("run-trace", [result])
    markdown = render_markdown(run, [result])
    assert "[TOOL] create_big_activity_with_products (12.5 ms)" in markdown


def test_render_html_escapes_model_output() -> None:
    malicious = _result("s1", False, output="<script>alert(1)</script>")
    run = _run("run-1", [malicious])
    rendered = render_html(run, [malicious])
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "<script>alert(1)</script>" not in rendered
    assert "<!doctype html>" in rendered
    assert "report-task" in rendered


def test_render_html_without_summary() -> None:
    run = EvaluationRun(id="r", task_name="t", target_name="x")
    html = render_html(run, [])
    assert "No summary" in html


def test_csv_exports() -> None:
    results = [_result("s1", True), _result("s2", False)]
    samples_csv = render_trials_csv(results)
    rows = list(csv.DictReader(io.StringIO(samples_csv)))
    assert len(rows) == 2
    assert rows[0]["task_id"] == "s1"
    assert rows[0]["trial_index"] == "1"
    assert rows[0]["trial_id"] == "s1#trial-1"
    assert rows[0]["passed"] == "yes"
    assert rows[1]["passed"] == "no"
    assert "answer=0.0000:fail" in rows[1]["metrics"]

    metrics_csv = render_metrics_csv(results)
    metric_rows = list(csv.DictReader(io.StringIO(metrics_csv)))
    assert len(metric_rows) == 2
    assert metric_rows[0]["metric"] == "answer"
    assert json.loads(metric_rows[0]["details"]) == {"k": "v"}


def test_badcase_export_filters_and_limits() -> None:
    results = [
        _result("s1", True),
        _result("s2", False),
        _result("s3", False, status="error"),
    ]
    lines = export_badcases(results).strip().splitlines()
    assert len(lines) == 2
    records = [json.loads(line) for line in lines]
    assert [record["id"] for record in records] == ["s2", "s3"]
    assert records[1]["status"] == "error"
    assert records[0]["failed_metrics"] == ["answer"]
    assert "trace" in records[0]

    limited = export_badcases(results, limit=1).strip().splitlines()
    assert len(limited) == 1
    all_rows = export_badcases(results, include_passed=True).strip().splitlines()
    assert len(all_rows) == 3


def test_compare_runs_classifies_changes() -> None:
    baseline_results = [
        _result("s1", True),
        _result("s2", False),
        _result("s4", False),
    ]
    candidate_results = [
        _result("s1", False),  # regressed
        _result("s2", True, output="<script>alert(2)</script>"),  # improved
        _result("s3", True),  # added
    ]
    baseline = _run("base", baseline_results)
    candidate = _run("cand", candidate_results)
    comparison = compare_runs(baseline, baseline_results, candidate, candidate_results)
    assert comparison["summary"]["regressed_count"] == 1
    assert comparison["summary"]["improved_count"] == 1
    assert comparison["summary"]["added_count"] == 1
    assert comparison["summary"]["removed_count"] == 1
    assert comparison["regressed"][0]["sample_id"] == "s1"
    assert comparison["improved"][0]["sample_id"] == "s2"
    assert comparison["metrics"][0]["pass_rate_delta"] == pytest.approx(1 / 3)
    assert comparison["summary"]["verdict"] == "neutral"

    markdown = render_comparison_markdown(comparison)
    assert "Regressed trials" in markdown
    assert "Improved trials" in markdown
    assert "s1" in markdown

    html_report = render_comparison_html(comparison)
    assert "A/B Comparison" in html_report
    assert "Regressed trials" in html_report
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in html_report
    assert "<script>alert(2)</script>" not in html_report


def test_compare_metric_deltas() -> None:
    baseline_results = [_result("s1", True, score=1.0), _result("s2", True, score=1.0)]
    candidate_results = [
        _result("s1", True, score=0.5),
        _result("s2", False, score=0.2),
    ]
    comparison = compare_runs(
        _run("base", baseline_results),
        baseline_results,
        _run("cand", candidate_results),
        candidate_results,
    )
    metric = comparison["metrics"][0]
    assert metric["baseline_pass_rate"] == 1.0
    assert metric["candidate_pass_rate"] == 0.5
    assert metric["pass_rate_delta"] == -0.5
    assert metric["mean_score_delta"] == -0.65
    assert comparison["regressed"][0]["sample_id"] == "s2"


def test_markdown_handles_no_failures() -> None:
    results = [_result("s1", True)]
    run = _run("run-1", results)
    markdown = render_markdown(run, results)
    assert "All trials passed." in markdown


def test_reports_and_badcases_show_assertions() -> None:
    from com.ai.eval.domain import AssertionResult

    trial = _result("s1", False)
    trial.metrics[0].assertions = [
        AssertionResult(name="Paris", passed=True, score=1.0),
        AssertionResult(name="France", passed=False, score=0.0, reason="missing"),
    ]
    run = _run("run-assert", [trial])

    markdown = render_markdown(run, [trial])
    assert "Assertions" in markdown
    assert "1/2" in markdown
    assert "France" in markdown

    html_report = render_html(run, [trial])
    assert "Assertions" in html_report
    assert "France" in html_report

    metrics_csv = render_metrics_csv([trial])
    row = next(csv.DictReader(io.StringIO(metrics_csv)))
    assert row["assertions_passed"] == "1"
    assert row["assertions_total"] == "2"
    assert "France" in row["assertions"]

    record = json.loads(export_badcases([trial]).strip())
    assert record["failed_assertions"][0]["name"] == "France"
    assert record["metrics"][0]["assertions"][1]["name"] == "France"
