"""Multi-Trial summary, report artifacts and badcases identity."""

from __future__ import annotations

import csv
import io
import json

import pytest

from com.ai.eval.domain import AgentRunResult, EvaluationRun, Task, TrialResult
from com.ai.eval.reporting import (
    export_badcases,
    render_html,
    render_markdown,
    render_metrics_csv,
    render_trials_csv,
)
from com.ai.eval.reporting import build_summary
from com.ai.eval.reporting.artifacts import write_run_artifacts


def _trial(task_id: str, trial_index: int, passed: bool) -> TrialResult:
    return TrialResult(
        task=Task(id=task_id, input="q", expected="ok"),
        task_id=task_id,
        trial_index=trial_index,
        trial_id=f"{task_id}#trial-{trial_index}",
        agent_harness=AgentRunResult(
            sample_id=task_id,
            output="ok" if passed else "bad",
            status="success",
        ),
        passed=passed,
        score=1.0 if passed else 0.0,
    )


def _run(results: list[TrialResult], *, config: dict | None = None) -> EvaluationRun:
    summary = build_summary(results, [])
    return EvaluationRun(
        id="run-trials",
        task_name="suite",
        target_name="harness",
        status="completed",
        config=config or {},
        summary=summary,
    )


async def test_summary_includes_task_and_pass_metrics() -> None:
    results = [
        _trial("t1", 1, True),
        _trial("t1", 2, True),
        _trial("t1", 3, False),
        _trial("t2", 1, False),
        _trial("t2", 2, False),
    ]
    run = _run(results)
    summary = run.summary
    assert summary is not None
    assert summary.total == 5
    assert summary.task_count == 2
    assert summary.task_passed == 0
    assert summary.task_pass_rate == 0.0
    by_k = {item.k: item for item in summary.pass_metrics}
    assert set(by_k) == {1, 2, 3}
    assert by_k[1].pass_at_k == pytest.approx(1 / 3)
    assert by_k[1].pass_pow_k == pytest.approx(1 / 3)
    assert by_k[2].insufficient_trials == 0
    assert by_k[3].insufficient_trials == 1


async def test_markdown_html_show_pass_metrics_and_respect_report_pass_k() -> None:
    results = [
        _trial("t1", 1, True),
        _trial("t1", 2, True),
    ]
    run = _run(results)
    markdown = render_markdown(run, results)
    assert "Task pass rate" in markdown
    assert "pass@1" in markdown
    assert "pass^1" in markdown
    assert "pass@2" in markdown

    html = render_html(run, results)
    assert "Task pass rate" in html
    assert "pass@1" in html
    assert "pass@2" in html

    filtered_run = _run(results, config={"report": {"pass_k": [1]}})
    filtered = render_markdown(filtered_run, results)
    assert "pass@1" in filtered
    assert "pass@2" not in filtered


async def test_csv_and_badcase_include_trial_identity(tmp_path) -> None:
    results = [_trial("t1", 2, False)]
    rows = list(csv.DictReader(io.StringIO(render_trials_csv(results))))
    assert rows[0]["task_id"] == "t1"
    assert rows[0]["trial_index"] == "2"
    assert rows[0]["trial_id"] == "t1#trial-2"
    assert rows[0]["score"] == "0.000000"

    metric_rows = list(csv.DictReader(io.StringIO(render_metrics_csv(results))))
    # no metrics on this fixture; add a minimal metric via another trial path below
    assert metric_rows == []

    record = json.loads(export_badcases(results).strip())
    assert record["task_id"] == "t1"
    assert record["trial_index"] == 2
    assert record["trial_id"] == "t1#trial-2"
    assert record["score"] == 0.0

    run = _run(results)
    artifacts = write_run_artifacts(run, results, tmp_path)
    assert "trials_csv" in artifacts
    assert not any(key == "samples_csv" for key in artifacts)
    assert any(path.endswith("trials.csv") for path in artifacts.values())
