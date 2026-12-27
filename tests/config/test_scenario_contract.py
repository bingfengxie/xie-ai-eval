"""Scenario configuration contract: every shipped act_agent config must load.

These tests walk ``scenarios/act_agent`` dynamically so a drifted suite,
``tasks.jsonl`` or rubric file fails the build instead of surfacing at run
time.  They exercise the configuration/Task loading seam only (no Agent
harness, no Environment, no network).
"""

from __future__ import annotations

from pathlib import Path

from com.ai.eval.config import GRADER_TYPES, load_suite_config
from com.ai.eval.tasks import load_tasks

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCENARIO_ROOT = _REPO_ROOT / "scenarios" / "act_agent"


def _suite_paths() -> list[Path]:
    paths = sorted((_SCENARIO_ROOT / "suites").glob("*.yaml"))
    assert paths, "no scenario suite YAML files found"
    return paths


def _loaded_tasks():
    for suite_path in _suite_paths():
        config = load_suite_config(suite_path)
        tasks = load_tasks(config.tasks, kind=config.kind)
        yield suite_path, config, tasks


def test_every_scenario_suite_declares_version_tasks_and_pass_k() -> None:
    for _, config, _ in _loaded_tasks():
        assert isinstance(config.version, str) and config.version.strip()
        assert config.kind in ("capability", "regression")
        assert config.tasks
        assert all(task.path.endswith(".jsonl") for task in config.tasks)
        assert config.trials.passK >= 1


def test_every_scenario_suite_loads_tasks_after_kind_filtering() -> None:
    for suite_path, config, tasks in _loaded_tasks():
        assert tasks, f"{suite_path.name} produced no tasks for kind {config.kind}"
        assert all(config.kind in task.kinds for task in tasks)


def test_every_scenario_task_has_inline_graders_with_valid_types() -> None:
    for suite_path, _, tasks in _loaded_tasks():
        for task in tasks:
            assert task.graders, f"{task.id} has no graders"
            assert all(
                grader.type in GRADER_TYPES for grader in task.graders
            ), f"{task.id} uses an unknown grader type"
            names = [grader.effective_name() for grader in task.graders]
            assert len(set(names)) == len(names), f"{task.id} has duplicate grader names"


def test_every_scenario_tool_calls_grader_declares_required_tools() -> None:
    for suite_path, _, tasks in _loaded_tasks():
        for task in tasks:
            for grader in task.graders:
                if grader.type != "tool_calls":
                    continue
                assert grader.required
                for item in grader.required:
                    assert isinstance(item.get("tool"), str) and item["tool"].strip()


def test_every_scenario_llm_rubric_resolves_rubric_file_relative_to_tasks() -> None:
    rubric_file = _SCENARIO_ROOT / "prompts" / "final_answer_quality.md"
    expected = rubric_file.read_text(encoding="utf-8")
    assert expected.strip()

    for suite_path, _, tasks in _loaded_tasks():
        for task in tasks:
            for grader in task.graders:
                if grader.type != "llm_rubric":
                    continue
                assert grader.rubric == expected, (
                    f"{task.id} rubric was not resolved to the rubric file content"
                )
                assert grader.assertions
