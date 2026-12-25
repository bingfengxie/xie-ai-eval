"""OTLP trial_id correlation protocol (including act-agent driver env/header)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from com.ai.eval.agent_harness import TrialContext, bind_trial, reset_trial
from com.ai.eval.agent_harness.registry import build_agent_harness
from com.ai.eval.config import (
    AgentHarnessConfig,
    HitlConfig,
    OtelConfig,
    OtelCorrelationConfig,
    OtelReceiverConfig,
)
from com.ai.eval.domain import Task
from com.ai.eval.storage import PostgresStore


def _unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _trace_id() -> str:
    return uuid.uuid4().hex


def _delete_traces(store: PostgresStore, *trace_ids: str) -> None:
    with store._lock, store._conn.transaction():
        store._conn.execute("DELETE FROM otel_spans WHERE trace_id = ANY(%s)", (list(trace_ids),))
        store._conn.execute("DELETE FROM otel_traces WHERE trace_id = ANY(%s)", (list(trace_ids),))


def _collector_config(
    *, wait_timeout_s: float = 0.2, agent_command: list[str] | None = None
) -> AgentHarnessConfig:
    otel = OtelConfig(
        service_name="act-agent",
        mode="collector",
        receiver=OtelReceiverConfig(auto_start=False),
        correlation=OtelCorrelationConfig(
            wait_for_status="ok",
            fallback_after_s=0,
            settle_s=0,
            hitl=HitlConfig(expire_after_s=86400),
        ),
        agent_command=agent_command,
        wait_timeout_s=wait_timeout_s,
        poll_interval_s=0.02,
    )
    return AgentHarnessConfig.model_validate({"type": "otel", "name": "act-agent", "otel": otel})


def _save_trial_trace(
    store: PostgresStore,
    trace_id: str,
    *,
    attribute: str,
    value: str,
    output: str,
) -> None:
    store.save_otel_spans(
        [
            {
                "trace_id": trace_id,
                "span_id": "aaaaaaaaaaaaaaaa",
                "parent_span_id": None,
                "name": "act-agent",
                "start_time_unix_nano": 1_000_000_000,
                "end_time_unix_nano": 3_000_000_000,
                "attributes": {attribute: value},
                "resource": {"service.name": "act-agent"},
                "status": {"code": 1, "message": ""},
            },
            {
                "trace_id": trace_id,
                "span_id": "bbbbbbbbbbbbbbbb",
                "parent_span_id": "aaaaaaaaaaaaaaaa",
                "name": "ChatOpenAI",
                "start_time_unix_nano": 1_100_000_000,
                "end_time_unix_nano": 2_500_000_000,
                "attributes": {
                    "langsmith.span.kind": "llm",
                    attribute: value,
                    "gen_ai.completion": json.dumps(
                        {"messages": [{"type": "ai", "content": output}]}
                    ),
                },
                "resource": {"service.name": "act-agent"},
                "status": {"code": 1, "message": ""},
            },
        ]
    )


async def test_old_xie_eval_sample_id_attribute_no_longer_matches(store: PostgresStore) -> None:
    task_id = _unique("task")
    trace_id = _trace_id()
    try:
        _save_trial_trace(
            store,
            trace_id,
            attribute="xie_eval.sample_id",
            value=f"{task_id}#trial-1",
            output="old",
        )
        target = build_agent_harness(_collector_config(), store=store)
        target.run_id = _unique("run")
        try:
            result = await target.run(Task(id=task_id, input="q"))
        finally:
            target.close()
        assert result.status == "timeout"
        assert store.get_otel_trace(trace_id)["claimed_by_run"] is None
    finally:
        _delete_traces(store, trace_id)


async def test_same_task_trials_match_exact_trial_id_without_crosstalk(
    store: PostgresStore,
) -> None:
    task_id = _unique("task")
    trial1 = _trace_id()
    trial2 = _trace_id()
    try:
        _save_trial_trace(
            store,
            trial1,
            attribute="xie_eval.trial_id",
            value=f"{task_id}#trial-1",
            output="Trial 1",
        )
        _save_trial_trace(
            store,
            trial2,
            attribute="xie_eval.trial_id",
            value=f"{task_id}#trial-2",
            output="Trial 2",
        )
        target = build_agent_harness(_collector_config(wait_timeout_s=0.5), store=store)
        run_id = _unique("run")
        target.run_id = run_id
        token = bind_trial(
            TrialContext(task_id=task_id, trial_index=2, trial_id=f"{task_id}#trial-2")
        )
        try:
            result = await target.run(Task(id=task_id, input="q"))
        finally:
            reset_trial(token)
            target.close()
        assert result.status == "success"
        assert result.trial_id == f"{task_id}#trial-2"
        assert result.output == "Trial 2"
        assert store.get_otel_trace(trial2)["claimed_by_run"] == run_id
        assert store.get_otel_trace(trial2)["claimed_trial_id"] == f"{task_id}#trial-2"
        assert store.get_otel_trace(trial1)["claimed_by_run"] is None
    finally:
        _delete_traces(store, trial1, trial2)


async def test_driver_command_receives_trial_env_and_no_sample_id(
    store: PostgresStore, tmp_path: Path
) -> None:
    env_file = tmp_path / "env.json"
    script_path = tmp_path / "capture_env.py"
    script_path.write_text(
        """import json, os, sys
keys = {
    "trial_id": "XIE_EVAL_TRIAL_ID",
    "task_id": "XIE_EVAL_TASK_ID",
    "trial_index": "XIE_EVAL_TRIAL_INDEX",
    "task_input": "XIE_EVAL_TASK_INPUT",
    "task_metadata": "XIE_EVAL_TASK_METADATA",
    "sample_id": "XIE_EVAL_SAMPLE_ID",
}
data = {key: os.environ.get(name) for key, name in keys.items()}
open(sys.argv[1], "w").write(json.dumps(data))
""",
        encoding="utf-8",
    )
    task_id = _unique("task")
    trial_id = f"{task_id}#trial-3"
    target = build_agent_harness(
        _collector_config(
            wait_timeout_s=0.1,
            agent_command=[sys.executable, str(script_path), str(env_file)],
        ),
        store=store,
    )
    target.run_id = _unique("run")
    token = bind_trial(
        TrialContext(task_id=task_id, trial_index=3, trial_id=trial_id)
    )
    try:
        await target.run(
            Task(id=task_id, input="hello", metadata={"foo": "bar"})
        )
    finally:
        reset_trial(token)
        target.close()
    captured = json.loads(env_file.read_text())
    assert captured["trial_id"] == trial_id
    assert captured["task_id"] == task_id
    assert captured["trial_index"] == "3"
    assert captured["task_input"] == "hello"
    assert json.loads(captured["task_metadata"]) == {"foo": "bar"}
    assert captured["sample_id"] is None


class _DriverServer:
    def __init__(self) -> None:
        self.message_headers: dict[str, str] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return None

            def _json(self, body: dict[str, Any], status: int = 200) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                if self.path == "/v1/auth/login":
                    self._json({"access_token": "token"})
                elif self.path == "/v1/sessions":
                    self._json({"id": "sess-1"}, status=201)
                elif self.path.endswith("/messages"):
                    outer.message_headers = {k.lower(): v for k, v in self.headers.items()}
                    body = (
                        'event: start\ndata: {"session_id": "sess-1", "thread_id": "thread-1"}\n\n'
                        'event: done\ndata: {"status": "idle"}\n\n'
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/v1/sessions/sess-1":
                    self.send_response(204)
                    self.end_headers()
                else:
                    self._json({"detail": "not found"}, status=404)

            def do_DELETE(self):
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()


def test_live_driver_sends_trial_header() -> None:
    with _DriverServer() as server:
        port = server.server.server_address[1]
        env = dict(os.environ)
        env.update(
            {
                "ACT_AGENT_URL": f"http://127.0.0.1:{port}",
                "XIE_EVAL_TRIAL_ID": "t1#trial-2",
                "XIE_EVAL_TASK_ID": "t1",
                "XIE_EVAL_TRIAL_INDEX": "2",
                "XIE_EVAL_TASK_INPUT": "hello",
                "XIE_EVAL_TASK_METADATA": "{}",
                "XIE_EVAL_RUN_ID": "run-1",
            }
        )
        proc = subprocess.run(
            [sys.executable, "scenarios/act_agent/drivers/act_agent_live_driver.py"],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0, proc.stderr
        assert server.message_headers.get("x-xie-eval-trial-id") == "t1#trial-2"
        assert "x-xie-eval-sample-id" not in server.message_headers
