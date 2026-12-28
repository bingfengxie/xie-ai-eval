"""Scenario end-to-end: real act_agent suite runs through EvalPlatform with fakes.

No real act-agent process, no LLM call and no network access are required: the
Agent harness is replaced with an in-process fake and the rubric Grader is kept
off the network (empty candidate answer short-circuits before any HTTP, and
``XIE_EVAL_LLM_API_KEY`` is removed from the environment for safety).
"""

from __future__ import annotations

from pathlib import Path

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import load_suite_config
from com.ai.eval.domain import AgentRunResult, Task, Transcript
from com.ai.eval.storage import PostgresStore
from com.ai.eval.tasks import load_tasks

_REPO_ROOT = Path(__file__).resolve().parents[2]
_OTEL_SUITE = _REPO_ROOT / "scenarios" / "act_agent" / "suites" / "act_agent_otel.yaml"


class EmptyTraceHarness(AgentHarness):
    """Returns an empty Transcript so graders evaluate without side effects."""

    name = "fake-act-agent"

    def __init__(self) -> None:
        self.config = None

    async def run(self, task: Task) -> AgentRunResult:
        return AgentRunResult(
            trial_id=task.id,
            output="",
            status="success",
            trace=Transcript(),
        )


async def test_scenario_suite_runs_e2e_and_records_suite_version(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    config = load_suite_config(_OTEL_SUITE)
    tasks = load_tasks(config.tasks, kind=config.kind)
    assert [task.kinds for task in tasks] == [["capability"]] * len(tasks)

    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: EmptyTraceHarness(),
    )
    monkeypatch.delenv("XIE_EVAL_LLM_API_KEY", raising=False)

    platform = EvalPlatform(store=store)
    run_id = ""
    try:
        outcome = await platform.run_task(config, output_dir=tmp_path / "runs")
        run_id = outcome.run.id

        assert outcome.run.suite_version == config.version
        pass_k = config.trials.passK
        assert len(outcome.trials) == len(tasks) * pass_k
        expected_trial_ids = {
            f"{task.id}#trial-{index}"
            for task in tasks
            for index in range(1, pass_k + 1)
        }
        assert {trial.trial_id for trial in outcome.trials} == expected_trial_ids
        expected_metrics = {
            trial_id: {grader.type for grader in task.graders}
            for task in tasks
            for trial_id in (
                f"{task.id}#trial-{index}" for index in range(1, pass_k + 1)
            )
        }
        for trial in outcome.trials:
            assert {metric.metric for metric in trial.metrics} == expected_metrics[
                trial.trial_id
            ]

        persisted = store.get_run(run_id)
        assert persisted is not None
        assert persisted.suite_version == config.version
        assert persisted.config["version"] == config.version
        assert persisted.config["trials"] == {"passK": pass_k}
        assert persisted.config["_tasks"]["tasks"] == len(tasks)
    finally:
        if run_id:
            store.delete_run(run_id)
