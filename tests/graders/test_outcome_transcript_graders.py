"""Outcome and Transcript Graders: pure rule tests and main-seam integration."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EnvironmentConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
)
from com.ai.eval.domain import (
    AgentRunResult,
    Task,
    Transcript,
    TranscriptStep,
)
from com.ai.eval.environments import (
    Environment,
    register_environment_type,
)
from com.ai.eval.errors import ConfigError
from com.ai.eval.graders import (
    OutcomeGrader,
    TranscriptGrader,
    create_grader,
)
from com.ai.eval.graders.jsonpath import compile_jsonpath, query_jsonpath
from com.ai.eval.storage import PostgresStore
from tests.support import make_context, write_jsonl


def _outcome_grader(
    assertions: list[dict],
    *,
    assertion_mode: str = "all",
    threshold: float | None = None,
) -> OutcomeGrader:
    config = GraderConfig(
        type="outcome",
        assertions=assertions,
        assertion_mode=assertion_mode,
        threshold=threshold,
    )
    return OutcomeGrader(config)


def _llm_step(index: int) -> TranscriptStep:
    return TranscriptStep(
        step_id=f"llm-{index}",
        kind="LLM",
        name="chat",
        output=f"step {index}",
    )


def _tool_step(name: str, *, error: str | None = None) -> TranscriptStep:
    return TranscriptStep(
        step_id=f"tool-{name}-{error or 'ok'}",
        kind="TOOL",
        name=name,
        error=error,
    )


def test_jsonpath_query_supports_fields_indexes_wildcards_and_recursive() -> None:
    document = {
        "status": "completed",
        "result": {
            "items": [
                {"id": 1, "name": "a"},
                {"id": 2, "name": "b"},
            ],
            "meta": {"count": 2},
        },
    }
    assert query_jsonpath(document, "$.status") == ["completed"]
    assert query_jsonpath(document, "$.result.items[0].name") == ["a"]
    assert query_jsonpath(document, "$.result.items[-1].id") == [2]
    assert query_jsonpath(document, "$.result.items[*].id") == [1, 2]
    assert query_jsonpath(document, "$.result.items[*]['name']") == ["a", "b"]
    assert query_jsonpath(document, "$..count") == [2]
    assert query_jsonpath(document, "$") == [document]
    with pytest.raises(ValueError):
        compile_jsonpath("status")


async def test_outcome_jsonpath_assertion_passes_and_fails() -> None:
    grader = _outcome_grader(
        [
            {
                "name": "status_done",
                "params": {
                    "type": "jsonpath",
                    "path": "$.result.items[*].state",
                    "equals": "done",
                },
            },
            {
                "name": "missing_field",
                "params": {
                    "type": "jsonpath",
                    "path": "$.result.absent",
                    "exists": False,
                },
            },
        ]
    )
    outcome = {
        "result": {
            "items": [
                {"state": "done"},
                {"state": "done"},
            ]
        }
    }
    metric = await grader.evaluate(
        make_context(config=grader.config, outcome=outcome)
    )
    assert [a.name for a in metric.assertions] == ["status_done", "missing_field"]
    assert [a.passed for a in metric.assertions] == [True, True]
    assert metric.passed is True
    assert metric.score == 1.0
    assert metric.details["assertion_details"][0]["path"] == "$.result.items[*].state"

    failed = await _outcome_grader(
        [
            {
                "name": "status_done",
                "params": {"path": "$.status", "equals": "completed"},
            },
            {
                "name": "all_items_done",
                "params": {
                    "path": "$.result.items[*].state",
                    "equals": "done",
                },
            },
        ]
    ).evaluate(
        make_context(
            outcome={
                "status": "failed",
                "result": {"items": [{"state": "done"}, {"state": "pending"}]},
            }
        )
    )
    assert failed.passed is False
    assert failed.score == 0.0
    assert [a.passed for a in failed.assertions] == [False, False]
    assert "completed" in failed.assertions[0].reason
    assert "failed" in failed.assertions[0].reason


async def test_outcome_json_schema_and_subset_assertions() -> None:
    grader = _outcome_grader(
        [
            {
                "name": "shape",
                "params": {
                    "type": "json_schema",
                    "path": "$.result",
                    "schema": {
                        "type": "object",
                        "required": ["count", "items"],
                        "properties": {"count": {"type": "integer"}},
                    },
                },
            },
            {
                "name": "nested_subset",
                "params": {
                    "type": "subset",
                    "expected": {"result": {"items": [{"id": 1}]}},
                },
            },
        ]
    )
    metric = await grader.evaluate(
        make_context(
            outcome={
                "status": "completed",
                "result": {
                    "count": 1,
                    "items": [{"id": 1, "ok": True}, {"id": 2, "ok": False}],
                },
            }
        )
    )
    assert [a.passed for a in metric.assertions] == [True, True]
    assert metric.passed is True

    wrong = await _outcome_grader(
        [
            {
                "name": "shape",
                "params": {
                    "type": "json_schema",
                    "schema": {"type": "object", "required": ["status"]},
                },
            },
            {
                "name": "nested_subset",
                "params": {"type": "subset", "expected": {"count": 5}},
            },
        ]
    ).evaluate(make_context(outcome={"result": {"count": 1}}))
    assert [a.passed for a in wrong.assertions] == [False, False]
    assert wrong.passed is False
    assert wrong.score == 0.0


async def test_outcome_subset_requires_distinct_list_items_and_exact_integers() -> None:
    duplicate = await _outcome_grader(
        [
            {
                "name": "two_ones",
                "params": {"type": "subset", "expected": [1, 1]},
            }
        ]
    ).evaluate(make_context(outcome=[1]))
    assert duplicate.passed is False
    assert duplicate.assertions[0].passed is False

    distinct = await _outcome_grader(
        [
            {
                "name": "two_ones",
                "params": {"type": "subset", "expected": [2, 1]},
            }
        ]
    ).evaluate(make_context(outcome=[1, 2, 3]))
    assert distinct.passed is True

    exact = await _outcome_grader(
        [
            {
                "name": "large_integer",
                "params": {
                    "path": "$.value",
                    "equals": 10**20,
                },
            }
        ]
    ).evaluate(make_context(outcome={"value": 10**20 + 1}))
    assert exact.passed is False


async def test_outcome_assertions_respect_weights_and_modes() -> None:
    grader = _outcome_grader(
        [
            {
                "name": "important",
                "weight": 3.0,
                "params": {"path": "$.status", "equals": "completed"},
            },
            {
                "name": "optional",
                "weight": 1.0,
                "params": {"path": "$.audit_logged", "equals": True},
            },
        ],
        assertion_mode="weighted",
        threshold=0.7,
    )
    metric = await grader.evaluate(
        make_context(outcome={"status": "completed", "audit_logged": False})
    )
    assert metric.score == 0.75
    assert metric.passed is True
    assert [a.weight for a in metric.assertions] == [3.0, 1.0]


def test_outcome_grader_rejects_invalid_config() -> None:
    with pytest.raises(ConfigError):
        create_grader(GraderConfig(type="outcome"))
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(
                type="outcome",
                assertions=[{"name": "x", "params": {"type": "nope"}}],
            )
        )
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(
                type="outcome",
                assertions=[
                    {"name": "x", "params": {"type": "json_schema", "schema": []}}
                ],
            )
        )
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(
                type="outcome",
                assertions=[
                    {"name": "x", "params": {"type": "jsonpath", "path": "bad"}}
                ],
            )
        )
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(
                type="outcome",
                assertions=[
                    {"name": "dup", "params": {"exists": True}},
                    {"name": "dup", "params": {"exists": True}},
                ],
            )
        )


async def test_transcript_constraints_emit_assertions_and_scores() -> None:
    config = GraderConfig(
        type="transcript",
        params={
            "max_turns": 3,
            "max_tool_calls": 2,
            "required_tools": ["search", "write"],
            "forbidden_tools": ["delete"],
        },
    )
    grader = TranscriptGrader(config)
    trace = Transcript(
        steps=[
            _llm_step(1),
            _tool_step("search"),
            _llm_step(2),
            _tool_step("write"),
            _llm_step(3),
        ]
    )
    metric = await grader.evaluate(make_context(config=config, trace=trace))
    assert [a.name for a in metric.assertions] == [
        "max_turns",
        "max_tool_calls",
        "required_tool:search",
        "required_tool:write",
        "forbidden_tool:delete",
    ]
    assert all(a.passed for a in metric.assertions)
    assert metric.passed is True
    assert metric.score == 1.0
    assert metric.details["turns"] == 3
    assert metric.details["tool_calls"] == 2


async def test_transcript_constraints_failures_are_reported() -> None:
    config = GraderConfig(
        type="transcript",
        params={
            "max_turns": 1,
            "max_tool_calls": 1,
            "required_tools": ["search", "write"],
            "forbidden_tools": ["delete"],
        },
        threshold=0.8,
    )
    trace = Transcript(
        steps=[
            _llm_step(1),
            _llm_step(2),
            _tool_step("search"),
            _tool_step("delete"),
            _tool_step("search", error="failed"),
        ]
    )
    metric = await TranscriptGrader(config).evaluate(
        make_context(config=config, trace=trace)
    )
    by_name = {a.name: a for a in metric.assertions}
    assert by_name["max_turns"].passed is False
    assert by_name["max_tool_calls"].passed is False
    assert by_name["required_tool:search"].passed is True
    assert by_name["required_tool:write"].passed is False
    assert by_name["forbidden_tool:delete"].passed is False
    assert metric.passed is False
    assert metric.score == 0.2
    assert metric.details["missing_required"] == ["write"]
    assert metric.details["called_forbidden"] == ["delete"]


def test_transcript_grader_rejects_invalid_config() -> None:
    with pytest.raises(ConfigError):
        create_grader(GraderConfig(type="transcript", params={}))
    with pytest.raises(ConfigError):
        create_grader(GraderConfig(type="transcript", params={"max_turns": -1}))
    with pytest.raises(ConfigError):
        create_grader(GraderConfig(type="transcript", params={"max_tool_calls": True}))
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(
                type="transcript",
                params={"required_tools": ["a"], "forbidden_tools": ["a"]},
            )
        )
    with pytest.raises(ConfigError):
        create_grader(
            GraderConfig(type="transcript", params={"required_tools": [1]})
        )


class OutcomeEnvironment(Environment):
    type = "outcome-test"

    def __init__(self, outcomes: dict[str, dict], options=None):
        super().__init__(options)
        self.outcomes = outcomes

    async def observe_outcome(self, task: Task) -> dict:
        return self.outcomes[task.id]


class TranscriptHarness(AgentHarness):
    def __init__(self, traces: dict[str, Transcript]):
        self.config = None
        self.name = "transcript-harness"
        self.traces = traces

    async def run(self, task: Task) -> AgentRunResult:
        trace = self.traces[task.id]
        return AgentRunResult(
            trial_id=task.id,
            output=trace.final_answer or "",
            status="success",
            trace=trace,
        )


async def test_platform_integrates_outcome_and_transcript_graders(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {"id": "t1", "kinds": ["capability"], "input": "q1"},
            {"id": "t2", "kinds": ["capability"], "input": "q2"},
        ],
    )
    outcomes = {
        "t1": {
            "status": "completed",
            "result": {"count": 2, "items": [{"id": 1}, {"id": 2}]},
        },
        "t2": {"status": "failed", "result": {"count": 0, "items": []}},
    }
    traces = {
        "t1": Transcript(
            final_answer="done",
            steps=[_llm_step(1), _tool_step("search"), _llm_step(2)],
        ),
        "t2": Transcript(
            final_answer="done",
            steps=[
                _llm_step(1),
                _tool_step("search"),
                _llm_step(2),
                _tool_step("delete"),
                _llm_step(3),
            ],
        ),
    }
    config = EvaluationSuiteConfig(
        name="outcome-transcript-suite",
        version="1.0.0",
        tasks=[TasksConfig(path=str(dataset_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        graders=[
            GraderConfig(
                type="outcome",
                name="outcome",
                assertions=[
                    {
                        "name": "status_completed",
                        "params": {"type": "jsonpath", "path": "$.status", "equals": "completed"},
                    },
                    {
                        "name": "result_shape",
                        "params": {
                            "type": "json_schema",
                            "path": "$.result",
                            "schema": {
                                "type": "object",
                                "required": ["count", "items"],
                            },
                        },
                    },
                    {
                        "name": "has_two_items",
                        "params": {
                            "type": "subset",
                            "path": "$.result",
                            "expected": {"count": 2},
                        },
                    },
                ],
            ),
            GraderConfig(
                type="transcript",
                name="transcript",
                params={
                    "max_turns": 2,
                    "max_tool_calls": 2,
                    "required_tools": ["search"],
                    "forbidden_tools": ["delete"],
                },
            ),
        ],
        scoring=ScoringConfig(mode="binary"),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        output_dir=str(tmp_path / "runs"),
        environment=EnvironmentConfig(type="outcome-test"),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TranscriptHarness(traces),
    )
    register_environment_type(
        "outcome-test",
        lambda cfg: OutcomeEnvironment(outcomes, cfg.options),
    )
    platform = EvalPlatform(store=store)
    run_id = ""
    try:
        outcome = await platform.run_task(config, output_dir=tmp_path / "runs")
        run_id = outcome.run.id
        by_id = {trial.task_id: trial for trial in outcome.trials}
        assert by_id["t1"].passed is True
        assert by_id["t2"].passed is False
        assert by_id["t1"].outcome == outcomes["t1"]
        assert by_id["t2"].outcome == outcomes["t2"]

        t2_metrics = {metric.metric: metric for metric in by_id["t2"].metrics}
        failed_outcome = {
            a.name for a in t2_metrics["outcome"].assertions if not a.passed
        }
        assert failed_outcome == {"status_completed", "has_two_items"}
        failed_transcript = {
            a.name for a in t2_metrics["transcript"].assertions if not a.passed
        }
        assert failed_transcript == {"max_turns", "forbidden_tool:delete"}

        persisted = {trial.task_id: trial for trial in store.get_trial_results(run_id)}
        assert persisted["t1"].passed is True
        assert persisted["t2"].outcome == outcomes["t2"]

        artifacts = outcome.artifacts
        report = Path(artifacts["report_md"]).read_text()
        assert "forbidden_tool:delete" in report
        badcases = [
            json.loads(line)
            for line in Path(artifacts["badcases_jsonl"]).read_text().strip().splitlines()
        ]
        assert len(badcases) == 1
        assert badcases[0]["task_id"] == "t2"
        assert badcases[0]["outcome"] == outcomes["t2"]
        failed_names = {item["name"] for item in badcases[0]["failed_assertions"]}
        assert {"status_completed", "max_turns", "forbidden_tool:delete"} <= failed_names
    finally:
        if run_id:
            store.delete_run(run_id)
