"""Call the act-agent HTTP API for one trial (design doc section 6)."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from ..core.templates import expand_env, render_text, task_template_values

logger = logging.getLogger(__name__)


def _iter_sse(lines: Any):
    event = "message"
    data_lines: list[str] = []
    for raw_line in lines:
        line = raw_line if isinstance(raw_line, str) else str(raw_line)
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
        payload = "\n".join(data_lines)
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            data = {"raw": payload}
        yield event, data


def _turn(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None, str]:
    start: dict[str, Any] = {}
    done: dict[str, Any] = {}
    interrupt: dict[str, Any] | None = None
    error_message: str | None = None
    token_parts: list[str] = []
    message_content: str | None = None
    with client.stream("POST", url, headers=headers, json=body) as response:
        if response.status_code >= 400:
            text = ""
            try:
                text = response.read().decode("utf-8", errors="replace")[:500]
            except Exception:  # noqa: BLE001
                logger.debug("failed to read act-agent error body url=%s", url, exc_info=True)
            raise RuntimeError(
                f"HTTP {response.status_code} from {url}: {text or response.reason_phrase}"
            )
        for event, data in _iter_sse(response.iter_lines()):
            if event == "start":
                start = data if isinstance(data, dict) else {}
            elif event == "token":
                if isinstance(data, dict):
                    text = data.get("text")
                    if isinstance(text, str):
                        token_parts.append(text)
            elif event == "message":
                if isinstance(data, dict):
                    content = data.get("content") or data.get("text") or data.get("message")
                    if isinstance(content, str):
                        message_content = content
            elif event == "done":
                done = data if isinstance(data, dict) else {}
            elif event == "interrupt":
                if isinstance(data, dict) and isinstance(data.get("payload"), dict):
                    interrupt = data["payload"]
                elif isinstance(data, dict):
                    interrupt = data
            elif event == "error":
                if isinstance(data, dict):
                    error_message = str(
                        data.get("message") or data.get("error") or json.dumps(data, ensure_ascii=False)
                    )
                else:
                    error_message = str(data)
    if error_message:
        raise RuntimeError(error_message)
    output = "".join(token_parts).strip()
    if not output and message_content is not None:
        output = message_content.strip()
    if not output and isinstance(done, dict):
        for key in ("output", "answer", "content", "text"):
            value = done.get(key)
            if isinstance(value, str) and value.strip():
                output = value.strip()
                break
    return start, done, interrupt, output


def _failure(status: str, error: str) -> dict[str, Any]:
    return {"invoke_status": status, "output": None, "error": error, "hitl": None}


def call_act_agent(
    system: dict[str, Any], trial: dict[str, Any], run_id: Any
) -> dict[str, Any]:
    """Execute the four-step act-agent flow for one trial.

    Returns ``{invoke_status, output, error, hitl}``.
    """
    task_snapshot = trial.get("task_snapshot") or {}
    values = task_template_values(
        run_id=run_id,
        task_id=trial.get("task_id") or task_snapshot.get("id", ""),
        trial_id=trial.get("id", ""),
        trial_index=trial.get("trial_index"),
    )
    input_text = render_text(str(task_snapshot.get("input") or ""), values)
    raw_confirmation = task_snapshot.get("confirmation")
    confirmations: list[str] | None = None
    if raw_confirmation is not None:
        if isinstance(raw_confirmation, str):
            confirmations = [render_text(raw_confirmation, values)]
        else:
            confirmations = [render_text(str(item), values) for item in raw_confirmation]

    try:
        base_url = str(expand_env(str(system["base_url"]), strict=True)).rstrip("/")
        tenant = str(expand_env(str(system["tenant"]), strict=True))
        username = str(expand_env(str(system["username"]), strict=True))
        password = str(expand_env(str(system["password"]), strict=True))
    except ValueError as exc:
        return _failure("error", str(exc))
    timeout_s = float(system.get("timeout_s") or 300)
    trial_header = str(trial.get("id", ""))

    client = httpx.Client(timeout=timeout_s)
    session_id = ""
    keep_session = False
    try:
        login = client.post(
            f"{base_url}/v1/auth/login",
            json={"tenant": tenant, "username": username, "password": password},
        )
        if login.status_code >= 400:
            return _failure(
                "error",
                f"login failed HTTP {login.status_code}: {login.text[:500]}",
            )
        token = str(login.json().get("access_token") or "")
        if not token:
            return _failure("error", "login response missing access_token")
        plain_headers = {"Authorization": f"Bearer {token}"}
        headers = dict(plain_headers)
        if trial_header:
            headers["X-Xie-Eval-Trial-Id"] = trial_header

        session_response = client.post(
            f"{base_url}/v1/sessions", headers=headers, json={}
        )
        if session_response.status_code == 429:
            detail = ""
            try:
                detail = str(session_response.json().get("detail") or "")
            except ValueError:
                detail = session_response.text[:200]
            return _failure(
                "error",
                "act-agent session limit reached (HTTP 429): "
                + (detail or "too many active sessions"),
            )
        if session_response.status_code >= 400:
            return _failure(
                "error",
                f"create session failed HTTP {session_response.status_code}: "
                f"{session_response.text[:500]}",
            )
        session_id = str(session_response.json().get("id") or "")
        if not session_id:
            return _failure("error", "create session response missing id")

        start, done, interrupt, turn_output = _turn(
            client,
            f"{base_url}/v1/sessions/{session_id}/messages",
            headers,
            {"message": input_text},
        )
        thread_id = str(start.get("thread_id") or "")
        rounds: list[dict[str, Any]] = []
        round_index = 0
        hitl_pending = False
        last_payload = interrupt
        last_output = turn_output

        while done.get("status") == "awaiting_confirmation":
            if interrupt is None:
                hitl_pending = True
                break
            last_payload = interrupt
            if confirmations is None or round_index >= len(confirmations):
                hitl_pending = True
                break
            answer = confirmations[round_index]
            resume_start, done, next_interrupt, resume_output = _turn(
                client,
                f"{base_url}/v1/sessions/{session_id}/resume",
                headers,
                {"answer": answer},
            )
            thread_id = str(resume_start.get("thread_id") or thread_id)
            rounds.append(
                {
                    "round": round_index + 1,
                    "answer": answer,
                    "state": "awaiting_confirmation" if next_interrupt is not None else "approved",
                }
            )
            if resume_output:
                last_output = resume_output
            interrupt = next_interrupt
            round_index += 1

        if done.get("status") in {"error", "failed"}:
            return _failure("error", f"act-agent turn failed: status={done.get('status')}")

        if hitl_pending:
            keep_session = True
            hitl = {
                "state": "awaiting_confirmation",
                "payload": last_payload,
                "rounds": rounds,
                "session_id": session_id,
                "thread_id": thread_id,
            }
            return {
                "invoke_status": "hitl_pending",
                "output": None,
                "error": None,
                "hitl": hitl,
            }

        hitl = (
            {
                "state": "approved",
                "rounds": rounds,
                "session_id": session_id,
                "thread_id": thread_id,
            }
            if rounds
            else {
                "state": "none",
                "rounds": [],
                "session_id": session_id,
                "thread_id": thread_id,
            }
        )
        return {
            "invoke_status": "success",
            "output": last_output,
            "error": None,
            "hitl": hitl,
        }
    except httpx.TimeoutException as exc:
        return _failure("timeout", f"timeout after {timeout_s}s: {exc}")
    except Exception as exc:  # noqa: BLE001 - any call failure is recorded on the trial
        return _failure("error", f"{type(exc).__name__}: {exc}")
    finally:
        if session_id and not keep_session:
            try:
                client.delete(
                    f"{base_url}/v1/sessions/{session_id}", headers=plain_headers
                )
            except Exception:  # noqa: BLE001 - best effort cleanup
                logger.warning(
                    "act-agent session cleanup failed trial_id=%s session_id=%s",
                    trial_header,
                    session_id,
                    exc_info=True,
                )
        client.close()
