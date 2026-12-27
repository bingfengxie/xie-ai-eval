"""Main-seam Multi-Trial execution through EvalPlatform and persistence."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EvaluationSuiteConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
    TrialsConfig,
)
from com.ai.eval.domain import AgentRunResult, Task, Transcript, TranscriptStep
from com.ai.eval.storage import PostgresStore
from tests.support import write_jsonl


def _tool_step(name: str) -> TranscriptStep:
    return TranscriptStep(step_id=f"tool-{name}", kind="TOOL", name=name)


class ScheduledHarness(AgentHarness):
    def __init__(self, outputs: dict[str, list[str]]):
        self.config = None
        self.name = "scheduled"
        self.outputs = {key: list(value) for key, value in outputs.items()}

    async def run(self, task: Task) -> AgentRunResult:
        queue = self.outputs.get(task.id) or ["ok"]
        output = queue.pop(0) if queue else "ok"
        steps = [_tool_step("answer")] if output == "ok" else []
        return AgentRunResult(
            trial_id=task.id,
            output=output,
            status="success",
            trace=Transcript(final_answer=output, steps=steps),
        )


async def test_platform_runs_trials_and_persists_metrics_and_artifacts(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks_path = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "input": "q1",
                "expected": "ok",
                "kinds": ["capability"],
                "graders": [
                    {"type": "tool_calls", "name": "answer", "required": [{"tool": "answer"}]}
                ],
            },
            {
                "id": "t2",
                "input": "q2",
                "expected": "ok",
                "kinds": ["capability"],
                "graders": [
                    {"type": "tool_calls", "name": "answer", "required": [{"tool": "answer"}]}
                ],
            },
        ],
    )
    harness = ScheduledHarness(
        {"t1": ["ok", "bad"], "t2": ["ok", "ok"]}
    )
    config = EvaluationSuiteConfig(
        name="multi-trial-suite",
        version="1.2.3",
        tasks=[TasksConfig(path=str(tasks_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        scoring=ScoringConfig(mode="binary"),
        trials=TrialsConfig(passK=2),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
        output_dir=str(tmp_path / "runs"),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: harness,
    )
    platform = EvalPlatform(store=store)
    run_id = ""
    try:
        outcome = await platform.run_task(config, output_dir=tmp_path / "runs")
        run_id = outcome.run.id
        assert [trial.trial_id for trial in outcome.trials] == [
            "t1#trial-1",
            "t1#trial-2",
            "t2#trial-1",
            "t2#trial-2",
        ]
        assert [trial.passed for trial in outcome.trials] == [True, False, True, True]
        summary = outcome.run.summary
        assert summary is not None
        assert summary.total == 4
        assert summary.task_count == 2
        assert summary.task_passed == 1
        assert summary.task_pass_rate == 0.5
        by_k = {item.k: item for item in summary.pass_metrics}
        assert by_k[1].pass_at_k == 0.75
        assert by_k[2].pass_at_k == 1.0
        assert by_k[2].insufficient_trials == 0
        assert by_k[2].pass_pow_k == 0.5

        persisted = store.get_run(run_id)
        assert persisted is not None
        assert persisted.suite_version == "1.2.3"
        assert persisted.config["version"] == "1.2.3"
        assert persisted.config["trials"] == {"passK": 2}
        assert persisted.config["_tasks"]["tasks"] == 2

        persisted_trials = store.get_trial_results(run_id)
        assert [trial.trial_id for trial in persisted_trials] == [
            "t1#trial-1",
            "t1#trial-2",
            "t2#trial-1",
            "t2#trial-2",
        ]
        assert persisted_trials[0].metrics[0].assertions[0].name == "tool:answer"

        artifacts = outcome.artifacts
        assert "trials_csv" in artifacts
        assert all(not key.endswith("samples_csv") for key in artifacts)
        assert artifacts["trials_csv"].endswith("trials.csv")
        rows = list(csv.DictReader(io.StringIO(Path(artifacts["trials_csv"]).read_text())))
        assert [(row["task_id"], row["trial_index"], row["trial_id"]) for row in rows] == [
            ("t1", "1", "t1#trial-1"),
            ("t1", "2", "t1#trial-2"),
            ("t2", "1", "t2#trial-1"),
            ("t2", "2", "t2#trial-2"),
        ]
        report = Path(artifacts["report_md"]).read_text()
        assert "Task pass rate" in report
        assert "pass@2" in report
        assert "pass@1" not in report
        badcases = [
            json.loads(line)
            for line in Path(artifacts["badcases_jsonl"]).read_text().strip().splitlines()
        ]
        assert badcases[0]["task_id"] == "t1"
        assert badcases[0]["trial_index"] == 2
        assert badcases[0]["trial_id"] == "t1#trial-2"
    finally:
        if run_id:
            store.delete_run(run_id)
