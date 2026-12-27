"""Configuration contract validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import (
    AgentHarnessConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    load_suite_config,
    load_suite_config_from_dict,
)
from com.ai.eval.errors import ConfigError


def _suite_yaml(extra: str = "") -> str:
    return f"""
name: config-contract-suite
version: "1.0.0"
tasks:
  - path: data.jsonl
agent_harness:
  type: otel
  otel: {{service_name: demo}}
{extra}
"""


def test_yaml_accepts_version_tasks_and_agent_harness(tmp_path: Path) -> None:
    config_path = tmp_path / "suite.yaml"
    config_path.write_text(
        _suite_yaml("budget: {per_trial_timeout_s: 30}\n"),
        encoding="utf-8",
    )

    config = load_suite_config(config_path)

    assert isinstance(config, EvaluationSuiteConfig)
    assert config.version == "1.0.0"
    assert config.budget.per_trial_timeout_s == 30.0


def test_suite_no_longer_has_graders(tmp_path: Path) -> None:
    config_path = tmp_path / "suite.yaml"
    config_path.write_text(
        _suite_yaml("graders:\n  - {type: state_check, expect: {status: done}}\n"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="graders"):
        load_suite_config(config_path)


def test_load_from_dict_accepts_tasks_shape(tmp_path: Path) -> None:
    config = load_suite_config_from_dict(
        {
            "name": "dict-suite",
            "version": "1.0.0",
            "tasks": [{"path": "data.jsonl"}],
            "agent_harness": {"type": "otel"},
        },
        base_dir=tmp_path,
    )
    assert config.tasks[0].path == str((tmp_path / "data.jsonl").resolve())


def test_all_five_grader_shapes_validate() -> None:
    shapes = [
        {
            "type": "tool_calls",
            "required": [
                {"tool": "read_file", "params": {"path": "src/auth/*"}},
                {"tool": "process_refund", "params": {"amount": "<=100"}},
            ],
        },
        {
            "type": "state_check",
            "expect": {"tickets": {"status": "resolved"}},
        },
        {
            "type": "llm_rubric",
            "rubric": "prompts/support_quality.md",
            "assertions": ["Agent showed empathy"],
        },
        {"type": "transcript", "max_turns": 10},
        {"type": "deterministic_tests", "required": ["test_a.py", "test_b.py"]},
    ]
    for shape in shapes:
        config = GraderConfig.model_validate(shape)
        assert config.type == shape["type"]


def test_example_configs_use_canonical_terms() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    config_root = repo_root / "scenarios" / "act_agent" / "suites"
    from com.ai.eval.config import OtelCorrelationConfig

    correlation = OtelCorrelationConfig()
    assert correlation.trial_id_attribute == "xie_eval.trial_id"
    paths = sorted(config_root.glob("*.yaml"))
    assert paths
    for path in paths:
        config = load_suite_config(path)
        assert isinstance(config, EvaluationSuiteConfig)
        assert isinstance(config.agent_harness, AgentHarnessConfig)
