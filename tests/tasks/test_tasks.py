from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from com.ai.eval.config import (
    TasksConfig,
    load_suite_config,
    load_suite_config_from_dict,
)
from com.ai.eval.errors import ConfigError, TasksError
from com.ai.eval.tasks import load_tasks, tasks_fingerprint
from tests.support import write_jsonl


def _load(path: Path, *, kind: str = "capability"):
    return load_tasks([TasksConfig(path=str(path))], kind=kind)


def _row(task_id: str, *, kinds: list[str] | None = None, **extra) -> dict:
    row = {
        "id": task_id,
        "input": "q",
        "kinds": kinds or ["capability"],
        "graders": [{"type": "state_check", "expect": {"status": "done"}}],
    }
    row.update(extra)
    return row


def test_loads_standard_jsonl_ignoring_key_order(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "metadata": {"x": 1},
                "graders": [{"type": "transcript", "max_turns": 2}],
                "id": "a",
                "input": "hello",
                "expected": "world",
                "kinds": ["capability"],
            },
            {
                "id": "b",
                "input": "no id",
                "kinds": ["regression"],
                "graders": [{"type": "transcript", "max_turns": 2}],
            },
        ],
    )
    tasks = load_tasks(
        [TasksConfig(path=str(path))], kind="capability"
    )
    assert [task.id for task in tasks] == ["a"]
    assert tasks[0].kinds == ["capability"]
    assert tasks[0].metadata == {"x": 1}


def test_kinds_required_non_empty_valid_and_unique(tmp_path: Path) -> None:
    for kinds, match in [
        (None, "kinds"),
        ([], "kinds"),
        (["smoke"], "kinds"),
        (["capability", "capability"], "duplicate"),
    ]:
        path = write_jsonl(
            tmp_path / f"{match}.jsonl",
            [{"id": "a", "input": "q", "kinds": kinds}],
        )
        with pytest.raises(TasksError, match=match):
            _load(path)


def test_unknown_top_level_task_field_rejected(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [{"id": "a", "input": "q", "kinds": ["capability"], "field_map": {}}],
    )
    with pytest.raises(TasksError, match="unknown field"):
        _load(path)


def test_kind_filtering_selects_matching_tasks(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            _row("cap", kinds=["capability"]),
            _row("reg", kinds=["regression"]),
            _row("both", kinds=["capability", "regression"]),
        ],
    )
    assert [t.id for t in _load(path, kind="capability")] == ["cap", "both"]
    assert [t.id for t in _load(path, kind="regression")] == ["reg", "both"]


def test_kind_filtering_to_zero_tasks_fails_with_kind_message(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [_row("cap", kinds=["capability"])],
    )
    with pytest.raises(TasksError, match="kind"):
        _load(path, kind="regression")


def test_duplicate_task_ids_across_files_reports_conflict_and_sources(
    tmp_path: Path,
) -> None:
    first = write_jsonl(tmp_path / "a.jsonl", [_row("dup")])
    second = write_jsonl(tmp_path / "b.jsonl", [_row("dup")])
    with pytest.raises(TasksError, match="dup") as excinfo:
        load_tasks(
            [TasksConfig(path=str(first)), TasksConfig(path=str(second))],
            kind="capability",
        )
    message = str(excinfo.value)
    assert "a.jsonl" in message
    assert "b.jsonl" in message


def test_loads_standard_json_array(tmp_path: Path) -> None:
    path = tmp_path / "tasks.json"
    path.write_text(
        json.dumps(
            [_row("a"), _row("b", kinds=["capability", "regression"])],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    tasks = _load(path)
    assert [task.id for task in tasks] == ["a", "b"]

    jsonl_path = write_jsonl(tmp_path / "tasks.jsonl", [_row("a"), _row("b")])
    assert tasks_fingerprint(tasks[:1]) == tasks_fingerprint(_load(jsonl_path)[:1])


def test_json_non_array_rejected(tmp_path: Path) -> None:
    path = tmp_path / "tasks.json"
    path.write_text('{"id": "a"}', encoding="utf-8")
    with pytest.raises(TasksError, match="array of tasks"):
        _load(path)


def test_malformed_json_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text('[{"id": "a"', encoding="utf-8")
    with pytest.raises(TasksError, match="invalid JSON"):
        _load(path)


def test_empty_json_array_rejected(tmp_path: Path) -> None:
    path = tmp_path / "tasks.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(TasksError, match="contains no tasks"):
        _load(path)


def test_unsupported_extension_rejected(tmp_path: Path) -> None:
    path = tmp_path / "tasks.yaml"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(TasksError, match=".jsonl"):
        _load(path)


def test_missing_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(TasksError, match="not found"):
        _load(tmp_path / "missing.jsonl")


def test_malformed_jsonl_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"id": "a", "input": "q", "kinds": ["capability"]}\nnot-json\n')
    with pytest.raises(TasksError, match="invalid JSONL"):
        _load(path)


def test_empty_task_file_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.jsonl"
    path.write_text("\n\n", encoding="utf-8")
    with pytest.raises(TasksError, match="contains no tasks"):
        _load(path)


def test_non_object_row_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text("[1]\n", encoding="utf-8")
    with pytest.raises(TasksError, match="not an object"):
        _load(path)


def test_missing_input_rejected(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "bad.jsonl",
        [{"id": "a", "kinds": ["capability"]}],
    )
    with pytest.raises(TasksError, match="missing input"):
        _load(path)


def test_metadata_and_reference_solution_must_be_objects(tmp_path: Path) -> None:
    for field, value, match in [
        ("metadata", [1], "metadata must be an object"),
        ("reference_solution", "nope", "reference_solution must be an object"),
    ]:
        path = write_jsonl(
            tmp_path / f"{field}.jsonl",
            [
                {
                    "id": "a",
                    "input": "q",
                    "kinds": ["capability"],
                    field: value,
                }
            ],
        )
        with pytest.raises(TasksError, match=match):
            _load(path)


def test_reference_solution_and_graders_preserved(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "a",
                "input": "q",
                "kinds": ["capability"],
                "reference_solution": {"output": "ok"},
                "graders": [{"type": "state_check", "expect": {"status": "done"}}],
                "context": ["ctx"],
            }
        ],
    )
    task = _load(path)[0]
    assert task.reference_solution == {"output": "ok"}
    assert [grader.type for grader in task.graders] == ["state_check"]
    assert task.context == ["ctx"]


def test_graders_required_non_empty(tmp_path: Path) -> None:
    for graders in [None, []]:
        path = write_jsonl(
            tmp_path / "tasks.jsonl",
            [_row("a", graders=graders)],
        )
        with pytest.raises(TasksError, match="graders must be a non-empty list"):
            _load(path)


def test_duplicate_grader_types_allowed(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            _row(
                "a",
                graders=[
                    {"type": "transcript", "max_turns": 1},
                    {"type": "transcript", "max_turns": 2},
                ],
            )
        ],
    )
    tasks = _load(path)
    assert [grader.type for grader in tasks[0].graders] == ["transcript", "transcript"]


def test_unknown_grader_type_rejected(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [_row("a", graders=[{"type": "contains"}])],
    )
    with pytest.raises(TasksError, match="unknown grader type"):
        _load(path)


def test_legacy_grader_types_rejected(tmp_path: Path) -> None:
    for legacy in [
        "exact_match",
        "regex",
        "json_schema",
        "numeric",
        "retrieval_hit",
        "tool_call",
        "outcome",
        "llm_judge",
    ]:
        path = write_jsonl(
            tmp_path / f"{legacy}.jsonl",
            [_row("a", graders=[{"type": legacy}])],
        )
        with pytest.raises(TasksError, match="unknown grader type"):
            _load(path)


def test_all_five_grader_types_load(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            _row(
                "a",
                graders=[
                    {"type": "tool_calls", "required": [{"tool": "calc"}]},
                    {"type": "state_check", "expect": {"status": "done"}},
                    {
                        "type": "llm_rubric",
                        "rubric": "inline rubric",
                        "assertions": ["ok"],
                    },
                    {"type": "transcript", "max_turns": 3},
                    {
                        "type": "deterministic_tests",
                        "required": ["test_a.py", "test_b.py"],
                    },
                ],
            )
        ],
    )
    task = _load(path)[0]
    assert [grader.type for grader in task.graders] == [
        "tool_calls",
        "state_check",
        "llm_rubric",
        "transcript",
        "deterministic_tests",
    ]


def test_llm_rubric_resolves_relative_rubric_file(tmp_path: Path) -> None:
    rubric_dir = tmp_path / "prompts"
    rubric_dir.mkdir(parents=True)
    (rubric_dir / "quality.md").write_text("# Quality\nBe accurate.", encoding="utf-8")
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            _row(
                "a",
                graders=[
                    {
                        "type": "llm_rubric",
                        "rubric": "prompts/quality.md",
                        "assertions": ["accurate"],
                    }
                ],
            )
        ],
    )
    task = _load(path)[0]
    assert task.graders[0].rubric == "# Quality\nBe accurate."


def test_llm_rubric_keeps_inline_text_when_file_missing(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            _row(
                "a",
                graders=[
                    {
                        "type": "llm_rubric",
                        "rubric": "be helpful",
                        "assertions": ["helpful"],
                    }
                ],
            )
        ],
    )
    task = _load(path)[0]
    assert task.graders[0].rubric == "be helpful"


def test_tasks_config_rejects_legacy_options(tmp_path: Path) -> None:
    for extra in [
        {"field_map": {}},
        {"format": "json"},
        {"limit": 2},
        {"encoding": "latin-1"},
        {"id_field": "key"},
    ]:
        with pytest.raises(ValidationError):
            TasksConfig(path="tasks.jsonl", **extra)


def test_fingerprint_is_stable_and_sensitive(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [_row("a"), _row("b")],
    )
    first = _load(path)
    second = _load(path)
    assert tasks_fingerprint(first) == tasks_fingerprint(second)
    assert tasks_fingerprint(first[:1]) != tasks_fingerprint(first)


def test_suite_config_requires_version_and_tasks(tmp_path: Path) -> None:
    path = tmp_path / "suite.yaml"
    path.write_text(
        """
name: minimal
version: "1.0.0"
tasks:
  - path: tasks.jsonl
agent_harness: {type: otel}
""",
        encoding="utf-8",
    )
    config = load_suite_config(path)
    assert config.version == "1.0.0"
    assert config.tasks[0].path == str((tmp_path / "tasks.jsonl").resolve())


def test_suite_config_rejects_legacy_fields(tmp_path: Path) -> None:
    base = """
name: legacy
version: "1.0.0"
tasks: [{path: tasks.jsonl}]
agent_harness: {type: otel}
"""
    for legacy in ["dataset: {path: tasks.jsonl}", "tags: [x]", "report: {pass_k: [1]}"]:
        path = tmp_path / "legacy.yaml"
        path.write_text(base + legacy, encoding="utf-8")
        with pytest.raises(ConfigError):
            load_suite_config(path)


def test_suite_config_rejects_scalar_trials_and_validates_pass_k(tmp_path: Path) -> None:
    path = tmp_path / "scalar.yaml"
    path.write_text(
        """
name: scalar
version: "1.0.0"
tasks: [{path: tasks.jsonl}]
agent_harness: {type: otel}
trials: 3
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        load_suite_config(path)

    for value in [0, -1, 1.5, "two"]:
        bad = tmp_path / "bad-trials.yaml"
        bad.write_text(
            f"""
name: bad
version: "1.0.0"
tasks: [{{path: tasks.jsonl}}]
agent_harness: {{type: otel}}
trials: {{passK: {value}}}
""",
            encoding="utf-8",
        )
        with pytest.raises(ConfigError):
            load_suite_config(bad)

    config = load_suite_config_from_dict(
        {
            "name": "default",
            "version": "1.0.0",
            "tasks": [{"path": "tasks.jsonl"}],
            "agent_harness": {"type": "otel"},
        }
    )
    assert config.trials.passK == 1
