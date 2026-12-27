"""Drive a live act-agent HTTP session for one evaluation Trial.

The OtelAgentHarness launches this command with ``XIE_EVAL_TRIAL_ID``,
``XIE_EVAL_TASK_ID``, ``XIE_EVAL_TRIAL_INDEX`` and task input/metadata.  The
script logs in, creates a session, sends the creation request, confirms the
HITL interrupt, then prints the session and thread ids as JSON.  Spans exported
by act-agent over OTLP carry ``xie_eval.trial_id`` and LangSmith session/thread
metadata used to correlate the trace to this Trial.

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
import time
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
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    body = {"message": message} if message is not None else {"answer": resume}
    start: dict[str, Any] = {}
    done: dict[str, Any] = {}
    interrupt: dict[str, Any] | None = None
    with client.stream("POST", url, headers=headers, json=body) as response:
        response.raise_for_status()
        for event, data in _iter_sse(response):
            if event == "start":
                start = data
            elif event == "done":
                done = data
            elif event == "interrupt":
                interrupt = data
            elif event == "error":
                raise RuntimeError(data.get("message") or "act-agent returned an error")
    return start, done, interrupt


def _interrupt_payload(data: dict[str, Any] | None) -> dict[str, Any] | None:
    """SSE interrupt frames are serialized as {"payload": <interrupt>}."""
    if isinstance(data, dict) and isinstance(data.get("payload"), dict):
        return data["payload"]
    return data


def main() -> int:
    base_url = os.environ.get("ACT_AGENT_URL", "http://127.0.0.1:8088").rstrip("/")
    tenant = os.environ.get("ACT_AGENT_TENANT", "default")
    username = os.environ.get("ACT_AGENT_USERNAME", "admin")
    password = os.environ.get("ACT_AGENT_PASSWORD", "admin123")
    trial_id = os.environ.get("XIE_EVAL_TRIAL_ID", "").strip()
    task_id = os.environ.get("XIE_EVAL_TASK_ID", "").strip()
    run_id = os.environ.get("XIE_EVAL_RUN_ID", "").strip()
    message = os.environ.get("XIE_EVAL_TASK_INPUT", "").strip()
    # Task input templates can reference the current run/task/trial so
    # multi-step cases use a fresh, collision-free entity name on every run.
    message = (
        message.replace("{{run_id}}", run_id)
        .replace("{{task_id}}", task_id)
        .replace("{{trial_id}}", trial_id)
    )
    metadata = json.loads(os.environ.get("XIE_EVAL_TASK_METADATA") or "{}")
    confirmation = (
        str(metadata.get("confirmation") or "确认创建")
        .strip()
        .replace("{{run_id}}", run_id)
        .replace("{{task_id}}", task_id)
        .replace("{{trial_id}}", trial_id)
    )
    hitl_meta = metadata.get("hitl") if isinstance(metadata.get("hitl"), dict) else {}
    hitl_decision = str(hitl_meta.get("decision") or "confirm").strip().lower()
    raw_decisions = hitl_meta.get("decisions")
    decisions = (
        [str(item).strip().lower() for item in raw_decisions]
        if isinstance(raw_decisions, list) and raw_decisions
        else [hitl_decision]
    )
    raw_confirmations = hitl_meta.get("confirmations")
    confirmations = (
        [str(item).strip() for item in raw_confirmations]
        if isinstance(raw_confirmations, list) and raw_confirmations
        else [confirmation]
    )
    try:
        hitl_delay_s = max(0.0, float(hitl_meta.get("delay_s") or 0.0))
    except (TypeError, ValueError):
        hitl_delay_s = 0.0
    try:
        max_rounds = max(1, int(hitl_meta.get("max_rounds") or 5))
    except (TypeError, ValueError):
        max_rounds = 5

    if not message:
        print("XIE_EVAL_TASK_INPUT is empty", file=sys.stderr)
        return 2

    keep_session = os.environ.get("ACT_AGENT_KEEP_SESSION", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    session_id = ""
    thread_id = ""
    hitl: dict[str, Any] | None = None
    with httpx.Client(timeout=300) as client:
        login = client.post(
            f"{base_url}/v1/auth/login",
            json={"tenant": tenant, "username": username, "password": password},
        )
        login.raise_for_status()
        token = login.json()["access_token"]
        plain_auth = {"Authorization": f"Bearer {token}"}
        auth = dict(plain_auth)
        if trial_id:
            # act-agent maps this header to the `xie_eval.trial_id` span attr
            # and selects the dedicated eval LLM API key when configured.
            auth["X-Xie-Eval-Trial-Id"] = trial_id

        try:
            session_response = client.post(
                f"{base_url}/v1/sessions", headers=plain_auth, json={}
            )
            if session_response.status_code == 429:
                detail = ""
                try:
                    detail = str(session_response.json().get("detail") or "")
                except ValueError:
                    detail = session_response.text[:200]
                raise RuntimeError(
                    f"act-agent session limit reached (HTTP 429): "
                    f"{detail or 'too many active sessions'}. "
                    "Delete old sessions (DELETE /v1/sessions/{id}) or raise "
                    "ACT_AGENT_MAX_CONCURRENT_SESSIONS_PER_TENANT."
                )
            session_response.raise_for_status()
            session_id = session_response.json()["id"]

            start, done, interrupt = _turn(
                client,
                f"{base_url}/v1/sessions/{session_id}/messages",
                auth,
                message=message,
            )
            thread_id = start.get("thread_id", "")
            if interrupt is not None:
                rounds: list[dict[str, Any]] = []
                current_interrupt = interrupt
                last_payload = _interrupt_payload(interrupt)
                round_no = 0
                # A resume turn may itself trigger another write/HITL; keep
                # answering until the graph stops asking or max_rounds is hit.
                while (
                    done.get("status") == "awaiting_confirmation"
                    and current_interrupt is not None
                    and round_no < max_rounds
                ):
                    decision = decisions[min(round_no, len(decisions) - 1)]
                    if decision == "defer":
                        break
                    if hitl_delay_s:
                        time.sleep(hitl_delay_s)
                    answer = (
                        "取消"
                        if decision == "reject"
                        else confirmations[min(round_no, len(confirmations) - 1)]
                    )
                    resume_start, done, next_interrupt = _turn(
                        client,
                        f"{base_url}/v1/sessions/{session_id}/resume",
                        auth,
                        resume=answer,
                    )
                    thread_id = resume_start.get("thread_id") or thread_id
                    rounds.append(
                        {
                            "round": round_no + 1,
                            "decision": decision,
                            "state": (
                                "awaiting_confirmation"
                                if next_interrupt is not None
                                else (
                                    "cancelled"
                                    if decision == "reject"
                                    else "approved"
                                )
                            ),
                            "payload": last_payload,
                        }
                    )
                    current_interrupt = next_interrupt
                    if next_interrupt is not None:
                        last_payload = _interrupt_payload(next_interrupt)
                    round_no += 1

                if current_interrupt is not None:
                    state = "awaiting_confirmation"
                    payload = last_payload
                elif rounds:
                    state = rounds[-1]["state"]
                    payload = rounds[-1]["payload"]
                else:
                    state = "awaiting_confirmation"
                    payload = last_payload
                hitl = {"state": state, "payload": payload, "rounds": rounds}
            if hitl is not None and hitl.get("state") == "awaiting_confirmation":
                # Keep pending HITL sessions so a human (or `xie-eval
                # reconcile`) can resume them after the run.
                keep_session = True
        finally:
            # act-agent caps active sessions per tenant (default 50) and eval
            # runs create one session per Trial.  Clean up finished sessions
            # so repeated runs don't exhaust the quota with HTTP 429.
            if session_id and not keep_session:
                try:
                    client.delete(
                        f"{base_url}/v1/sessions/{session_id}", headers=plain_auth
                    )
                except httpx.HTTPError:
                    pass

    payload = {
        "session_id": session_id,
        "thread_id": thread_id,
        "confirmation": confirmation,
    }
    if hitl is not None:
        payload["hitl"] = hitl
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
