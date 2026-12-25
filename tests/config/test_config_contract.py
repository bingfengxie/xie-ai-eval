"""Removed legacy Python aliases and rejected legacy YAML fields."""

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


@pytest.mark.parametrize(
    ("legacy_yaml", "field_name"),
    [
        (
            """
name: legacy-grader
dataset: {path: data.jsonl}
agent_harness: {type: otel}
evaluators: [{type: contains, name: answer}]
""",
            "evaluators",
        ),
        (
            """
name: legacy-harness
dataset: {path: data.jsonl}
target: {type: otel}
graders: [{type: contains, name: answer}]
""",
            "target",
        ),
        (
            """
name: legacy-timeout
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains, name: answer}]
budget: {per_sample_timeout_s: 45}
""",
            "per_sample_timeout_s",
        ),
    ],
)
def test_legacy_yaml_fields_are_rejected(
    tmp_path: Path, legacy_yaml: str, field_name: str
) -> None:
    config_path = tmp_path / f"legacy-{field_name}.yaml"
    config_path.write_text(legacy_yaml, encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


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


def test_canonical_keys_still_reject_legacy_duplicates(tmp_path: Path) -> None:
    for filename, extra in (
        ("both-graders.yaml", "evaluators: [{type: contains}]"),
        ("both-harness.yaml", "target: {type: otel}"),
        (
            "both-timeout.yaml",
            None,
        ),
    ):
        if extra is not None:
            text = f"""
name: both
dataset: {{path: data.jsonl}}
agent_harness: {{type: otel}}
graders: [{{type: contains}}]
{extra}
"""
        else:
            text = """
name: both-timeout
dataset: {path: data.jsonl}
agent_harness: {type: otel}
graders: [{type: contains}]
budget: {per_trial_timeout_s: 10, per_sample_timeout_s: 20}
"""
        config_path = tmp_path / filename
        config_path.write_text(text, encoding="utf-8")
        with pytest.raises(ConfigError, match="invalid evaluation suite config"):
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
