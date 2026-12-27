"""Resolved-suite seam shared by run_task, validate_suite and reconcile."""

from __future__ import annotations

import json
from pathlib import Path

from com.ai.eval.application.resolved import (
    resolve_suite,
    resolve_suite_from_run,
    suite_config_from_run,
)
from com.ai.eval.config import EvaluationSuiteConfig
from com.ai.eval.domain import AgentRunResult, EvaluationRun, Task, Transcript, TrialResult
from com.ai.eval.tasks import load_tasks, tasks_fingerprint


def _row(task_id: str, *, kinds: list[str] | None = None) -> dict:
    return {
        "id": task_id,
        "input": "q",
        "kinds": kinds or ["capability"],
        "graders": [{"type": "transcript", "max_turns": 2}],
    }


def _config(path: Path, *, kind: str = "capability") -> EvaluationSuiteConfig:
    return EvaluationSuiteConfig.model_validate(
        {
            "name": "resolved",
            "version": "1.0.0",
            "kind": kind,
            "tasks": [{"path": str(path)}],
            "agent_harness": {"type": "otel"},
        }
    )


def _trial(task: Task, index: int = 1) -> TrialResult:
    return TrialResult(
        task=task,
        task_id=task.id,
        trial_index=index,
        trial_id=f"{task.id}#trial-{index}",
        agent_harness=AgentRunResult(
            trial_id=f"{task.id}#trial-{index}",
            status="success",
            output="ok",
            trace=Transcript(final_answer="ok"),
        ),
        metrics=[],
        passed=True,
        score=1.0,
    )


def test_resolve_suite_filters_kinds_and_exposes_fingerprint_and_metrics(
    tmp_path: Path,
) -> None:
    path = tmp_path / "tasks.json"
    path.write_text(
        json.dumps([_row("cap"), _row("reg", kinds=["regression"])]),
        encoding="utf-8",
    )
    config = _config(path)
    suite = resolve_suite(config)

    assert [task.id for task in suite.tasks] == ["cap"]
    assert suite.name == "resolved"
    assert suite.kind == "capability"
    assert suite.fingerprint == tasks_fingerprint(list(suite.tasks))
    assert [meta.metric for meta in suite.metric_metas] == ["transcript"]
    assert [t.id for t in load_tasks(config.tasks, kind=config.kind)] == ["cap"]


def test_resolve_suite_from_run_uses_persisted_tasks_without_task_files(
    tmp_path: Path,
) -> None:
    path = tmp_path / "tasks.jsonl"
    path.write_text(json.dumps(_row("a")) + "\n", encoding="utf-8")
    config = _config(path)
    suite = resolve_suite(config)
    task = suite.tasks[0]
    task_file = tmp_path / "tasks.jsonl"
    task_file.unlink()  # reconcile must not depend on task files still existing

    run = EvaluationRun(
        id="run-1",
        task_name=config.name,
        target_name="act-agent",
        status="pending",
        started_at=1.0,
        config=config.model_dump(mode="json"),
    )
    reloaded = suite_config_from_run(run)
    assert reloaded.name == config.name

    results = [_trial(task, 1), _trial(task, 2)]
    resolved = resolve_suite_from_run(run, results)
    assert [t.id for t in resolved.tasks] == ["a"]
    assert resolved.config.version == "1.0.0"
    assert [meta.metric for meta in resolved.metric_metas] == ["transcript"]
    assert resolved.fingerprint == suite.fingerprint
