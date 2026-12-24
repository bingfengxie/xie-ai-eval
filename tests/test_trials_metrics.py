"""Pure computations for Multi-Trial config and pass@k / pass^k metrics."""

from __future__ import annotations

import pytest

from com.ai.eval.config import (
    ConcurrencyConfig,
    EvaluationSuiteConfig,
    ReportConfig,
    load_suite_config,
)
from com.ai.eval.domain import AgentRunResult, Task, TrialResult
from com.ai.eval.errors import ConfigError
from com.ai.eval.reporting.pass_metrics import (
    compute_pass_metrics,
    pass_at_k,
    pass_pow_k,
)


def _trial(task_id: str, trial_index: int, passed: bool) -> TrialResult:
    task = Task(id=task_id, input="q")
    return TrialResult(
        task=task,
        task_id=task_id,
        trial_index=trial_index,
        trial_id=f"{task_id}#trial-{trial_index}",
        agent_harness=AgentRunResult(sample_id=task_id, output="ok" if passed else "no"),
        passed=passed,
    )


def test_trial_identity_defaults_from_task() -> None:
    trial = TrialResult(
        task=Task(id="t1", input="q"),
        agent_harness=AgentRunResult(sample_id="t1"),
        passed=True,
    )
    assert trial.task_id == "t1"
    assert trial.trial_index == 1
    assert trial.trial_id == "t1#trial-1"


def test_config_trials_report_and_parallel_trials(tmp_path) -> None:
    config = EvaluationSuiteConfig(
        name="multi",
        dataset={"path": "data.jsonl"},
        agent_harness={"type": "otel"},
        graders=[{"type": "contains"}],
    )
    assert config.trials == 1
    assert config.concurrency.parallel_trials is False
    assert config.report.pass_k == []

    path = tmp_path / "suite.yaml"
    path.write_text(
        """
name: multi
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
trials: 3
concurrency: {parallel_trials: true, max_concurrency: 4}
report: {pass_k: [1, 2]}
""",
        encoding="utf-8",
    )
    loaded = load_suite_config(path)
    assert loaded.trials == 3
    assert loaded.concurrency.parallel_trials is True
    assert loaded.report.pass_k == [1, 2]

    bad = tmp_path / "bad.yaml"
    bad.write_text(
        """
name: bad
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
trials: 0
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_suite_config(bad)

    bad_report = tmp_path / "bad-report.yaml"
    bad_report.write_text(
        """
name: bad
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
report: {pass_k: [0]}
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_suite_config(bad_report)


def test_pass_at_k_and_pass_pow_k_combinatorics() -> None:
    assert pass_at_k(3, 1, 1) == pytest.approx(1 / 3)
    assert pass_at_k(3, 1, 2) == pytest.approx(2 / 3)
    assert pass_at_k(3, 2, 2) == pytest.approx(1.0)
    assert pass_at_k(3, 0, 2) == pytest.approx(0.0)
    assert pass_at_k(2, 2, 3) is None

    assert pass_pow_k(3, 2, 1) == pytest.approx(2 / 3)
    assert pass_pow_k(3, 2, 2) == pytest.approx(1 / 3)
    assert pass_pow_k(3, 1, 2) == pytest.approx(0.0)
    assert pass_pow_k(2, 2, 3) is None


def test_compute_pass_metrics_with_insufficient_trials() -> None:
    trials = [
        _trial("t1", 1, True),
        _trial("t1", 2, True),
        _trial("t1", 3, False),
        _trial("t2", 1, False),
        _trial("t2", 2, False),
        _trial("t3", 1, True),
    ]
    summary = compute_pass_metrics(trials, max_k=3)

    assert summary.task_count == 3
    assert summary.task_passed == 1
    assert summary.task_pass_rate == pytest.approx(1 / 3)

    by_k = {item.k: item for item in summary.pass_metrics}
    assert by_k[1].evaluated_tasks == 3
    assert by_k[1].insufficient_trials == 0
    assert by_k[1].pass_at_k == pytest.approx((2 / 3 + 0.0 + 1.0) / 3)
    assert by_k[1].pass_pow_k == pytest.approx((2 / 3 + 0.0 + 1.0) / 3)

    assert by_k[2].evaluated_tasks == 2
    assert by_k[2].insufficient_trials == 1
    assert by_k[2].pass_at_k == pytest.approx(0.5)
    assert by_k[2].pass_pow_k == pytest.approx((1 / 3 + 0.0) / 2)

    assert by_k[3].evaluated_tasks == 1
    assert by_k[3].insufficient_trials == 2
    assert by_k[3].pass_at_k == pytest.approx(1.0)
    assert by_k[3].pass_pow_k == pytest.approx(0.0)
