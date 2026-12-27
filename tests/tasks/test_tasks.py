from __future__ import annotations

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


def test_loads_standard_jsonl_ignoring_key_order(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "metadata": {"x": 1},
                "id": "a",
                "input": "hello",
                "expected": "world",
                "kinds": ["capability"],
            },
            {"id": "b", "input": "no id", "kinds": ["regression"]},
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
            {"id": "cap", "input": "q", "kinds": ["capability"]},
            {"id": "reg", "input": "q", "kinds": ["regression"]},
            {"id": "both", "input": "q", "kinds": ["capability", "regression"]},
        ],
    )
    assert [t.id for t in _load(path, kind="capability")] == ["cap", "both"]
    assert [t.id for t in _load(path, kind="regression")] == ["reg", "both"]


def test_kind_filtering_to_zero_tasks_fails_with_kind_message(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [{"id": "cap", "input": "q", "kinds": ["capability"]}],
    )
    with pytest.raises(TasksError, match="kind"):
        _load(path, kind="regression")


def test_duplicate_task_ids_across_files_reports_conflict_and_sources(
    tmp_path: Path,
) -> None:
    first = write_jsonl(
        tmp_path / "a.jsonl",
        [{"id": "dup", "input": "q", "kinds": ["capability"]}],
    )
    second = write_jsonl(
        tmp_path / "b.jsonl",
        [{"id": "dup", "input": "q", "kinds": ["capability"]}],
    )
    with pytest.raises(TasksError, match="dup") as excinfo:
        load_tasks(
            [TasksConfig(path=str(first)), TasksConfig(path=str(second))],
            kind="capability",
        )
    message = str(excinfo.value)
    assert "a.jsonl" in message
    assert "b.jsonl" in message


def test_non_jsonl_file_rejected(tmp_path: Path) -> None:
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
                "graders": [{"type": "contains"}],
                "context": ["ctx"],
            }
        ],
    )
    task = _load(path)[0]
    assert task.reference_solution == {"output": "ok"}
    assert task.graders == [{"type": "contains"}]
    assert task.context == ["ctx"]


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
        [
            {"id": "a", "input": "q", "kinds": ["capability"]},
            {"id": "b", "input": "q", "kinds": ["capability"]},
        ],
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
graders: [{type: contains}]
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
graders: [{type: contains}]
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
graders: [{type: contains}]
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
graders: [{{type: contains}}]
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
            "graders": [{"type": "contains"}],
        }
    )
    assert config.trials.passK == 1
