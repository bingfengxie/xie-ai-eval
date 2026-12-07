from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import (
    EvaluatorConfig,
    load_task_config,
    load_task_config_from_dict,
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
dataset:
  path: data.jsonl
target:
  type: model
  provider: offline
evaluators:
  - type: contains
output_dir: out
""",
    )
    config = load_task_config(config_path)
    assert config.name == "eval-prod"
    assert config.dataset.path == str((tmp_path / "data.jsonl").resolve())
    assert Path(config.output_dir) == (tmp_path / "out").resolve()


def test_env_default_value(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ABSENT_VALUE", raising=False)
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: "${ABSENT_VALUE:-fallback-name}"
dataset: {path: data.jsonl}
target: {type: model, provider: offline}
evaluators: [{type: contains}]
""",
    )
    assert load_task_config(config_path).name == "fallback-name"


def test_missing_env_raises(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("DEFINITELY_MISSING", raising=False)
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: "${DEFINITELY_MISSING}"
dataset: {path: data.jsonl}
target: {type: model, provider: offline}
evaluators: [{type: contains}]
""",
    )
    with pytest.raises(ConfigError, match="missing environment"):
        load_task_config(config_path)


def test_unknown_top_level_key_rejected(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: bad
dataset: {path: data.jsonl}
target: {type: model, provider: offline}
evaluators: [{type: contains}]
typo_field: true
""",
    )
    with pytest.raises(ConfigError, match="invalid task config"):
        load_task_config(config_path)


def test_duplicate_evaluator_names_rejected(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: dup
dataset: {path: data.jsonl}
target: {type: model, provider: offline}
evaluators:
  - {type: contains}
  - {type: contains}
""",
    )
    with pytest.raises(ConfigError, match="duplicate evaluator"):
        load_task_config(config_path)


def test_rag_requires_retriever(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: rag
dataset: {path: data.jsonl}
target: {type: rag, provider: offline}
evaluators: [{type: contains}]
""",
    )
    with pytest.raises(ConfigError, match="retriever"):
        load_task_config(config_path)


def test_missing_config_file_raises() -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_task_config("/nonexistent/task.yaml")


def test_invalid_yaml_raises(tmp_path: Path) -> None:
    config_path = _write_config(tmp_path / "task.yaml", "name: [unclosed")
    with pytest.raises(ConfigError, match="invalid config syntax"):
        load_task_config(config_path)


def test_load_from_dict_resolves_relative_paths(tmp_path: Path) -> None:
    config = load_task_config_from_dict(
        {
            "name": "dict-task",
            "dataset": {"path": "data.jsonl"},
            "target": {"type": "model", "provider": "offline"},
            "evaluators": [{"type": "contains"}],
            "output_dir": "artifacts",
        },
        base_dir=tmp_path,
    )
    assert config.dataset.path == str((tmp_path / "data.jsonl").resolve())
    assert Path(config.output_dir) == (tmp_path / "artifacts").resolve()


def test_budget_validation(tmp_path: Path) -> None:
    config_path = _write_config(
        tmp_path / "task.yaml",
        """
name: bad-budget
dataset: {path: data.jsonl}
target: {type: model, provider: offline}
evaluators: [{type: contains}]
budget: {max_tokens: -5}
""",
    )
    with pytest.raises(ConfigError):
        load_task_config(config_path)


def test_redact_config_removes_secrets() -> None:
    payload = {
        "api_key": "secret-1",
        "nested": {"password": "secret-2", "model": "gpt"},
        "token": "secret-3",
        "options": {"max_tokens": 10},
        "list": [{"secret": "x"}],
    }
    redacted = redact_config(payload)
    assert redacted["api_key"] == "***redacted***"
    assert redacted["nested"]["password"] == "***redacted***"
    assert redacted["token"] == "***redacted***"
    assert redacted["nested"]["model"] == "gpt"
    assert redacted["options"]["max_tokens"] == 10
    assert redacted["list"][0]["secret"] == "***redacted***"


def test_evaluator_config_defaults() -> None:
    cfg = EvaluatorConfig(type="contains")
    assert cfg.required is True
    assert cfg.weight == 1.0
    assert cfg.params == {}
