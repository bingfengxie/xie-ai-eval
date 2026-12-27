"""Suite kind, capability/regression alerts, reports and multi-trial compare."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest
import yaml

from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
    load_suite_config,
)
from com.ai.eval.domain import (
    AgentRunResult,
    EvaluationRun,
    GraderResult,
    Task,
    TrialResult,
)
from com.ai.eval.errors import ConfigError
from com.ai.eval.reporting import (
    MetricMeta,
    build_summary,
    compare_runs,
    render_comparison_html,
    render_comparison_markdown,
    render_html,
    render_markdown,
)
from com.ai.eval.reporting.artifacts import write_run_artifacts
from com.ai.eval.storage import PostgresStore
from tests.support import FixedAgentHarness, write_jsonl


def _trial(
    task_id: str,
    trial_index: int,
    passed: bool,
    *,
    score: float | None = None,
    metric: str = "answer",
) -> TrialResult:
    metric_result = GraderResult(
        grader="contains",
        metric=metric,
        score=(1.0 if passed else 0.0) if score is None else score,
        passed=passed,
        reason="pass" if passed else "fail",
    )
    return TrialResult(
        task=Task(id=task_id, input=f"q-{task_id}", expected="ok"),
        task_id=task_id,
        trial_index=trial_index,
        trial_id=f"{task_id}#trial-{trial_index}",
        agent_harness=AgentRunResult(
            trial_id=f"{task_id}#trial-{trial_index}",
            output="ok" if passed else "bad",
            status="success",
        ),
        metrics=[metric_result],
        passed=passed,
        score=metric_result.score,
    )


def _run(
    run_id: str,
    results: list[TrialResult],
    *,
    kind: str = "capability",
    pass_k: int = 1,
) -> EvaluationRun:
    summary = build_summary(
        results,
        [MetricMeta(metric="answer", grader="contains")],
        kind=kind,
    )
    return EvaluationRun(
        id=run_id,
        task_name="suite",
        target_name="harness",
        status="completed",
        config={"kind": kind, "trials": {"passK": pass_k}},
        summary=summary,
    )


def test_suite_kind_config_default_yaml_and_validation(tmp_path: Path) -> None:
    config = EvaluationSuiteConfig(
        name="kind",
        version="1.0.0",
        tasks=[{"path": "data.jsonl"}],
        agent_harness={"type": "otel"},
        graders=[{"type": "contains"}],
    )
    assert config.kind == "capability"

    path = tmp_path / "suite.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "name": "reg",
                "version": "1.0.0",
                "kind": "regression",
                "tasks": [{"path": "data.jsonl"}],
                "agent_harness": {"type": "otel"},
                "graders": [{"type": "contains"}],
            }
        ),
        encoding="utf-8",
    )
    assert load_suite_config(path).kind == "regression"

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        yaml.safe_dump(
            {
                "name": "bad",
                "version": "1.0.0",
                "kind": "smoke",
                "tasks": [{"path": "data.jsonl"}],
                "agent_harness": {"type": "otel"},
                "graders": [{"type": "contains"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_suite_config(bad)


def test_summary_kind_and_regression_default_alert_thresholds() -> None:
    failing = [
        _trial("t1", 1, True),
        _trial("t1", 2, False),
        _trial("t2", 1, False),
    ]
    metas = [MetricMeta(metric="answer", grader="contains")]

    capability = build_summary(failing, metas)
    assert capability.kind == "capability"
    assert capability.alerts == []

    regression = build_summary(failing, metas, kind="regression")
    assert regression.kind == "regression"
    assert [(alert.metric, alert.threshold) for alert in regression.alerts] == [
        ("overall_pass_rate", 1.0)
    ]
    assert regression.alerts[0].actual == pytest.approx(1 / 3)

    passing = [_trial("t1", 1, True)]
    assert build_summary(passing, metas, kind="regression").alerts == []

    explicit = build_summary(
        failing,
        metas,
        kind="regression",
        thresholds={"answer": 0.5},
    )
    assert {alert.metric for alert in explicit.alerts} == {"answer"}


def test_reports_and_summary_csv_present_kind_and_new_metrics(tmp_path: Path) -> None:
    results = [
        _trial("t1", 1, True),
        _trial("t1", 2, False),
        _trial("t2", 1, True),
    ]
    run = _run("run-kind", results, kind="regression")
    markdown = render_markdown(run, results)
    html_report = render_html(run, results)
    assert "Suite kind" in markdown
    assert "regression" in markdown
    assert "Trial pass rate" in markdown
    assert "pass@1" in markdown
    assert "Suite kind" in html_report
    assert "regression" in html_report
    assert "Trial pass rate" in html_report

    artifacts = write_run_artifacts(run, results, tmp_path)
    assert "summary_csv" in artifacts
    summary_rows = list(
        csv.DictReader(io.StringIO(Path(artifacts["summary_csv"]).read_text()))
    )
    assert len(summary_rows) == 1
    row = summary_rows[0]
    assert row["suite_kind"] == "regression"
    assert row["trial_count"] == "3"
    assert row["trial_pass_rate"] == "0.666667"
    assert row["task_count"] == "2"
    assert row["task_pass_rate"] == "0.500000"
    assert row["pass_at_k_1"] == "0.750000"
    assert row["pass_pow_k_1"] == "0.750000"
    assert "pass_at_k_2" not in row
    assert "pass_pow_k_2" not in row


def test_compare_aligns_multi_trial_results_by_task_id() -> None:
    baseline_results = [
        _trial("t1", 1, True),
        _trial("t1", 2, True),
        _trial("t1", 3, False),
        _trial("t2", 1, True),
        _trial("t2", 2, True),
    ]
    candidate_results = [
        _trial("t1", 1, True),
        _trial("t1", 2, False),
        _trial("t1", 3, False),
        _trial("t2", 1, False),
        _trial("t2", 2, False),
    ]
    comparison = compare_runs(
        _run("base", baseline_results, kind="regression", pass_k=2),
        baseline_results,
        _run("cand", candidate_results, kind="regression", pass_k=2),
        candidate_results,
    )

    assert [row["task_id"] for row in comparison["tasks"]] == ["t1", "t2"]
    by_task = {row["task_id"]: row for row in comparison["tasks"]}
    assert by_task["t1"]["baseline_trial_count"] == 3
    assert by_task["t1"]["candidate_trial_count"] == 3
    assert by_task["t1"]["baseline_trial_pass_rate"] == pytest.approx(2 / 3)
    assert by_task["t1"]["candidate_trial_pass_rate"] == pytest.approx(1 / 3)
    assert by_task["t1"]["trial_pass_rate_delta"] == pytest.approx(-1 / 3)
    assert by_task["t1"]["status"] == "regressed"
    assert by_task["t2"]["status"] == "regressed"
    assert comparison["summary"]["regressed_count"] == 2

    assert comparison["baseline"]["suite_kind"] == "regression"
    assert comparison["candidate"]["suite_kind"] == "regression"
    assert comparison["baseline"]["trial_pass_rate"] == pytest.approx(4 / 5)
    assert comparison["candidate"]["trial_pass_rate"] == pytest.approx(1 / 5)
    assert comparison["summary"]["trial_pass_rate_delta"] == pytest.approx(-0.6)

    pass_by_k = {row["k"]: row for row in comparison["pass_metrics"]}
    assert set(pass_by_k) == {2}
    assert pass_by_k[2]["baseline_pass_at_k"] == pytest.approx(1.0)
    assert pass_by_k[2]["candidate_pass_at_k"] == pytest.approx(1 / 3)
    assert pass_by_k[2]["pass_at_k_delta"] == pytest.approx(-2 / 3)
    assert pass_by_k[2]["baseline_pass_pow_k"] == pytest.approx(2 / 3)
    assert pass_by_k[2]["candidate_pass_pow_k"] == pytest.approx(0.0)
    assert pass_by_k[2]["pass_pow_k_delta"] == pytest.approx(-2 / 3)

    markdown = render_comparison_markdown(comparison)
    html_report = render_comparison_html(comparison)
    assert "Trial pass rate" in markdown
    assert "pass@k / pass^k" in markdown
    assert "pass@2" in markdown
    assert "Trial pass rate" in html_report
    assert "pass@k / pass^k" in html_report
    assert "pass@2" in html_report


def test_compare_shows_each_runs_own_pass_k() -> None:
    baseline_results = [_trial("t1", 1, True)]
    candidate_results = [_trial("t1", 1, True), _trial("t1", 2, False)]
    comparison = compare_runs(
        _run("base", baseline_results, pass_k=1),
        baseline_results,
        _run("cand", candidate_results, pass_k=2),
        candidate_results,
    )
    pass_by_k = {row["k"]: row for row in comparison["pass_metrics"]}
    assert set(pass_by_k) == {1, 2}
    assert pass_by_k[1]["baseline_pass_at_k"] == pytest.approx(1.0)
    assert pass_by_k[1]["candidate_pass_at_k"] == pytest.approx(0.5)
    assert pass_by_k[2]["baseline_pass_at_k"] == pytest.approx(0.0)
    assert pass_by_k[2]["baseline_insufficient_trials"] == 1
    assert pass_by_k[2]["candidate_pass_at_k"] == pytest.approx(1.0)


async def test_platform_regression_alert_and_report_artifacts(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [{"id": "t1", "input": "q", "expected": "ok", "kinds": ["regression"]}],
    )
    config = EvaluationSuiteConfig(
        name="regression-suite",
        version="1.0.0",
        kind="regression",
        tasks=[TasksConfig(path=str(dataset_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        graders=[GraderConfig(type="contains", name="answer", params={"expected": "ok"})],
        scoring=ScoringConfig(mode="binary"),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        output_dir=str(tmp_path / "runs"),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: FixedAgentHarness(output="bad"),
    )
    platform = EvalPlatform(store=store)
    run_id = ""
    try:
        outcome = await platform.run_task(config, output_dir=tmp_path / "runs")
        run_id = outcome.run.id
        summary = outcome.run.summary
        assert summary is not None
        assert summary.kind == "regression"
        assert [(alert.metric, alert.threshold) for alert in summary.alerts] == [
            ("overall_pass_rate", 1.0)
        ]
        persisted = store.get_run(run_id)
        assert persisted is not None and persisted.summary is not None
        assert persisted.summary.kind == "regression"
        assert persisted.summary.alerts[0].metric == "overall_pass_rate"

        report_md = Path(outcome.artifacts["report_md"]).read_text()
        report_html = Path(outcome.artifacts["report_html"]).read_text()
        summary_csv = Path(outcome.artifacts["summary_csv"]).read_text()
        assert "Suite kind" in report_md and "regression" in report_md
        assert "Suite kind" in report_html and "regression" in report_html
        row = next(csv.DictReader(io.StringIO(summary_csv)))
        assert row["suite_kind"] == "regression"
    finally:
        if run_id:
            store.delete_run(run_id)


async def test_platform_compare_uses_stored_multi_trial_runs(
    store: PostgresStore, tmp_path: Path
) -> None:
    baseline_results = [
        _trial("t1", 1, True),
        _trial("t1", 2, False),
    ]
    candidate_results = [
        _trial("t1", 1, False),
        _trial("t1", 2, False),
    ]
    base = _run("compare-base", baseline_results, kind="regression")
    cand = _run("compare-cand", candidate_results, kind="regression")
    store.save_run(base, baseline_results)
    store.save_run(cand, candidate_results)
    platform = EvalPlatform(store=store)
    try:
        comparison, artifacts = platform.compare(
            "compare-base", "compare-cand", output_dir=tmp_path / "comparisons"
        )
        assert comparison["summary"]["trial_pass_rate_delta"] == pytest.approx(-0.5)
        assert comparison["pass_metrics"][0]["pass_at_k_delta"] == pytest.approx(-0.5)
        assert "comparison_json" in artifacts
        payload = json.loads(Path(artifacts["comparison_json"]).read_text())
        assert payload["tasks"][0]["task_id"] == "t1"
    finally:
        store.delete_run("compare-base")
        store.delete_run("compare-cand")
