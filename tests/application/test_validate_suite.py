"""Reference solution validation and validate-suite CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from com.ai.eval.agent_harness.http_harness import HttpAgentHarness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.cli import main
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    HttpConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
)
from com.ai.eval.errors import TasksError
from com.ai.eval.storage import PostgresStore
from com.ai.eval.tasks import load_tasks
from tests.support import FixedAgentHarness, write_jsonl


def test_load_tasks_reference_solution_and_rejects_non_object(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "capital?",
                "expected": "Paris",
                "reference_solution": {
                    "output": "Paris",
                    "transcript": {
                        "steps": [
                            {
                                "step_id": "llm-1",
                                "kind": "LLM",
                                "name": "chat",
                                "output": "Paris",
                            }
                        ],
                        "final_answer": "Paris",
                    },
                    "outcome": {"status": "done"},
                },
            },
            {"id": "t2", "kinds": ["capability"], "input": "no ref"},
        ],
    )
    tasks = load_tasks([TasksConfig(path=str(path))], kind="capability")
    assert tasks[0].reference_solution == {
        "output": "Paris",
        "transcript": {
            "steps": [
                {
                    "step_id": "llm-1",
                    "kind": "LLM",
                    "name": "chat",
                    "output": "Paris",
                }
            ],
            "final_answer": "Paris",
        },
        "outcome": {"status": "done"},
    }
    assert tasks[1].reference_solution is None

    bad = write_jsonl(
        tmp_path / "bad.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "reference_solution": ["not", "an", "object"],
            }
        ],
    )
    with pytest.raises(TasksError, match="reference_solution must be an object"):
        load_tasks([TasksConfig(path=str(bad))], kind="capability")


def _suite_config(
    dataset_path: Path,
    graders: list[GraderConfig],
    *,
    environment_type: str = "noop",
) -> EvaluationSuiteConfig:
    return EvaluationSuiteConfig(
        name="reference-suite",
        version="1.0.0",
        tasks=[TasksConfig(path=str(dataset_path))],
        agent_harness=AgentHarnessConfig(
            type="http",
            http=HttpConfig(endpoint="http://127.0.0.1:1"),
        ),
        graders=graders,
        environment={"type": environment_type},
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        scoring=ScoringConfig(mode="binary"),
    )


async def test_validate_suite_consumes_reference_output_transcript_and_outcome(
    tmp_path: Path, monkeypatch
) -> None:
    def must_not_build(self, *args, **kwargs):
        raise AssertionError("validate-suite must not start AgentHarness")

    monkeypatch.setattr(HttpAgentHarness, "__init__", must_not_build)
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "capital?",
                "expected": "Paris",
                "reference_solution": {
                    "output": "Paris",
                    "transcript": {
                        "steps": [
                            {
                                "step_id": "llm-1",
                                "kind": "LLM",
                                "name": "chat",
                                "output": "Paris",
                            }
                        ],
                        "final_answer": "Paris",
                    },
                    "outcome": {"status": "completed"},
                },
            }
        ],
    )
    grader_configs = [
        GraderConfig(type="exact_match", name="text"),
        GraderConfig(
            type="transcript",
            name="process",
            params={"max_turns": 1, "required_tools": []},
        ),
        GraderConfig(
            type="outcome",
            name="state",
            assertions=[
                {
                    "name": "completed",
                    "params": {"type": "jsonpath", "path": "$.status", "equals": "completed"},
                }
            ],
        ),
    ]
    config = _suite_config(
        dataset_path, grader_configs, environment_type="must-not-build"
    )

    outcome = await EvalPlatform.validate_suite(config)

    assert outcome.suite == "reference-suite"
    assert outcome.passed is True
    assert outcome.exit_code == 0
    assert [task.task_id for task in outcome.tasks] == ["t1"]
    task = outcome.tasks[0]
    assert task.status == "passed"
    assert task.validated is True
    assert [metric.metric for metric in task.metrics] == ["text", "process", "state"]
    assert [a.name for a in task.metrics[2].assertions] == ["completed"]
    assert all(
        assertion.passed
        for metric in task.metrics
        for assertion in metric.assertions
    )


async def test_validate_suite_reports_assertion_failure_and_invalid_reference(
    tmp_path: Path,
) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "capital?",
                "expected": "Paris",
                "reference_solution": {
                    "output": "London",
                    "outcome": {"status": "failed"},
                },
            },
            {
                "id": "t2",
                "kinds": ["capability"],
                "input": "broken",
                "expected": "ok",
                "reference_solution": {"outcome": "not-an-object"},
            },
        ],
    )
    grader_configs = [
        GraderConfig(type="exact_match", name="text"),
        GraderConfig(
            type="outcome",
            name="state",
            assertions=[
                {
                    "name": "completed",
                    "params": {"type": "jsonpath", "path": "$.status", "equals": "completed"},
                }
            ],
        ),
    ]
    outcome = await EvalPlatform.validate_suite(_suite_config(dataset_path, grader_configs))

    assert outcome.passed is False
    assert outcome.exit_code == 1
    first, second = outcome.tasks
    assert first.status == "failed"
    assert first.validated is True
    assert all(not metric.passed for metric in first.metrics)
    assert [
        assertion.name
        for metric in first.metrics
        for assertion in metric.assertions
        if not assertion.passed
    ] == ["exact_match", "completed"]
    assert second.status == "failed"
    assert second.validated is False
    assert "outcome" in (second.error or "")
    assert all(metric.passed for metric in first.metrics) is False


async def test_validate_suite_missing_reference_skipped_unless_require_all(
    tmp_path: Path,
) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {"id": "t1", "kinds": ["capability"], "input": "q", "expected": "ok"},
            {
                "id": "t2",
                "kinds": ["capability"],
                "input": "q2",
                "expected": "ok",
                "reference_solution": {"output": "ok"},
            },
        ],
    )
    config = _suite_config(
        dataset_path,
        [GraderConfig(type="exact_match", name="text")],
    )

    default = await EvalPlatform.validate_suite(config)
    assert default.exit_code == 0
    assert [(task.task_id, task.status) for task in default.tasks] == [
        ("t1", "skipped"),
        ("t2", "passed"),
    ]
    assert default.tasks[0].validated is False

    strict = await EvalPlatform.validate_suite(config, require_all=True)
    assert strict.exit_code == 1
    assert strict.passed is False
    assert [(task.task_id, task.status) for task in strict.tasks] == [
        ("t1", "skipped"),
        ("t2", "passed"),
    ]


def _write_cli_config(
    tmp_path: Path,
    rows: list[dict],
    grader: dict | None = None,
) -> Path:
    for row in rows:
        row.setdefault("kinds", ["capability"])
    dataset_path = write_jsonl(tmp_path / "tasks.jsonl", rows)
    config_path = tmp_path / "suite.yaml"
    config_path.write_text(
        yaml.safe_dump(
            {
                "name": "cli-validate-suite",
                "version": "1.0.0",
                "tasks": [{"path": str(dataset_path)}],
                "agent_harness": {"type": "otel"},
                "graders": [grader or {"type": "exact_match", "name": "text"}],
            }
        ),
        encoding="utf-8",
    )
    return config_path


def test_cli_validate_suite_exit_codes_and_output(
    tmp_path: Path, capsys
) -> None:
    passing = _write_cli_config(
        tmp_path / "pass",
        [
            {
                "id": "t1",
                "input": "q",
                "expected": "ok",
                "reference_solution": {"output": "ok"},
            }
        ],
    )
    code = main(
        ["--log-dir", str(tmp_path / "logs"), "validate-suite", "-c", str(passing)]
    )
    output = capsys.readouterr().out
    assert code == 0
    assert "Task t1: PASSED" in output
    assert "Grader text" in output
    assert "exact_match" in output
    assert "Summary: 1 passed, 0 failed, 0 skipped" in output

    failing = _write_cli_config(
        tmp_path / "fail",
        [
            {
                "id": "t1",
                "input": "q",
                "expected": "ok",
                "reference_solution": {"output": "wrong"},
            }
        ],
    )
    code = main(
        ["--log-dir", str(tmp_path / "logs"), "validate-suite", "-c", str(failing)]
    )
    output = capsys.readouterr().out
    assert code == 1
    assert "Task t1: FAILED" in output
    assert "FAIL" in output
    assert "expected one of" in output

    missing = _write_cli_config(
        tmp_path / "missing",
        [{"id": "t1", "input": "q", "expected": "ok"}],
    )
    code = main(
        ["--log-dir", str(tmp_path / "logs"), "validate-suite", "-c", str(missing)]
    )
    output = capsys.readouterr().out
    assert code == 0
    assert "Task t1: SKIPPED" in output
    assert "Summary: 0 passed, 0 failed, 1 skipped" in output

    code = main(
        [
            "--log-dir",
            str(tmp_path / "logs"),
            "validate-suite",
            "-c",
            str(missing),
            "--require-all",
        ]
    )
    output = capsys.readouterr().out
    assert code == 1
    assert "require-all" in output

    code = main(
        [
            "--log-dir",
            str(tmp_path / "logs"),
            "validate-suite",
            "-c",
            str(failing),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["suite"] == "cli-validate-suite"
    assert payload["exit_code"] == 1
    assert payload["tasks"][0]["status"] == "failed"
    assert payload["tasks"][0]["metrics"][0]["assertions"][0][
        "passed"
    ] is False


async def test_normal_run_ignores_reference_solution_and_marks_unvalidated(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "with-ref",
                "kinds": ["capability"],
                "input": "q1",
                "expected": "ok",
                "reference_solution": {"output": "WRONG"},
            },
            {"id": "without-ref", "kinds": ["capability"], "input": "q2", "expected": "ok"},
        ],
    )
    config = EvaluationSuiteConfig(
        name="normal-run-reference",
        version="1.0.0",
        tasks=[TasksConfig(path=str(dataset_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        graders=[GraderConfig(type="exact_match", name="text")],
        scoring=ScoringConfig(mode="binary"),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        output_dir=str(tmp_path / "runs"),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: FixedAgentHarness(output="ok"),
    )
    platform = EvalPlatform(store=store)
    run_id = ""
    try:
        outcome = await platform.run_task(config, output_dir=tmp_path / "runs")
        run_id = outcome.run.id
        assert all(trial.passed for trial in outcome.trials)
        # The reference output "WRONG" was never graded during a normal run.
        assert all(
            trial.metrics[0].assertions[0].passed for trial in outcome.trials
        )
        report_md = Path(outcome.artifacts["report_md"]).read_text()
        report_html = Path(outcome.artifacts["report_html"]).read_text()
        section = report_md.split("## Unvalidated tasks")[1].split("\n## ")[0]
        assert "without-ref" in section
        assert "with-ref" not in section
        assert "Unvalidated tasks" in report_html
        assert "without-ref" in report_html
    finally:
        if run_id:
            store.delete_run(run_id)
