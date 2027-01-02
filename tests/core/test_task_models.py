from __future__ import annotations

import pytest

from com.ai.eval.core.task_models import parse_scoring, validate_task
from com.ai.eval.errors import ConfigError, TasksError


def base_task(**overrides):
    task = {
        "id": "t1",
        "kinds": ["capability"],
        "input": "hello",
        "graders": {
            "items": [
                {"type": "response_check", "checks": [{"path": "$.ok", "value": True}]}
            ]
        },
    }
    task.update(overrides)
    return task


def test_default_scoring_is_hybrid_threshold_one():
    task = validate_task(base_task())
    assert task["graders"]["scoring"] == {"mode": "hybrid", "threshold": 1.0}
    assert task["graders"]["items"][0]["weight"] == 1.0
    assert task["confirmation"] is None


def test_confirmation_string_and_list():
    assert validate_task(base_task(confirmation="确认"))["confirmation"] == ["确认"]
    assert validate_task(base_task(confirmation=["确认", "继续"]))["confirmation"] == ["确认", "继续"]
    with pytest.raises(TasksError):
        validate_task(base_task(confirmation=[]))
    with pytest.raises(TasksError):
        validate_task(base_task(confirmation=[""]))


def test_unknown_task_field_rejected():
    for field in ("expected", "context", "metadata", "reference_solution"):
        with pytest.raises(TasksError):
            validate_task(base_task(**{field: "x"}))


def test_kinds_rules():
    with pytest.raises(TasksError):
        validate_task(base_task(kinds=[]))
    with pytest.raises(TasksError):
        validate_task(base_task(kinds=["capability", "capability"]))
    with pytest.raises(TasksError):
        validate_task(base_task(kinds=["bad"]))


def test_grader_common_rules():
    with pytest.raises(TasksError):
        validate_task(
            base_task(
                graders={
                    "items": [
                        {"type": "response_check", "mandatory": True, "checks": [{"path": "$.a", "value": 1}]}
                    ]
                }
            )
        )
    with pytest.raises(TasksError):
        validate_task(
            base_task(
                graders={
                    "items": [
                        {"type": "response_check", "weight": 0, "checks": [{"path": "$.a", "value": 1}]}
                    ]
                }
            )
        )


def test_duplicate_grader_type_rejected():
    with pytest.raises(TasksError):
        validate_task(
            base_task(
                graders={
                    "items": [
                        {"type": "transcript", "max_turns": 2},
                        {"type": "transcript", "max_turns": 3},
                    ]
                }
            )
        )


def test_grader_specific_validations():
    # tool_calls
    with pytest.raises(TasksError):
        validate_task(base_task(graders={"items": [{"type": "tool_calls", "required": []}]}))
    task = validate_task(
        base_task(
            graders={
                "items": [
                    {"type": "tool_calls", "weight": 3, "required": [{"tool": "a", "params": {"x": 1}}]}
                ]
            }
        )
    )
    assert task["graders"]["items"][0]["required"] == [{"tool": "a", "params": {"x": 1}}]
    # llm_rubric
    with pytest.raises(TasksError):
        validate_task(base_task(graders={"items": [{"type": "llm_rubric", "rubric": "r", "assertions": []}]}))
    # state_check
    with pytest.raises(TasksError):
        validate_task(base_task(graders={"items": [{"type": "state_check", "sources": []}]}))
    with pytest.raises(TasksError):
        validate_task(
            base_task(
                graders={
                    "items": [
                        {
                            "type": "state_check",
                            "sources": [{"source": {"type": "ftp"}, "checks": [{"path": "$.a", "value": 1}]}],
                        }
                    ]
                }
            )
        )
    # transcript
    with pytest.raises(TasksError):
        validate_task(base_task(graders={"items": [{"type": "transcript", "max_turns": -1}]}))
    with pytest.raises(TasksError):
        validate_task(base_task(graders={"items": [{"type": "transcript"}]}))
    # deterministic_tests
    with pytest.raises(TasksError):
        validate_task(
            base_task(graders={"items": [{"type": "deterministic_tests", "required": ["a.txt"]}]}),
            files={"a.txt": "x"},
        )
    with pytest.raises(TasksError):
        validate_task(
            base_task(graders={"items": [{"type": "deterministic_tests", "required": ["a.py"]}]}),
            files={},
        )
    ok = validate_task(
        base_task(graders={"items": [{"type": "deterministic_tests", "required": ["a.py"]}]}),
        files={"a.py": "def check(ctx): return {'code': 0, 'msg': 'ok'}"},
    )
    assert ok["graders"]["items"][0]["required"] == ["a.py"]


def test_rubric_attachment_path_validation():
    raw = base_task(
        graders={"items": [{"type": "llm_rubric", "rubric": "prompts/r.md", "assertions": ["ok"]}]}
    )
    with pytest.raises(TasksError):
        validate_task(raw, files={})
    ok = validate_task(raw, files={"prompts/r.md": "rubric text"})
    assert ok["graders"]["items"][0]["rubric"] == "prompts/r.md"
    inline = base_task(
        graders={"items": [{"type": "llm_rubric", "rubric": "Be helpful and concise.", "assertions": ["ok"]}]}
    )
    validate_task(inline, files={})
    no_rubric = base_task(
        graders={"items": [{"type": "llm_rubric", "assertions": ["ok"]}]}
    )
    ok = validate_task(no_rubric, files={})
    assert "rubric" not in ok["graders"]["items"][0]
    with pytest.raises(TasksError):
        validate_task(
            base_task(graders={"items": [{"type": "llm_rubric", "rubric": "  ", "assertions": ["ok"]}]}),
            files={},
        )


def test_scoring_validation():
    assert parse_scoring(None) == {"mode": "hybrid", "threshold": 1.0}
    assert parse_scoring({"mode": "binary", "threshold": 0.5}) == {"mode": "binary"}
    assert parse_scoring({"mode": "weighted", "threshold": 0.8}) == {"mode": "weighted", "threshold": 0.8}
    with pytest.raises(ConfigError):
        parse_scoring({"mode": "weighted"})
    with pytest.raises(ConfigError):
        parse_scoring({"threshold": 1.5})
    with pytest.raises(ConfigError):
        parse_scoring({"mode": "bad"})
