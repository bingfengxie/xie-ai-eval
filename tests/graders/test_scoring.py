"""Pure Assertion aggregation, Task scoring and Task-level Grader resolution."""

from __future__ import annotations

import pytest

from com.ai.eval.config import (
    AssertionConfig,
    GraderConfig,
    ScoringConfig,
    load_suite_config,
)
from com.ai.eval.domain import AssertionResult, GraderResult, Task
from com.ai.eval.errors import ConfigError
from com.ai.eval.graders.resolution import resolve_task_graders
from com.ai.eval.graders.scoring import aggregate_assertions, compute_task_score


def _a(name: str, passed: bool, score: float, weight: float = 1.0) -> AssertionResult:
    return AssertionResult(name=name, passed=passed, score=score, weight=weight)


def _metric(name: str, score: float, passed: bool) -> GraderResult:
    return GraderResult(grader="contains", metric=name, score=score, passed=passed)


def test_aggregate_assertions_modes() -> None:
    assertions = [
        _a("a", True, 1.0, weight=3.0),
        _a("b", False, 0.0, weight=1.0),
    ]

    score, passed = aggregate_assertions(assertions, "all")
    assert score == pytest.approx(0.5)
    assert passed is False

    score, passed = aggregate_assertions(assertions, "any")
    assert score == pytest.approx(1.0)
    assert passed is True

    score, passed = aggregate_assertions(assertions, "mean")
    assert score == pytest.approx(0.5)
    assert passed is False

    score, passed = aggregate_assertions(assertions, "weighted", threshold=0.7)
    assert score == pytest.approx(0.75)
    assert passed is True


def test_aggregate_assertions_weighted_uses_threshold() -> None:
    assertions = [
        _a("a", True, 1.0, weight=3.0),
        _a("b", False, 0.0, weight=1.0),
    ]
    score, passed = aggregate_assertions(assertions, "weighted", threshold=0.74)
    assert score == pytest.approx(0.75)
    assert passed is True
    score, passed = aggregate_assertions(assertions, "weighted", threshold=0.76)
    assert passed is False


def test_aggregate_assertions_empty_is_failure() -> None:
    assert aggregate_assertions([], "all") == (0.0, False)
    assert aggregate_assertions([], "mean", 0.0) == (0.0, True)


def _configs() -> list[GraderConfig]:
    return [
        GraderConfig(type="exact_match", name="required", weight=2.0, required=True),
        GraderConfig(type="contains", name="optional", weight=1.0, required=False),
    ]


def test_compute_task_score_binary_only_required() -> None:
    metrics = [
        _metric("required", 1.0, True),
        _metric("optional", 0.0, False),
    ]
    passed, score = compute_task_score(metrics, _configs(), ScoringConfig(mode="binary"))
    assert passed is True
    assert score == pytest.approx(2 / 3)


def test_compute_task_score_weighted_uses_threshold() -> None:
    metrics = [
        _metric("required", 1.0, True),
        _metric("optional", 0.0, False),
    ]
    passed, score = compute_task_score(
        metrics, _configs(), ScoringConfig(mode="weighted", threshold=0.6)
    )
    assert score == pytest.approx(2 / 3)
    assert passed is True

    passed, _ = compute_task_score(
        metrics, _configs(), ScoringConfig(mode="weighted", threshold=0.7)
    )
    assert passed is False


def test_compute_task_score_hybrid_requires_required_and_threshold() -> None:
    metrics = [
        _metric("required", 0.0, False),
        _metric("optional", 1.0, False),
    ]
    passed, score = compute_task_score(
        metrics, _configs(), ScoringConfig(mode="hybrid", threshold=0.4)
    )
    assert score == pytest.approx(1 / 3)
    assert passed is False

    metrics = [
        _metric("required", 1.0, True),
        _metric("optional", 0.0, False),
    ]
    passed, score = compute_task_score(
        metrics, _configs(), ScoringConfig(mode="hybrid", threshold=0.6)
    )
    assert score == pytest.approx(2 / 3)
    assert passed is True


def test_scoring_config_validation() -> None:
    assert ScoringConfig().mode == "binary"
    assert ScoringConfig().threshold is None

    with pytest.raises(ValueError, match="threshold"):
        ScoringConfig(mode="weighted")
    with pytest.raises(ValueError, match="threshold"):
        ScoringConfig(mode="hybrid")
    with pytest.raises(ValueError, match="threshold"):
        ScoringConfig(mode="binary", threshold=0.5)


def test_suite_yaml_scoring_validation(tmp_path) -> None:
    base = """
name: scoring-suite
version: "1.0.0"
tasks: [{path: data.jsonl}]
agent_harness: {type: otel}
graders: [{type: contains}]
"""
    ok_path = tmp_path / "ok.yaml"
    ok_path.write_text(base + "scoring: {mode: weighted, threshold: 0.75}\n", encoding="utf-8")
    config = load_suite_config(ok_path)
    assert config.scoring.mode == "weighted"
    assert config.scoring.threshold == 0.75

    bad_path = tmp_path / "bad.yaml"
    bad_path.write_text(base + "scoring: {mode: hybrid}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="scoring"):
        load_suite_config(bad_path)


def test_grader_config_assertions_and_mode() -> None:
    cfg = GraderConfig(
        type="llm_judge",
        assertions=["accuracy", {"name": "safety", "description": "no harm", "weight": 2.0}],
        assertion_mode="weighted",
    )
    assert [a.name for a in cfg.assertions] == ["accuracy", "safety"]
    assert isinstance(cfg.assertions[1], AssertionConfig)
    assert cfg.assertions[1].weight == 2.0
    assert cfg.assertion_mode == "weighted"


def test_resolve_task_graders_defaults_to_suite_graders() -> None:
    base = _configs()
    task = Task(id="t1", input="q")
    resolved = resolve_task_graders(base, task)
    assert [g.name for g in resolved] == ["required", "optional"]


def test_resolve_task_graders_reference_inline_and_override() -> None:
    base = _configs()
    task = Task(
        id="t1",
        input="q",
        metadata={
            "graders": [
                "optional",
                {"name": "required", "threshold": 0.5},
                {"type": "exact_match", "name": "extra", "weight": 3.0},
            ]
        },
    )
    resolved = resolve_task_graders(base, task)
    assert [g.name for g in resolved] == ["optional", "required", "extra"]
    assert resolved[0].weight == 1.0
    assert resolved[1].weight == 2.0
    assert resolved[1].threshold == 0.5
    assert resolved[2].weight == 3.0


def test_resolve_task_graders_rejects_unknown_and_invalid_metadata() -> None:
    base = _configs()
    with pytest.raises(ConfigError, match="unknown grader"):
        resolve_task_graders(
            base, Task(id="t1", input="q", metadata={"graders": ["missing"]})
        )
    with pytest.raises(ConfigError, match="metadata.graders"):
        resolve_task_graders(
            base, Task(id="t1", input="q", metadata={"graders": {"name": "required"}})
        )



async def test_resolve_task_graders_partial_override_preserves_default_mode() -> None:
    from com.ai.eval.graders.rules import ContainsGrader

    base = [
        GraderConfig(
            type="contains",
            name="answer",
            params={"mode": "any"},
        )
    ]
    task = Task(
        id="t1",
        input="q",
        metadata={"graders": [{"name": "answer", "required": False}]},
    )
    resolved = resolve_task_graders(base, task)
    assert resolved[0].required is False
    assert ContainsGrader(resolved[0]).assertion_mode == "any"
