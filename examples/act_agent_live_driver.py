"""Drive a live act-agent HTTP session for one evaluation sample.

The OtelTarget launches this command with ``XIE_EVAL_SAMPLE_INPUT`` and
``XIE_EVAL_SAMPLE_METADATA``.  The script logs in, creates a session, sends the
creation request, confirms the HITL interrupt, then prints the session and
thread ids as JSON.  Spans exported by act-agent over OTLP carry
``langsmith.metadata.session_id`` / ``thread_id``, which the evaluator uses to
correlate the trace to this sample.

Required act-agent configuration (a separate instance is fine):
    ACT_AGENT_OTEL_ENABLED=true
    ACT_AGENT_OTEL_ENDPOINT=http://127.0.0.1:4318/v1/traces
    # optional, when the receiver has auth enabled:
    ACT_AGENT_OTEL_HEADERS=authorization=Bearer <token>
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import httpx


def _iter_sse(response: httpx.Response):
    event = "message"
    data_lines: list[str] = []
    for line in response.iter_lines():
        if line == "":
            if data_lines:
                payload = "\n".join(data_lines)
                try:
                    data = json.loads(payload)
                except json.JSONDecodeError:
                    data = {"raw": payload}
                yield event, data
            event = "message"
            data_lines = []
            continue
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    if data_lines:
        try:
            data = json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            data = {"raw": "\n".join(data_lines)}
        yield event, data


def _turn(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    *,
    message: str | None = None,
    resume: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    body = {"message": message} if message is not None else {"answer": resume}
    start: dict[str, Any] = {}
    done: dict[str, Any] = {}
    with client.stream("POST", url, headers=headers, json=body) as response:
        response.raise_for_status()
        for event, data in _iter_sse(response):
            if event == "start":
                start = data
            elif event == "done":
                done = data
            elif event == "error":
                raise RuntimeError(data.get("message") or "act-agent returned an error")
    return start, done


def main() -> int:
    base_url = os.environ.get("ACT_AGENT_URL", "http://127.0.0.1:8088").rstrip("/")
    tenant = os.environ.get("ACT_AGENT_TENANT", "default")
    username = os.environ.get("ACT_AGENT_USERNAME", "admin")
    password = os.environ.get("ACT_AGENT_PASSWORD", "admin123")
    sample_id = os.environ.get("XIE_EVAL_SAMPLE_ID", "").strip()
    run_id = os.environ.get("XIE_EVAL_RUN_ID", "").strip()
    message = os.environ.get("XIE_EVAL_SAMPLE_INPUT", "").strip()
    # Dataset templates can reference the current run/sample so multi-step
    # cases use a fresh, collision-free entity name on every run.
    message = message.replace("{{run_id}}", run_id).replace(
        "{{sample_id}}", sample_id
    )
    metadata = json.loads(os.environ.get("XIE_EVAL_SAMPLE_METADATA") or "{}")
    confirmation = str(
        metadata.get("confirmation") or "确认创建"
    ).strip().replace("{{run_id}}", run_id)

    if not message:
        print("XIE_EVAL_SAMPLE_INPUT is empty", file=sys.stderr)
        return 2

    with httpx.Client(timeout=300) as client:
        login = client.post(
            f"{base_url}/v1/auth/login",
            json={"tenant": tenant, "username": username, "password": password},
        )
        login.raise_for_status()
        token = login.json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}
        if sample_id:
            # act-agent maps this header to the `xie_eval.sample_id` span attr.
            auth["X-Xie-Eval-Sample-Id"] = sample_id

        session_response = client.post(f"{base_url}/v1/sessions", headers=auth, json={})
        session_response.raise_for_status()
        session_id = session_response.json()["id"]

        start, done = _turn(
            client,
            f"{base_url}/v1/sessions/{session_id}/messages",
            auth,
            message=message,
        )
        thread_id = start.get("thread_id", "")

        if done.get("status") == "awaiting_confirmation":
            resume_start, _ = _turn(
                client,
                f"{base_url}/v1/sessions/{session_id}/resume",
                auth,
                resume=confirmation,
            )
            thread_id = resume_start.get("thread_id") or thread_id

    print(
        json.dumps(
            {
                "session_id": session_id,
                "thread_id": thread_id,
                "confirmation": confirmation,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
