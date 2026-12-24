"""Canonical domain terminology and temporary compatibility aliases."""

from __future__ import annotations

from pathlib import Path

import pytest

from com.ai.eval.config import (
    AgentHarnessConfig,
    EvaluationSuiteConfig,
    EvaluatorConfig,
    GraderConfig,
    TaskConfig,
    TargetConfig,
    load_suite_config,
    load_suite_config_from_dict,
    load_task_config,
    load_task_config_from_dict,
)
from com.ai.eval.domain import (
    EvalSample,
    EvaluationRun,
    GraderResult,
    MetricResult,
    RunRecord,
    SampleResult,
    TargetTrace,
    Task,
    TraceStep,
    Transcript,
    TranscriptStep,
    TrialResult,
)
from com.ai.eval.agent_harness import (
    AgentHarness,
    BaseTarget,
    HttpAgentHarness,
    HttpTarget,
    OtelAgentHarness,
    OtelTarget,
    build_agent_harness,
    build_target,
)
from com.ai.eval.errors import ConfigError, EvaluatorError, GraderError, TargetError, AgentHarnessError
from com.ai.eval.graders import (
    BaseEvaluator,
    BaseGrader,
    ExactMatchEvaluator,
    ExactMatchGrader,
    create_evaluator,
    create_evaluators,
    create_grader,
    create_graders,
)


def test_canonical_types_are_primary_and_legacy_aliases_point_to_them() -> None:
    assert Task.__name__ == "Task"
    assert EvalSample is Task

    assert Transcript.__name__ == "Transcript"
    assert TargetTrace is Transcript
    assert TranscriptStep.__name__ == "TranscriptStep"
    assert TraceStep is TranscriptStep

    assert GraderResult.__name__ == "GraderResult"
    assert MetricResult is GraderResult
    assert TrialResult.__name__ == "TrialResult"
    assert SampleResult is TrialResult

    assert EvaluationRun.__name__ == "EvaluationRun"
    assert RunRecord is EvaluationRun

    assert GraderConfig.__name__ == "GraderConfig"
    assert EvaluatorConfig is GraderConfig
    assert EvaluationSuiteConfig.__name__ == "EvaluationSuiteConfig"
    assert TaskConfig is EvaluationSuiteConfig
    assert AgentHarnessConfig.__name__ == "AgentHarnessConfig"
    assert TargetConfig is AgentHarnessConfig

    assert AgentHarness.__name__ == "AgentHarness"
    assert BaseTarget is AgentHarness
    assert OtelAgentHarness.__name__ == "OtelAgentHarness"
    assert OtelTarget is OtelAgentHarness
    assert HttpAgentHarness.__name__ == "HttpAgentHarness"
    assert HttpTarget is HttpAgentHarness
    assert build_target is build_agent_harness

    assert BaseGrader.__name__ == "BaseGrader"
    assert BaseEvaluator is BaseGrader
    assert ExactMatchGrader.__name__ == "ExactMatchGrader"
    assert ExactMatchEvaluator is ExactMatchGrader
    assert create_grader is create_evaluator
    assert create_graders is create_evaluators

    assert GraderError.__name__ == "GraderError"
    assert EvaluatorError is GraderError
    assert AgentHarnessError.__name__ == "AgentHarnessError"
    assert TargetError is AgentHarnessError
    assert load_task_config is load_suite_config
    assert load_task_config_from_dict is load_suite_config_from_dict


def _suite_yaml(grader_section: str, budget_section: str = "") -> str:
    return f"""
name: terminology-suite
dataset:
  path: data.jsonl
agent_harness:
  type: otel
  otel: {{service_name: demo}}
{grader_section}
{budget_section}
"""


def test_yaml_accepts_canonical_graders_and_timeout(
    tmp_path: Path,
) -> None:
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
    assert [grader.name for grader in config.evaluators] == ["answer"]
    assert config.budget.per_trial_timeout_s == 30.0
    assert config.budget.per_sample_timeout_s == 30.0


def test_yaml_still_accepts_legacy_evaluators_and_timeout(
    tmp_path: Path,
) -> None:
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

    assert isinstance(config, TaskConfig)
    assert [grader.name for grader in config.graders] == ["answer"]
    assert [grader.name for grader in config.evaluators] == ["answer"]
    assert config.budget.per_trial_timeout_s == 45.0
    assert config.budget.per_sample_timeout_s == 45.0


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
target: {type: otel}
graders: [{type: contains}]
evaluators: [{type: contains}]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_yaml_accepts_canonical_agent_harness_and_legacy_target(
    tmp_path: Path,
) -> None:
    canonical_path = tmp_path / "canonical.yaml"
    canonical_path.write_text(
        """
name: canonical
dataset: {path: data.jsonl}
agent_harness: {type: otel, name: demo}
graders: [{type: contains}]
""",
        encoding="utf-8",
    )
    canonical = load_suite_config(canonical_path)
    assert isinstance(canonical.agent_harness, AgentHarnessConfig)
    assert canonical.agent_harness.name == "demo"
    assert canonical.target is canonical.agent_harness

    legacy_path = tmp_path / "legacy-harness.yaml"
    legacy_path.write_text(
        """
name: legacy
dataset: {path: data.jsonl}
target: {type: otel, name: demo}
evaluators: [{type: contains}]
""",
        encoding="utf-8",
    )
    legacy = load_suite_config(legacy_path)
    assert legacy.agent_harness.name == "demo"
    assert legacy.target is legacy.agent_harness


def test_both_agent_harness_and_target_are_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "both-harness.yaml"
    config_path.write_text(
        """
name: both-harness
dataset: {path: data.jsonl}
target: {type: otel}
agent_harness: {type: otel}
graders: [{type: contains}]
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_legacy_properties_remain_writable(tmp_path: Path) -> None:
    config_path = tmp_path / "writable.yaml"
    config_path.write_text(
        """
name: writable
dataset: {path: data.jsonl}
target: {type: otel}
evaluators: [{type: contains}]
budget: {per_sample_timeout_s: 10}
""",
        encoding="utf-8",
    )
    config = load_suite_config(config_path)
    config.evaluators = [GraderConfig(type="exact_match")]
    config.budget.per_sample_timeout_s = 20.0
    assert [grader.type for grader in config.graders] == ["exact_match"]
    assert config.budget.per_trial_timeout_s == 20.0


def test_providing_both_budget_timeout_fields_is_rejected(tmp_path: Path) -> None:
    config_path = tmp_path / "both-timeout.yaml"
    config_path.write_text(
        """
name: both-timeout
dataset: {path: data.jsonl}
target: {type: otel}
graders: [{type: contains}]
budget: {per_trial_timeout_s: 10, per_sample_timeout_s: 20}
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid evaluation suite config"):
        load_suite_config(config_path)


def test_legacy_module_paths_still_import_aliases() -> None:
    from com.ai.eval.evaluators.rules import ExactMatchEvaluator
    from com.ai.eval.targets.otel_target import OtelTarget

    assert ExactMatchEvaluator is ExactMatchGrader
    assert OtelTarget is OtelAgentHarness


def test_example_configs_use_canonical_terms() -> None:
    config_root = Path(__file__).resolve().parents[1] / "examples" / "configs"
    for path in sorted(config_root.glob("*.yaml")):
        config = load_suite_config(path)
        assert isinstance(config, EvaluationSuiteConfig)
        assert config.graders
        assert isinstance(config.agent_harness, AgentHarnessConfig)
