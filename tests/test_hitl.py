"""HITL state machine: pending previews, approvals, rejections and reconcile."""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path

from com.ai.eval.agent_harness.registry import build_agent_harness
from com.ai.eval.application import EvalPlatform
from com.ai.eval.config import (
    AgentHarnessConfig,
    EvaluationSuiteConfig,
    GraderConfig,
    HitlConfig,
    OtelConfig,
    OtelCorrelationConfig,
    OtelReceiverConfig,
    TasksConfig,
)
from com.ai.eval.domain import (
    AgentRunResult,
    EvaluationRun,
    HitlInfo,
    Task,
    Transcript,
    TrialResult,
)
from com.ai.eval.execution import evaluate_metrics
from com.ai.eval.graders import create_graders
from com.ai.eval.hitl import aggregate_hitl_state, build_hitl_chain
from com.ai.eval.reporting import build_summary, derive_run_status
from com.ai.eval.storage import PostgresStore


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _trace_id() -> str:
    return uuid.uuid4().hex


def _delete_traces(store: PostgresStore, *trace_ids: str) -> None:
    ids = [trace_id for trace_id in trace_ids if trace_id]
    if not ids:
        return
    with store._lock, store._conn.transaction():
        store._conn.execute(
            "DELETE FROM otel_spans WHERE trace_id = ANY(%s)", (ids,)
        )
        store._conn.execute(
            "DELETE FROM otel_traces WHERE trace_id = ANY(%s)", (ids,)
        )


def _effective_trial_id(trial_id: str) -> str:
    from com.ai.eval.domain import make_trial_id

    return trial_id if "#trial-" in trial_id else make_trial_id(trial_id, 1)


def _span(
    trace_id: str,
    span_id: str,
    name: str,
    *,
    parent: str | None = None,
    status: int = 1,
    attributes: dict | None = None,
    events: list | None = None,
    start: int = 1_000_000_000,
    end: int = 2_000_000_000,
) -> dict:
    return {
        "trace_id": trace_id,
        "span_id": span_id,
        "parent_span_id": parent,
        "name": name,
        "start_time_unix_nano": start,
        "end_time_unix_nano": end,
        "attributes": attributes or {},
        "resource": {"service.name": "act-agent"},
        "status": {"code": status, "message": ""},
        "events": events or [],
    }


def _save_hitl_preview(
    store: PostgresStore, trace_id: str, trial_id: str
) -> None:
    message = (
        "GraphInterrupt((Interrupt(value={'type': 'confirmation', "
        "'action': 'delete', 'confirm_prompt': '确认删除', "
        "'tool_calls': [{'name': 'delete_big_activity', 'args': {'id': 7}}]}, "
        "id='int-1'),))"
    )
    attributes = {
        "langsmith.metadata.hitl_required": True,
        "langsmith.metadata.write_tools": '["delete_big_activity"]',
        "langsmith.metadata.tool_args": json.dumps(
            [{"tool": "delete_big_activity", "args": {"id": 7}}]
        ),
        "langsmith.metadata.session_id": "sess-1",
        "langsmith.metadata.thread_id": "thread-1",
        "xie_eval.trial_id": _effective_trial_id(trial_id),
    }
    store.save_otel_spans(
        [
            _span(
                trace_id,
                "root-preview",
                "POST /v1/sessions/{session_id}/messages",
                attributes={"xie_eval.trial_id": _effective_trial_id(trial_id)},
            ),
            _span(
                trace_id,
                "tools-preview",
                "tools",
                parent="root-preview",
                status=2,
                attributes=attributes,
                events=[
                    {
                        "name": "exception",
                        "time_unix_nano": 1_500_000_000,
                        "attributes": {
                            "exception.type": "Exception",
                            "exception.message": message,
                        },
                    }
                ],
            ),
        ]
    )


def _save_resume(
    store: PostgresStore,
    trace_id: str,
    trial_id: str,
    *,
    answer: str,
    verdict: str,
) -> None:
    attributes = {
        "langsmith.metadata.session_id": "sess-1",
        "langsmith.metadata.thread_id": "thread-1",
        "langsmith.metadata.hitl_verdict": verdict,
        "xie_eval.trial_id": _effective_trial_id(trial_id),
    }
    store.save_otel_spans(
        [
            _span(
                trace_id,
                "root-resume",
                "POST /v1/sessions/{session_id}/resume",
                attributes={"xie_eval.trial_id": _effective_trial_id(trial_id)},
            ),
            _span(
                trace_id,
                "tools-resume",
                "tools",
                parent="root-resume",
                attributes=attributes,
            ),
            _span(
                trace_id,
                "llm-resume",
                "ChatOpenAI",
                parent="root-resume",
                attributes={
                    "langsmith.span.kind": "llm",
                    "langsmith.metadata.session_id": "sess-1",
                    "langsmith.metadata.thread_id": "thread-1",
                    "gen_ai.completion": json.dumps(
                        {"messages": [{"type": "ai", "content": answer}]}
                    ),
                    "xie_eval.trial_id": _effective_trial_id(trial_id),
                },
            ),
        ]
    )


def _collector_config(
    *,
    settle_s: float = 0.0,
    expire_after_s: float = 86400.0,
    agent_command: list[str] | None = None,
) -> AgentHarnessConfig:
    otel = OtelConfig(
        service_name="act-agent",
        mode="collector",
        receiver=OtelReceiverConfig(auto_start=False),
        correlation=OtelCorrelationConfig(
            wait_for_status="ok",
            fallback_after_s=0,
            settle_s=settle_s,
            hitl=HitlConfig(expire_after_s=expire_after_s),
        ),
        agent_command=agent_command,
        wait_timeout_s=2.0,
        poll_interval_s=0.02,
    )
    return AgentHarnessConfig.model_validate(
        {"type": "otel", "name": "act-agent", "otel": otel}
    )


def _fake_driver(tmp_path: Path, state: str) -> list[str]:
    """A driver that only reports the final HITL state on stdout."""
    script = tmp_path / f"driver_{state}.py"
    script.write_text(
        "import json\n"
        f"print(json.dumps({{'hitl': {{'state': '{state}'}}}}))\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script)]


async def test_hitl_preview_returns_pending_not_error(
    store: PostgresStore,
) -> None:
    trace_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        _save_hitl_preview(store, trace_id, trial_id)
        target = build_agent_harness(_collector_config(), store=store)
        target.run_id = run_id
        try:
            result = await target.run(Task(id=trial_id, input="删除活动"))
        finally:
            target.close()

        assert result.status == "hitl_pending"
        assert result.error is None
        assert result.hitl is not None
        assert result.hitl.state == "awaiting_confirmation"
        assert result.hitl.preview_trace_id == trace_id
        assert result.hitl.tool_calls[0]["name"] == "delete_big_activity"
        assert result.hitl.confirm_prompt == "确认删除"
        trace = store.get_otel_trace(trace_id)
        assert trace is not None
        assert trace["claimed_by_run"] == run_id
    finally:
        _delete_traces(store, trace_id)


async def test_hitl_driver_approved_waits_for_resume(
    store: PostgresStore, tmp_path: Path
) -> None:
    preview_id = _trace_id()
    resume_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        target = build_agent_harness(
            _collector_config(agent_command=_fake_driver(tmp_path, "approved")),
            store=store,
        )
        target.run_id = run_id
        task = asyncio.create_task(
            target.run(Task(id=trial_id, input="删除活动"))
        )
        await asyncio.sleep(0.05)
        _save_hitl_preview(store, preview_id, trial_id)
        await asyncio.sleep(0.05)
        _save_resume(
            store,
            resume_id,
            trial_id,
            answer="已删除活动 7",
            verdict="confirm",
        )
        try:
            result = await task
        finally:
            target.close()

        assert result.status == "success"
        assert result.output == "已删除活动 7"
        assert result.hitl is not None
        assert result.hitl.state == "approved"
        assert result.hitl.preview_trace_id == preview_id
        assert result.hitl.final_trace_id == resume_id
        assert len(result.hitl_chain) == 1
        assert result.hitl_chain[0].preview_trace_id == preview_id
        assert store.get_otel_trace(resume_id)["claimed_by_run"] == run_id
    finally:
        _delete_traces(store, preview_id, resume_id)


async def test_hitl_cancelled_resume_is_evaluated(
    store: PostgresStore, tmp_path: Path
) -> None:
    preview_id = _trace_id()
    resume_id = _trace_id()
    trial_id = _unique("s")
    run_id = _unique("run")
    try:
        target = build_agent_harness(
            _collector_config(agent_command=_fake_driver(tmp_path, "cancelled")),
            store=store,
        )
        target.run_id = run_id
        task = asyncio.create_task(
            target.run(Task(id=trial_id, input="删除活动"))
        )
        await asyncio.sleep(0.05)
        _save_hitl_preview(store, preview_id, trial_id)
        await asyncio.sleep(0.05)
        _save_resume(
            store,
            resume_id,
            trial_id,
            answer="用户未确认，本次写操作已取消",
            verdict="cancel",
        )
        try:
            result = await task
        finally:
            target.close()

        assert result.status == "hitl_cancelled"
        assert result.error is None
        assert result.hitl is not None
        assert result.hitl.state == "cancelled"
        assert result.hitl.preview_trace_id == preview_id
        assert "取消" in result.output
    finally:
        _delete_traces(store, preview_id, resume_id)


async def test_reconcile_attaches_late_resume_trace(
    store: PostgresStore,
) -> None:
    run_id = _unique("run")
    trial_id = _unique("s")
    preview_id = _trace_id()
    resume_id = _trace_id()
    config = EvaluationSuiteConfig(
        name="hitl-reconcile",
        version="1.0.0",
        tasks=[TasksConfig(path="/tmp/hitl.jsonl")],
        agent_harness=_collector_config(),
    )
    task = Task(
        id=trial_id,
        input="删除活动",
        expected=["已删除"],
        graders=[GraderConfig(type="transcript", name="answer", max_turns=100)],
    )
    pending = TrialResult(
        task=task,
        agent_harness=AgentRunResult(
            trial_id=trial_id,
            status="hitl_pending",
            trace=Transcript(trace_id=preview_id),
            hitl=HitlInfo(
                state="awaiting_confirmation",
                preview_trace_id=preview_id,
                tool_calls=[
                    {"name": "delete_big_activity", "args": {"id": 7}}
                ],
                received_at=time.time() - 10,
            ),
        ),
        metrics=[],
        passed=False,
    )
    run = EvaluationRun(
        id=run_id,
        task_name=config.name,
        target_name="act-agent",
        status="pending",
        started_at=time.time() - 30,
        finished_at=time.time() - 20,
        config=config.model_dump(mode="json"),
    )
    try:
        store.save_run(run, [pending])
        row = store._conn.execute(
            "SELECT hitl_state, preview_trace_id FROM trials "
            "WHERE run_id = %s AND task_id = %s AND trial_index = 1",
            (run_id, trial_id),
        ).fetchone()
        assert row["hitl_state"] == "awaiting_confirmation"
        assert row["preview_trace_id"] == preview_id

        _save_hitl_preview(store, preview_id, trial_id)
        _save_resume(
            store,
            resume_id,
            trial_id,
            answer="已删除活动 7",
            verdict="confirm",
        )
        platform = EvalPlatform(store=store)
        outcome = await platform.reconcile_run(run_id, write_reports=False)

        assert outcome["reconciled"] == 1
        assert outcome["pending"] == 0
        restored = store.get_trial_results(run_id)[0]
        assert restored.agent_harness.status == "success"
        assert restored.agent_harness.hitl is not None
        assert restored.agent_harness.hitl.state == "approved"
        assert restored.agent_harness.hitl.preview_trace_id == preview_id
        assert restored.agent_harness.hitl.final_trace_id == resume_id
        assert len(restored.agent_harness.hitl_chain) == 1
        hitl_rows = store._conn.execute(
            "SELECT seq, state, preview_trace_id, final_trace_id "
            "FROM trial_hitl WHERE run_id = %s AND task_id = %s AND trial_index = 1 "
            "ORDER BY seq",
            (run_id, trial_id),
        ).fetchall()
        assert len(hitl_rows) == 1
        assert hitl_rows[0]["preview_trace_id"] == preview_id
        assert hitl_rows[0]["final_trace_id"] == resume_id
        assert restored.metrics and restored.metrics[0].passed
        row = store._conn.execute(
            "SELECT hitl_state, final_trace_id FROM trials "
            "WHERE run_id = %s AND task_id = %s AND trial_index = 1",
            (run_id, trial_id),
        ).fetchone()
        assert row["hitl_state"] == "approved"
        assert row["final_trace_id"] == resume_id
    finally:
        store.delete_run(run_id)
        _delete_traces(store, preview_id, resume_id)


def _hitl_span(
    trace_id: str,
    span_id: str,
    parent: str,
    tool: str,
    *,
    verdict: str | None = None,
) -> dict:
    action = (
        "delete"
        if "delete" in tool
        else "update"
        if "update" in tool
        else "create"
    )
    attrs = {
        "langsmith.metadata.hitl_required": True,
        "langsmith.metadata.write_tools": json.dumps([tool]),
        "langsmith.metadata.tool_args": json.dumps(
            [{"tool": tool, "args": {"id": 7}}]
        ),
        "langsmith.metadata.session_id": "sess-chain",
        "langsmith.metadata.thread_id": "thread-chain",
        "xie_eval.trial_id": "s-chain",
    }
    if verdict:
        attrs["langsmith.metadata.hitl_verdict"] = verdict
    events = []
    if verdict is None:
        message = (
            "GraphInterrupt((Interrupt(value={'type': 'confirmation', "
            f"'action': '{action}', 'confirm_prompt': '确认', "
            f"'tool_calls': [{{'name': '{tool}', 'args': {{'id': 7}}}}]}}, "
            f"id='int-{tool}'),))"
        )
        events = [
            {
                "name": "exception",
                "time_unix_nano": 1,
                "attributes": {
                    "exception.type": "Exception",
                    "exception.message": message,
                },
            }
        ]
    return _span(
        trace_id,
        span_id,
        f"{tool}",
        parent=parent,
        status=2 if verdict is None else 1,
        attributes=attrs,
        events=events,
    )


def _trace(trace_id: str, start_ns: int, root: str, spans: list[dict]) -> dict:
    return {
        "trace_id": trace_id,
        "root_span_name": root,
        "start_time_unix_nano": start_ns,
        "end_time_unix_nano": start_ns + 1_000_000,
        "received_at": start_ns / 1e9,
        "spans": spans,
    }


def test_build_hitl_chain_handles_multiple_rounds_and_out_of_order() -> None:
    t1, t2, t3, t4 = (_trace_id() for _ in range(4))
    traces = [
        _trace(t1, 1_000_000_000, "POST /v1/sessions/x/messages", []),
        _trace(
            t2,
            2_000_000_000,
            "POST /v1/sessions/x/messages",
            [_hitl_span(t2, "s2", "", "create_big_activity")],
        ),
        # The resume that approves #1 and immediately triggers #2.
        _trace(
            t3,
            3_000_000_000,
            "POST /v1/sessions/x/resume",
            [
                _hitl_span(
                    t3, "s3-verdict", "", "create_big_activity", verdict="confirm"
                ),
                _hitl_span(t3, "s3-next", "", "update_big_activity"),
            ],
        ),
        _trace(
            t4,
            4_000_000_000,
            "POST /v1/sessions/x/resume",
            [
                _hitl_span(
                    t4, "s4-verdict", "", "update_big_activity", verdict="confirm"
                )
            ],
        ),
    ]
    chain = build_hitl_chain(list(reversed(traces)))

    assert len(chain) == 2
    assert aggregate_hitl_state(chain) == "approved"
    first, second = chain
    assert first.seq == 1
    assert first.previous_trace_id == t1
    assert first.preview_trace_id == t2
    assert first.final_trace_id == t3
    assert second.seq == 2
    assert second.previous_trace_id == t2
    assert second.preview_trace_id == t3
    assert second.final_trace_id == t4
    assert second.tool_calls[0]["name"] == "update_big_activity"


def test_build_hitl_chain_links_missing_preview_to_previous_trace() -> None:
    t1, t2 = _trace_id(), _trace_id()
    traces = [
        _trace(t1, 1_000_000_000, "POST /v1/sessions/x/messages", []),
        _trace(
            t2,
            2_000_000_000,
            "POST /v1/sessions/x/resume",
            [_hitl_span(t2, "s2", "", "delete_big_activity", verdict="confirm")],
        ),
    ]
    chain = build_hitl_chain(traces)
    assert len(chain) == 1
    assert chain[0].inferred is True
    assert chain[0].preview_trace_id == t1
    assert chain[0].final_trace_id == t2


def test_summary_counts_pending_separately() -> None:
    pending = _result("pending", status="hitl_pending", passed=False)
    success = _result("ok", status="success", passed=True)
    summary = build_summary([pending, success], [])
    assert summary.pending == 1
    assert summary.passed == 1
    # Pending is excluded from the pass-rate denominator.
    assert summary.pass_rate == 1.0
    assert derive_run_status(summary) == "partial"

    only_pending = build_summary([pending], [])
    assert derive_run_status(only_pending) == "pending"

    cancelled = _result("cancel", status="hitl_cancelled", passed=True)
    cancelled_summary = build_summary([cancelled], [])
    assert cancelled_summary.cancelled == 1
    assert derive_run_status(cancelled_summary) == "completed"


async def test_reconcile_backfills_preview_for_approved(
    store: PostgresStore,
) -> None:
    run_id = _unique("run")
    trial_id = _unique("s")
    preview_id = _trace_id()
    resume_id = _trace_id()
    config = EvaluationSuiteConfig(
        name="hitl-backfill",
        version="1.0.0",
        tasks=[TasksConfig(path="/tmp/hitl.jsonl")],
        agent_harness=_collector_config(),
    )
    task = Task(
        id=trial_id,
        input="删除活动",
        expected=["已删除"],
        graders=[GraderConfig(type="transcript", name="answer", max_turns=100)],
    )
    approved = TrialResult(
        task=task,
        agent_harness=AgentRunResult(
            trial_id=trial_id,
            status="success",
            output="已删除活动 7",
            hitl=HitlInfo(
                state="approved",
                final_trace_id=resume_id,
                received_at=time.time() - 5,
            ),
        ),
        metrics=[],
        passed=True,
    )
    run = EvaluationRun(
        id=run_id,
        task_name=config.name,
        target_name="act-agent",
        status="completed",
        started_at=time.time() - 30,
        finished_at=time.time() - 20,
        config=config.model_dump(mode="json"),
    )
    try:
        store.save_run(run, [approved])
        _save_hitl_preview(store, preview_id, trial_id)
        _save_resume(
            store,
            resume_id,
            trial_id,
            answer="已删除活动 7",
            verdict="confirm",
        )
        platform = EvalPlatform(store=store)
        outcome = await platform.reconcile_run(run_id, write_reports=False)
        assert outcome["reconciled"] == 0
        restored = store.get_trial_results(run_id)[0]
        assert restored.agent_harness.hitl is not None
        assert restored.agent_harness.hitl.state == "approved"
        assert restored.agent_harness.hitl.preview_trace_id == preview_id
        assert restored.agent_harness.hitl.final_trace_id == resume_id
        assert len(restored.agent_harness.hitl_chain) == 1
    finally:
        store.delete_run(run_id)
        _delete_traces(store, preview_id, resume_id)


async def test_reconcile_expires_stale_pending(store: PostgresStore) -> None:
    run_id = _unique("run")
    trial_id = _unique("s")
    preview_id = _trace_id()
    config = EvaluationSuiteConfig(
        name="hitl-expire",
        version="1.0.0",
        tasks=[TasksConfig(path="/tmp/hitl.jsonl")],
        agent_harness=_collector_config(expire_after_s=1.0),
    )
    task = Task(
        id=trial_id,
        input="删除活动",
        expected=["取消"],
        graders=[GraderConfig(type="transcript", name="answer", max_turns=100)],
    )
    pending = TrialResult(
        task=task,
        agent_harness=AgentRunResult(
            trial_id=trial_id,
            status="hitl_pending",
            trace=Transcript(trace_id=preview_id),
            hitl=HitlInfo(
                state="awaiting_confirmation",
                preview_trace_id=preview_id,
                received_at=time.time() - 10,
            ),
        ),
        passed=False,
    )
    run = EvaluationRun(
        id=run_id,
        task_name=config.name,
        target_name="act-agent",
        status="pending",
        started_at=time.time() - 30,
        config=config.model_dump(mode="json"),
    )
    try:
        store.save_run(run, [pending])
        platform = EvalPlatform(store=store)
        outcome = await platform.reconcile_run(run_id, write_reports=False)
        assert outcome["expired"] == 1
        assert outcome["pending"] == 0
        restored = store.get_trial_results(run_id)[0]
        assert restored.agent_harness.status == "hitl_expired"
        assert restored.agent_harness.hitl is not None
        assert restored.agent_harness.hitl.state == "expired"
    finally:
        store.delete_run(run_id)


async def test_cancelled_result_is_evaluated_by_grader() -> None:
    task = Task(id="s-cancel", input="删除活动", expected=["取消"])
    result = AgentRunResult(
        trial_id=task.id,
        status="hitl_cancelled",
        output="用户未确认，本次写操作已取消",
        hitl=HitlInfo(state="cancelled"),
    )
    evaluators = create_graders(
        [GraderConfig(type="transcript", name="answer", max_turns=100)]
    )
    metrics = await evaluate_metrics(task, result, evaluators)
    assert metrics[0].passed is True
    assert metrics[0].score == 1.0


def _result(trial_id: str, *, status: str, passed: bool) -> TrialResult:
    return TrialResult(
        task=Task(id=trial_id, input="q"),
        agent_harness=AgentRunResult(trial_id=trial_id, status=status),  # type: ignore[arg-type]
        metrics=[],
        passed=passed,
    )
