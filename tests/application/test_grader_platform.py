"""EvalPlatform seam: the five article-aligned Graders end to end."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Self

import pytest

from com.ai.eval.agent_harness.base import AgentHarness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    BudgetConfig,
    ConcurrencyConfig,
    EnvironmentConfig,
    EvaluationSuiteConfig,
    RetryConfig,
    ScoringConfig,
    TasksConfig,
    TrialsConfig,
)
from com.ai.eval.domain import (
    AgentRunResult,
    Task,
    Transcript,
    TranscriptStep,
)
from com.ai.eval.environments import Environment, register_environment_type
from com.ai.eval.storage import PostgresStore
from tests.support import write_jsonl


def _tool_step(name: str, *, input=None, error: str | None = None) -> TranscriptStep:
    return TranscriptStep(step_id=f"tool-{name}", kind="TOOL", name=name, input=input, error=error)


def _llm_step(index: int) -> TranscriptStep:
    return TranscriptStep(step_id=f"llm-{index}", kind="LLM", name="chat", output=f"step {index}")


class TraceHarness(AgentHarness):
    def __init__(self, trace: Transcript, output: str = "ok"):
        self.config = None
        self.name = "trace-harness"
        self.trace = trace
        self.output = output

    async def run(self, task: Task) -> AgentRunResult:
        return AgentRunResult(
            trial_id=task.id,
            output=self.output,
            status="success",
            trace=self.trace,
        )


class JudgeServer:
    """Tiny OpenAI-compatible judge returning a fixed assertions payload."""

    def __init__(self, assertions: list[dict], body: dict | None = None):
        self.assertions = assertions
        self.body = body

    def __enter__(self) -> Self:
        payload = self.assertions
        body = self.body

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                self.rfile.read(length)
                response = (
                    body
                    if body is not None
                    else {
                        "choices": [
                            {"message": {"content": json.dumps({"assertions": payload})}}
                        ],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    }
                )
                content = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.httpd.shutdown()
        self.httpd.server_close()

    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"


def _config(tasks_path: Path, *, environment: str = "noop", scoring: ScoringConfig | None = None) -> EvaluationSuiteConfig:
    return EvaluationSuiteConfig(
        name="grader-suite",
        version="1.0.0",
        tasks=[TasksConfig(path=str(tasks_path))],
        agent_harness=AgentHarnessConfig(type="otel", name="fake"),
        environment=EnvironmentConfig(type=environment),
        scoring=scoring or ScoringConfig(mode="binary"),
        trials=TrialsConfig(passK=1),
        budget=BudgetConfig(),
        retries=RetryConfig(max_attempts=1),
        concurrency=ConcurrencyConfig(shards=1, max_concurrency=1),
    )


async def test_tool_calls_passes_on_required_tools_and_params(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "tool_calls",
                        "name": "flow",
                        "required": [
                            {"tool": "read_file", "params": {"path": "src/auth/*"}},
                            {"tool": "process_refund", "params": {"amount": "<=100"}},
                        ],
                    }
                ],
            }
        ],
    )
    trace = Transcript(
        steps=[
            _tool_step("read_file", input={"path": "src/auth/login.py"}),
            _tool_step("process_refund", input={"amount": 42}),
        ]
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(trace),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is True
        assert [a.name for a in metric.assertions] == [
            "tool:read_file",
            "tool:process_refund",
        ]
        assert outcome.trials[0].passed is True
    finally:
        store.delete_run(outcome.run.id)


async def test_tool_calls_glob_star_does_not_cross_path_segments(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "tool_calls",
                        "name": "flow",
                        "required": [
                            {"tool": "read_file", "params": {"path": "src/auth/*"}},
                        ],
                    }
                ],
            }
        ],
    )
    trace = Transcript(
        steps=[_tool_step("read_file", input={"path": "src/auth/sub/login.ts"})]
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(trace),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is False
        assert metric.assertions[0].passed is False
    finally:
        store.delete_run(outcome.run.id)


async def test_tool_calls_fails_on_missing_tool_or_bad_params(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "tool_calls",
                        "name": "flow",
                        "required": [
                            {"tool": "read_file"},
                            {"tool": "process_refund", "params": {"amount": "<=100"}},
                        ],
                    }
                ],
            }
        ],
    )
    trace = Transcript(
        steps=[_tool_step("process_refund", input={"amount": 500})]
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(trace),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is False
        assert [a.passed for a in metric.assertions] == [False, False]
        assert outcome.trials[0].passed is False
    finally:
        store.delete_run(outcome.run.id)


class OutcomeEnvironment(Environment):
    type = "outcome-test"

    def __init__(self, outcomes, options=None):
        super().__init__(options)
        self.outcomes = outcomes

    async def observe_outcome(self, task: Task) -> dict:
        return self.outcomes[task.id]


async def test_state_check_passes_and_fails_on_outcome_subset(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "state_check",
                        "name": "state",
                        "expect": {
                            "tickets": {"status": "resolved"},
                            "refunds": {"status": "processed"},
                        },
                    }
                ],
            }
        ],
    )
    register_environment_type(
        "outcome-test",
        lambda cfg: OutcomeEnvironment(
            {"t1": {"tickets": {"status": "resolved", "id": 1}, "refunds": {"status": "processed"}}},
            cfg.options,
        ),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(Transcript(final_answer="ok")),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks, environment="outcome-test"), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is True
        assert [a.name for a in metric.assertions] == ["tickets", "refunds"]
    finally:
        store.delete_run(outcome.run.id)


async def test_state_check_fails_when_outcome_missing(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "state_check",
                        "name": "state",
                        "expect": {"tickets": {"status": "resolved"}},
                    }
                ],
            }
        ],
    )
    register_environment_type(
        "outcome-test-missing",
        lambda cfg: OutcomeEnvironment({"t1": {"tickets": {"status": "open"}}}, cfg.options),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(Transcript(final_answer="ok")),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks, environment="outcome-test-missing"), write_reports=False)
    try:
        assert outcome.trials[0].metrics[0].passed is False
        assert outcome.trials[0].passed is False
    finally:
        store.delete_run(outcome.run.id)


async def test_llm_rubric_judges_each_criterion_via_fake_server(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    with JudgeServer(
        [
            {"criterion": "回答包含活动名称", "passed": True, "reason": "mentioned"},
            {"criterion": "回答包含 POI", "passed": False, "reason": "missing poi"},
        ]
    ) as server:
        tasks = write_jsonl(
            tmp_path / "tasks.jsonl",
            [
                {
                    "id": "t1",
                    "kinds": ["capability"],
                    "input": "create activity",
                    "expected": None,
                    "graders": [
                        {
                            "type": "llm_rubric",
                            "name": "final_answer",
                            "rubric": "be accurate",
                            "assertions": ["回答包含活动名称", "回答包含 POI"],
                            "endpoint": server.endpoint(),
                            "api_key": "sk-test",
                        }
                    ],
                }
            ],
        )
        monkeypatch.setattr(
            "com.ai.eval.application.platform.build_agent_harness",
            lambda cfg, store=None: TraceHarness(Transcript(final_answer="中秋节16"), output="中秋节16"),
        )
        platform = EvalPlatform(store=store)
        outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert [a.name for a in metric.assertions] == ["回答包含活动名称", "回答包含 POI"]
        assert [a.passed for a in metric.assertions] == [True, False]
        assert metric.passed is False
    finally:
        store.delete_run(outcome.run.id)


async def test_llm_rubric_fails_cleanly_on_malformed_judge_response(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    with JudgeServer([], body={"choices": []}) as server:
        tasks = write_jsonl(
            tmp_path / "tasks.jsonl",
            [
                {
                    "id": "t1",
                    "kinds": ["capability"],
                    "input": "create activity",
                    "expected": None,
                    "graders": [
                        {
                            "type": "llm_rubric",
                            "name": "final_answer",
                            "rubric": "be accurate",
                            "assertions": ["回答包含活动名称"],
                            "endpoint": server.endpoint(),
                            "api_key": "sk-test",
                        }
                    ],
                }
            ],
        )
        monkeypatch.setattr(
            "com.ai.eval.application.platform.build_agent_harness",
            lambda cfg, store=None: TraceHarness(Transcript(final_answer="中秋"), output="中秋"),
        )
        platform = EvalPlatform(store=store)
        outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is False
        assert metric.assertions[0].passed is False
        assert "judge model failed" in metric.reason
    finally:
        store.delete_run(outcome.run.id)


async def test_transcript_max_turns_pass_and_fail(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [{"type": "transcript", "name": "turns", "max_turns": 2}],
            }
        ],
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(
            Transcript(steps=[_llm_step(1), _llm_step(2), _llm_step(3)])
        ),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is False
        assert metric.details["turns"] == 3
    finally:
        store.delete_run(outcome.run.id)


class DeterministicEnvironment(Environment):
    type = "deterministic-env"

    def __init__(self, results, options=None):
        super().__init__(options)
        self.results = results

    async def run_deterministic_tests(self, task: Task, test_files: list[str]) -> dict[str, bool]:
        return self.results


async def test_deterministic_tests_runs_through_environment(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "deterministic_tests",
                        "name": "auth",
                        "required": ["test_a.py", "test_b.py"],
                    }
                ],
            }
        ],
    )
    register_environment_type(
        "deterministic-env",
        lambda cfg: DeterministicEnvironment(
            {"test_a.py": True, "test_b.py": False}, cfg.options
        ),
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(Transcript(final_answer="ok")),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks, environment="deterministic-env"), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert [a.name for a in metric.assertions] == ["test_a.py", "test_b.py"]
        assert [a.passed for a in metric.assertions] == [True, False]
        assert metric.passed is False
    finally:
        store.delete_run(outcome.run.id)


async def test_deterministic_tests_unsupported_on_noop_environment(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {
                        "type": "deterministic_tests",
                        "name": "auth",
                        "required": ["test_a.py"],
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(Transcript(final_answer="ok")),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), write_reports=False)
    try:
        metric = outcome.trials[0].metrics[0]
        assert metric.passed is False
        assert "unsupported" in metric.assertions[0].reason
    finally:
        store.delete_run(outcome.run.id)


async def test_validate_suite_fails_deterministic_tests_explicitly(
    tmp_path: Path,
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "reference_solution": {"output": "ok"},
                "graders": [
                    {
                        "type": "deterministic_tests",
                        "name": "auth",
                        "required": ["test_a.py"],
                    }
                ],
            }
        ],
    )
    config = _config(tasks)
    outcome = await EvalPlatform.validate_suite(config)
    assert outcome.passed is False
    assert outcome.tasks[0].status == "failed"
    assert any(
        "unsupported" in assertion.reason
        for metric in outcome.tasks[0].metrics
        for assertion in metric.assertions
    )


async def test_scoring_modes_without_per_grader_required(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {"type": "transcript", "name": "loose", "max_turns": 5, "weight": 2.0},
                    {"type": "transcript", "name": "strict", "max_turns": 1, "weight": 1.0},
                ],
            }
        ],
    )
    # trace with 2 LLM steps: loose passes, strict fails -> weighted score 2/3.
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(
            Transcript(steps=[_llm_step(1), _llm_step(2)])
        ),
    )
    platform = EvalPlatform(store=store)

    weighted_pass = await platform.run_task(
        _config(tasks, scoring=ScoringConfig(mode="weighted", threshold=0.6)),
        write_reports=False,
    )
    try:
        assert weighted_pass.trials[0].passed is True
        assert weighted_pass.trials[0].score == pytest.approx(2 / 3)
    finally:
        store.delete_run(weighted_pass.run.id)

    weighted_fail = await platform.run_task(
        _config(tasks, scoring=ScoringConfig(mode="weighted", threshold=0.7)),
        write_reports=False,
    )
    try:
        assert weighted_fail.trials[0].passed is False
    finally:
        store.delete_run(weighted_fail.run.id)

    hybrid = await platform.run_task(
        _config(tasks, scoring=ScoringConfig(mode="hybrid", threshold=0.6)),
        write_reports=False,
    )
    try:
        # strict fails -> all-pass requirement fails even though weighted score passes.
        assert hybrid.trials[0].passed is False
    finally:
        store.delete_run(hybrid.run.id)


async def test_summary_metric_metas_derive_from_task_graders_and_alerts(
    store: PostgresStore, tmp_path: Path, monkeypatch
) -> None:
    tasks = write_jsonl(
        tmp_path / "tasks.jsonl",
        [
            {
                "id": "t1",
                "kinds": ["capability"],
                "input": "q",
                "expected": None,
                "graders": [
                    {"type": "transcript", "name": "turns", "max_turns": 1},
                ],
            }
        ],
    )
    monkeypatch.setattr(
        "com.ai.eval.application.platform.build_agent_harness",
        lambda cfg, store=None: TraceHarness(Transcript(steps=[_llm_step(1), _llm_step(2)])),
    )
    platform = EvalPlatform(store=store)
    outcome = await platform.run_task(_config(tasks), output_dir=tmp_path / "runs")
    try:
        summary = outcome.run.summary
        assert summary is not None
        assert [metric.metric for metric in summary.metrics] == ["turns"]
        assert summary.metrics[0].grader == "transcript"
        report = Path(outcome.artifacts["report_md"]).read_text()
        assert "Required" not in report
    finally:
        store.delete_run(outcome.run.id)
