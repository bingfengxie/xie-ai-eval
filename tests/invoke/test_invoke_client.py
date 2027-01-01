from __future__ import annotations

import json

import httpx

from com.ai.eval.invoke import client as invoke_client
from com.ai.eval.invoke.client import call_act_agent

REAL_CLIENT = httpx.Client


def _sse(events: list[tuple[str, dict]]) -> bytes:
    lines = []
    for name, data in events:
        lines.append(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n")
    return "".join(lines).encode("utf-8")


def _system(**overrides):
    payload = {
        "base_url": "http://act.local",
        "tenant": "default",
        "username": "admin",
        "password": "pw",
        "timeout_s": 10,
    }
    payload.update(overrides)
    return payload


def _trial(**snapshot_overrides):
    snapshot = {
        "id": "t1",
        "kinds": ["capability"],
        "input": "run={{run_id}} task={{task_id}} trial={{trial_id}}",
        "confirmation": ["确认创建"],
        "graders": {"scoring": {"mode": "binary"}, "items": []},
    }
    snapshot.update(snapshot_overrides)
    return {
        "id": 77,
        "run_id": 55,
        "task_id": "t1",
        "trial_index": 1,
        "task_snapshot": snapshot,
    }


def _install(monkeypatch, handler):
    def factory(*args, **kwargs):
        kwargs.pop("timeout", None)
        return REAL_CLIENT(transport=httpx.MockTransport(handler), timeout=10)

    monkeypatch.setattr(invoke_client.httpx, "Client", factory)


def test_success_flow_renders_templates_and_cleans_session(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        requests.append((request.method, request.url.path, dict(request.headers), body))
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.method == "POST" and request.url.path == "/v1/sessions":
            return httpx.Response(200, json={"id": "sess-1"})
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("start", {"session_id": "sess-1", "thread_id": "thr-1"}),
                        ("token", {"text": "最终"}),
                        ("token", {"text": "回答"}),
                        ("done", {"status": "idle"}),
                    ]
                ),
                headers={"content-type": "text/event-stream"},
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected request {request.method} {request.url}")

    _install(monkeypatch, handler)
    result = call_act_agent(_system(), _trial(), run_id=55)
    assert result["invoke_status"] == "success"
    assert result["output"] == "最终回答"
    assert result["error"] is None

    message_req = next(r for r in requests if r[1].endswith("/messages"))
    assert message_req[3]["message"] == "run=55 task=t1 trial=77"
    assert message_req[2]["x-xie-eval-trial-id"] == "77"
    assert message_req[2]["authorization"] == "Bearer tok"
    delete_req = next(r for r in requests if r[0] == "DELETE")
    assert delete_req[1] == "/v1/sessions/sess-1"


def test_interrupt_resume_with_confirmation(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        requests.append((request.method, request.url.path, dict(request.headers), body))
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.method == "POST" and request.url.path == "/v1/sessions":
            return httpx.Response(200, json={"id": "sess-2"})
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("start", {"session_id": "sess-2", "thread_id": "thr-2"}),
                        ("token", {"text": "请确认"}),
                        ("interrupt", {"payload": {"action": "create"}}),
                        ("done", {"status": "awaiting_confirmation"}),
                    ]
                ),
            )
        if request.url.path.endswith("/resume"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("start", {"thread_id": "thr-2"}),
                        ("token", {"text": "已完成创建"}),
                        ("done", {"status": "idle"}),
                    ]
                ),
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected {request.url}")

    _install(monkeypatch, handler)
    trial = _trial(confirmation=["确认{{run_id}}"])
    result = call_act_agent(_system(), trial, run_id=55)
    assert result["invoke_status"] == "success"
    assert result["output"] == "已完成创建"
    resume = next(r for r in requests if r[1].endswith("/resume"))
    assert resume[3] == {"answer": "确认55"}
    assert resume[2]["x-xie-eval-trial-id"] == "77"
    assert result["hitl"]["state"] == "approved"
    assert result["hitl"]["rounds"][0]["answer"] == "确认55"
    assert any(r[0] == "DELETE" for r in requests)


def test_interrupt_exceeds_confirmation_list_becomes_hitl_pending(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        requests.append((request.method, request.url.path, body))
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.method == "POST" and request.url.path == "/v1/sessions":
            return httpx.Response(200, json={"id": "sess-3"})
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("start", {"thread_id": "thr-3"}),
                        ("interrupt", {"payload": {"action": "a"}}),
                        ("done", {"status": "awaiting_confirmation"}),
                    ]
                ),
            )
        if request.url.path.endswith("/resume"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("interrupt", {"payload": {"action": "b"}}),
                        ("done", {"status": "awaiting_confirmation"}),
                    ]
                ),
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected {request.url}")

    _install(monkeypatch, handler)
    result = call_act_agent(_system(), _trial(confirmation=["确认"]), run_id=55)
    assert result["invoke_status"] == "hitl_pending"
    assert result["output"] is None
    assert result["hitl"]["state"] == "awaiting_confirmation"
    assert result["hitl"]["payload"] == {"action": "b"}
    assert result["hitl"]["rounds"] == [{"round": 1, "answer": "确认", "state": "awaiting_confirmation"}]
    assert len([r for r in requests if r[1].endswith("/resume")]) == 1
    assert not any(r[0] == "DELETE" for r in requests)


def test_interrupt_without_confirmation_is_hitl_pending_without_resume(monkeypatch):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.method == "POST" and request.url.path == "/v1/sessions":
            return httpx.Response(200, json={"id": "sess-4"})
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                content=_sse(
                    [
                        ("start", {"thread_id": "thr-4"}),
                        ("interrupt", {"payload": {"action": "x"}}),
                        ("done", {"status": "awaiting_confirmation"}),
                    ]
                ),
            )
        if request.method == "DELETE":
            return httpx.Response(200, json={})
        raise AssertionError(f"unexpected {request.url}")

    _install(monkeypatch, handler)
    result = call_act_agent(_system(), _trial(confirmation=None), run_id=55)
    assert result["invoke_status"] == "hitl_pending"
    assert not any(path.endswith("/resume") for _, path in requests)
    assert not any(method == "DELETE" for method, _ in requests)


def test_error_and_timeout_and_env_expansion(monkeypatch):
    def fail_login(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/login":
            return httpx.Response(500, text="server error")
        raise AssertionError("should not continue")

    _install(monkeypatch, fail_login)
    result = call_act_agent(_system(), _trial(), run_id=55)
    assert result["invoke_status"] == "error"
    assert "login failed" in result["error"]

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _install(monkeypatch, timeout_handler)
    result = call_act_agent(_system(), _trial(), run_id=55)
    assert result["invoke_status"] == "timeout"
    assert "timeout" in result["error"]

    monkeypatch.delenv("MISSING_PW_ENV", raising=False)
    result = call_act_agent(_system(password="${MISSING_PW_ENV}"), _trial(), run_id=55)
    assert result["invoke_status"] == "error"
    assert "MISSING_PW_ENV" in result["error"]


def test_missing_session_id_is_error(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/auth/login":
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(200, json={})

    _install(monkeypatch, handler)
    result = call_act_agent(_system(), _trial(), run_id=55)
    assert result["invoke_status"] == "error"
    assert "missing id" in result["error"]
