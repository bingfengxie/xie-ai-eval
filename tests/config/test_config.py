from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import (
    GraderConfig,
    load_suite_config,
    load_suite_config_from_dict,
    redact_config,
)
from com.ai.eval.errors import ConfigError


def _write_config(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_load_yaml_expands_env_and_resolves_paths(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TASK_SUFFIX", "prod")
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: eval-${TASK_SUFFIX}
version: "1.0.0"
tasks:
  - path: data.jsonl
agent_harness:
  type: otel
  otel: {service_name: my-agent}
output_dir: out
""",
    )
    config = load_suite_config(config_path)
    assert config.name == "eval-prod"
    assert config.tasks[0].path == str((tmp_path / "data.jsonl").resolve())
    assert Path(config.output_dir) == (tmp_path / "out").resolve()


def test_env_default_value(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ABSENT_VALUE", raising=False)
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: "${ABSENT_VALUE:-fallback-name}"
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
""",
    )
    assert load_suite_config(config_path).name == "fallback-name"


def test_missing_env_raises(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DEFINITELY_MISSING", raising=False)
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: "${DEFINITELY_MISSING}"
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
""",
    )
    with pytest.raises(ConfigError, match="missing environment"):
        load_suite_config(config_path)


def test_unknown_top_level_key_rejected(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: bad
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
typo_field: true
""",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_legacy_suite_graders_field_rejected(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: legacy
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
graders:
  - {type: state_check, expect: {status: done}}
""",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_missing_config_file_raises() -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_suite_config("/nonexistent/task.yaml")


def test_invalid_yaml_raises(tmp_path: Path) -> None:
    config_path = _write_config(tmp_path / "task.yaml", "name: [unclosed")
    with pytest.raises(ConfigError, match="invalid config syntax"):
        load_suite_config(config_path)


def test_load_from_dict_resolves_relative_paths(tmp_path: Path) -> None:
    config = load_suite_config_from_dict(
        {
            "name": "dict-task",
            "version": "1.0.0",
            "tasks": [{"path": "data.jsonl"}],
            "agent_harness": {"type": "otel"},
            "output_dir": "artifacts",
        },
        base_dir=tmp_path,
    )
    assert config.tasks[0].path == str((tmp_path / "data.jsonl").resolve())
    assert Path(config.output_dir) == (tmp_path / "artifacts").resolve()


def test_budget_validation(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: bad-budget
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
budget: {max_tokens: -5}
""",
    )
    with pytest.raises(ConfigError):
        load_suite_config(config_path)


def test_redact_config_removes_secrets() -> None:
    payload = {
        "api_key": "secret-1",
        "nested": {"password": "secret-2", "model": "gpt"},
        "token": "secret-3",
        "options": {"max_tokens": 10},
        "list": [{"secret": "x"}],
    }
    redacted = redact_config(payload)
    assert redacted["api_key"] == "******"
    assert redacted["nested"]["password"] == "******"
    assert redacted["token"] == "******"
    assert redacted["nested"]["model"] == "gpt"
    assert redacted["options"]["max_tokens"] == 10
    assert redacted["list"][0]["secret"] == "******"


def test_grader_config_common_fields_and_defaults() -> None:
    cfg = GraderConfig(type="state_check", expect={"status": "done"})
    assert cfg.type == "state_check"
    assert cfg.weight == 1.0

    weighted = GraderConfig(
        type="tool_calls", required=[{"tool": "calc"}], weight=2.5
    )
    assert weighted.weight == 2.5


def test_grader_config_rejects_legacy_fields() -> None:
    for payload in [
        {"type": "state_check", "expect": {"a": 1}, "params": {}},
        {"type": "transcript", "max_turns": 1, "threshold": 0.5},
        {"type": "state_check", "expect": {"a": 1}, "assertion_mode": "all"},
        {"type": "state_check", "expect": {"a": 1}, "name": "answer"},
        {"type": "tool_calls", "required": True},
        {
            "type": "llm_rubric",
            "rubric": "x",
            "assertions": [{"name": "structured"}],
        },
    ]:
        with pytest.raises(ValueError):
            GraderConfig.model_validate(payload)


def test_grader_config_rejects_unknown_and_legacy_types() -> None:
    for legacy in [
        "contains",
        "exact_match",
        "regex",
        "json_schema",
        "numeric",
        "retrieval_hit",
        "tool_call",
        "outcome",
        "llm_judge",
        "judge",
    ]:
        with pytest.raises(ValueError, match="unknown grader type"):
            GraderConfig(type=legacy)
