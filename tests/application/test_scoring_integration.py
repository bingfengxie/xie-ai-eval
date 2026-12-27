"""Main-seam integration: Task scoring, metadata.graders and Assertions."""

from __future__ import annotations

from pathlib import Path

from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
)
from com.ai.eval.domain import Task
from com.ai.eval.execution.engine import ExecutionEngine
from com.ai.eval.storage import PostgresStore
from tests.support import FixedAgentHarness, write_jsonl


def _engine(
    output: str,
    graders: list[GraderConfig],
    scoring: ScoringConfig,
) -> ExecutionEngine:
    return ExecutionEngine(
        FixedAgentHarness(output=output),
        __import__("com.ai.eval.graders", fromlist=["create_graders"]).create_graders(graders),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        scoring=scoring,
    )


async def test_engine_weighted_scoring_and_assertions() -> None:
    graders = [
        GraderConfig(
            type="contains",
            name="required",
            required=True,
            weight=2.0,
            params={"expected": "ok"},
        ),
        GraderConfig(
            type="contains",
            name="optional",
            required=False,
            weight=1.0,
            params={"expected": "missing"},
        ),
    ]
    engine = _engine("ok", graders, ScoringConfig(mode="weighted", threshold=0.6))
    result = (await engine.run([Task(id="t1", input="q", expected="ok")]))[0]
    assert result.passed is True
    assert result.score == 2 / 3
    assert [m.metric for m in result.metrics] == ["required", "optional"]
    assert result.metrics[0].assertions[0].name == "ok"
    assert result.metrics[1].assertions[0].name == "missing"


async def test_engine_hybrid_scoring_requires_required_pass() -> None:
    graders = [
        GraderConfig(
            type="contains",
            name="required",
            required=True,
            weight=1.0,
            params={"expected": "missing"},
        ),
        GraderConfig(
            type="contains",
            name="optional",
            required=False,
            weight=3.0,
            params={"expected": "ok"},
        ),
    ]
    engine = _engine("ok", graders, ScoringConfig(mode="hybrid", threshold=0.5))
    result = (await engine.run([Task(id="t1", input="q", expected="ok")]))[0]
    assert result.score == 0.75
    assert result.passed is False


async def test_engine_task_metadata_graders_reference_and_override() -> None:
    graders = [
        GraderConfig(type="contains", name="required", params={"expected": "ok"}),
        GraderConfig(type="contains", name="optional", required=False, params={"expected": "missing"}),
    ]
    engine = _engine("ok", graders, ScoringConfig(mode="binary"))
    task = Task(
        id="t1",
        input="q",
        metadata={
            "graders": [
                "optional",
                {"name": "required", "required": False},
                {"type": "contains", "name": "extra", "params": {"expected": "ok"}},
            ]
        },
    )
    result = (await engine.run([task]))[0]
    assert [m.metric for m in result.metrics] == ["optional", "required", "extra"]
    required_metric = result.metrics[1]
    assert required_metric.assertions[0].name == "ok"


async def test_platform_persists_assertions_and_scoring(store: PostgresStore, tmp_path: Path, monkeypatch) -> None:
    dataset_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [{"id": "t1", "input": "q", "expected": "ok", "kinds": ["capability"]}],
    )
    config = EvaluationSuiteConfig(
        name="main-seam",
        version="1.0.0",
        tasks=[TasksConfig(path=str(dataset_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        graders=[
            GraderConfig(
                type="contains",
                name="answer",
                required=True,
                weight=1.0,
                params={"expected": "ok"},
            )
        ],
        scoring=ScoringConfig(mode="weighted", threshold=0.5),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: FixedAgentHarness(output="ok"),
    )
    platform = EvalPlatform(store=store)
    try:
        outcome = await platform.run_task(config, write_reports=False)
        run_id = outcome.run.id
        assert outcome.trials[0].passed is True
        assert outcome.trials[0].score == 1.0
        assert outcome.trials[0].metrics[0].assertions[0].name == "ok"
        persisted = store.get_trial_results(run_id)
        assert persisted[0].metrics[0].assertions[0].name == "ok"
        assert persisted[0].score == 1.0
    finally:
        if "run_id" in locals():
            store.delete_run(run_id)
