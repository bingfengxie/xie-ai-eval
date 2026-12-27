"""Configuration contract validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import (
    AgentHarnessConfig,
    EvaluationSuiteConfig,
    load_suite_config,
    load_suite_config_from_dict,
)
from com.ai.eval.errors import ConfigError


def _suite_yaml(grader_section: str, budget_section: str = "") -> str:
    return f"""
name: config-contract-suite
version: "1.0.0"
tasks:
  - path: data.jsonl
agent_harness:
  type: otel
  otel: {{service_name: demo}}
{grader_section}
{budget_section}
"""


def test_yaml_accepts_canonical_graders_and_timeout(tmp_path: Path) -> None:
    config_path = tmp_path / "suite.yaml"
    config_path.write_text(
        _suite_yaml(
            "graders:\n  - {type: contains, name: answer}\n",
            "budget: {per_trial_timeout_s: 30}\n",
        ),
        encoding="utf-8",
    )

    config = load_suite_config(config_path)

    assert isinstance(config, EvaluationSuiteConfig)
    assert [grader.name for grader in config.graders] == ["answer"]
    assert config.budget.per_trial_timeout_s == 30.0


def test_load_from_dict_accepts_canonical_graders(tmp_path: Path) -> None:
    config = load_suite_config_from_dict(
        {
            "name": "dict-suite",
            "version": "1.0.0",
            "tasks": [{"path": "data.jsonl"}],
            "agent_harness": {"type": "otel"},
            "graders": [{"type": "exact_match"}],
        },
        base_dir=tmp_path,
    )
    assert [grader.type for grader in config.graders] == ["exact_match"]


def test_duplicate_grader_names_are_still_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "dup.yaml"
    config_path.write_text(
        _suite_yaml(
            "graders:\n  - {type: contains}\n  - {type: contains}\n",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="duplicate"):
        load_suite_config(config_path)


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
        assert config.graders
        assert isinstance(config.agent_harness, AgentHarnessConfig)
