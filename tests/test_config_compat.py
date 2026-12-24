"""Legacy YAML field compatibility and removal of legacy Python aliases."""

from __future__ import annotations

import importlib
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


def test_legacy_python_class_aliases_are_removed() -> None:
    import com.ai.eval.agent_harness as agent_harness
    import com.ai.eval.config as config
    import com.ai.eval.domain as domain
    import com.ai.eval.errors as errors
    import com.ai.eval.graders as graders

    for name in (
        "EvalSample",
        "SampleResult",
        "MetricResult",
        "TargetTrace",
        "TraceStep",
        "TargetResult",
        "RunRecord",
    ):
        assert not hasattr(domain, name), f"legacy domain alias {name} still exported"

    for name in (
        "TaskConfig",
        "EvaluatorConfig",
        "TargetConfig",
        "load_task_config",
        "load_task_config_from_dict",
    ):
        assert not hasattr(config, name), f"legacy config alias {name} still exported"

    for name in ("BaseEvaluator", "EVALUATOR_TYPES", "create_evaluator", "create_evaluators"):
        assert not hasattr(graders, name), f"legacy grader alias {name} still exported"
    assert not hasattr(agent_harness, "BaseTarget")
    assert not hasattr(agent_harness, "build_target")
    assert not hasattr(errors, "EvaluatorError")
    assert not hasattr(errors, "TargetError")

    for module_name in ("com.ai.eval.evaluators", "com.ai.eval.targets"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(module_name)


def _suite_yaml(grader_section: str, budget_section: str = "") -> str:
    return f"""
name: config-compat-suite
dataset:
  path: data.jsonl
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


def test_yaml_still_accepts_legacy_fields(tmp_path: Path) -> None:
    config_path = tmp_path / "legacy.yaml"
    config_path.write_text(
        """
name: legacy-suite
dataset:
  path: data.jsonl
target:
  type: otel
  otel: {service_name: demo}
evaluators:
  - {type: contains, name: answer}
budget: {per_sample_timeout_s: 45}
""",
        encoding="utf-8",
    )

    config = load_suite_config(config_path)

    assert isinstance(config, EvaluationSuiteConfig)
    assert [grader.name for grader in config.graders] == ["answer"]
    assert config.budget.per_trial_timeout_s == 45.0
    assert config.agent_harness.name is None


def test_load_from_dict_accepts_canonical_graders(tmp_path: Path) -> None:
    config = load_suite_config_from_dict(
        {
            "name": "dict-suite",
            "dataset": {"path": "data.jsonl"},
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


def test_providing_both_graders_and_evaluators_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "both.yaml"
    config_path.write_text(
        """
name: both
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
evaluators: [{type: contains}]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_providing_both_agent_harness_and_target_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "both-harness.yaml"
    config_path.write_text(
        """
name: both-harness
dataset: {path: data.jsonl}
agent_harness: {type: otel}
target: {type: otel}
graders: [{type: contains}]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_providing_both_budget_timeout_fields_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "both-timeout.yaml"
    config_path.write_text(
        """
name: both-timeout
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
budget: {per_trial_timeout_s: 10, per_sample_timeout_s: 20}
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_example_configs_use_canonical_terms() -> None:
    config_root = Path(__file__).resolve().parents[1] / "examples" / "configs"
    from com.ai.eval.config import OtelCorrelationConfig

    correlation = OtelCorrelationConfig()
    assert correlation.trial_id_attribute == "xie_eval.trial_id"
    for path in sorted(config_root.glob("*.yaml")):
        config = load_suite_config(path)
        assert isinstance(config, EvaluationSuiteConfig)
        assert config.graders
        assert isinstance(config.agent_harness, AgentHarnessConfig)
