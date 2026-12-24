"""HttpAgentHarness — call an Agent over HTTP and parse the response.

Coze, Dify, and any other Agent-as-a-Service deployments are accessed this
way.  The AgentHarness receives its behaviour entirely from ``config.options``,
so **new Agent services can be added by writing YAML only** — no Python.

Config options
--------------
endpoint          *required*  URL of the Agent API
method            HTTP method  (default POST)
timeout_s         per-request timeout in seconds  (default 60)
headers           dict of HTTP headers  (default {})
request_template  template string supporting ``${input}``, ``${trial_id}``,
                  ``${metadata.<key>}`` substitution.  Use for JSON POST body.
request_path      JSONPath-like string pointing into the dataset row when the
                  request payload should come from the raw task data.
                  (Optional; overrides request_template when given.)
response_path     JSONPath-like string where the final answer lives
                  (default ``"$"``  — the response itself is the answer)
usage_path        optional JSONPath for ``{prompt_tokens, completion_tokens, cost_usd}``
trace_path        optional JSONPath for intermediate steps
trace_mapping     optional dict mapping ``kind`` / ``name`` / ``input`` /
                  ``output`` / ``latency`` inside each intermediate step
                  onto OpenInference :class:`TranscriptStep` fields.
"""

from __future__ import annotations

import time
import uuid
from string import Template
from typing import Any

import httpx

from ..domain import Task, AgentRunResult, Transcript
from .base import AgentHarness, current_trial_id


_VAR_REPLACEMENTS = ("${input}", "${trial_id}", "${task_id}")


def _render_template(template: str, task: Task) -> str:
    """Substitute ``${input}``, ``${trial_id}``, ``${task_id}`` and metadata."""
    text = template.replace("${input}", str(task.input))
    text = text.replace("${trial_id}", str(current_trial_id(task)))
    text = text.replace("${task_id}", str(task.id))
    # metadata key expansion
    if isinstance(task.metadata, dict):
        for key, value in task.metadata.items():
            text = text.replace(f"${{metadata.{key}}}", str(value))
    return text


def _jsonpath_get(obj: Any, path: str | None) -> Any:
    """Tiny JSONPath-lite supporting ``$.a.b[0].c``."""
    if not path or not path.startswith("$"):
        return obj
    cur = obj
    path = path[1:]
    i = 0
    while i < len(path) and cur is not None:
        ch = path[i]
        if ch == ".":
            i += 1
            end = i
            while end < len(path) and path[end] not in "[.":
                end += 1
            key = path[i:end]
            cur = cur.get(key) if isinstance(cur, dict) else None
            i = end
        elif ch == "[":
            bracket = path.find("]", i)
            if bracket < 0:
                return None
            try:
                idx = int(path[i + 1 : bracket])
            except ValueError:
                return None
            cur = cur[idx] if isinstance(cur, list) and 0 <= idx < len(cur) else None
            i = bracket + 1
        else:
            return None
    return cur


class HttpAgentHarness(AgentHarness):
    """AgentHarness that calls an Agent-as-a-Service via HTTP."""

    kind = "http"

    def __init__(self, config) -> None:
        super().__init__(config)
        opts = config.options
        self.endpoint: str = opts.get("endpoint", "")
        self.method: str = str(opts.get("method", "POST")).upper()
        self.timeout_s: float = float(opts.get("timeout_s", 60))
        self.headers: dict[str, str] = dict(opts.get("headers", {}) or {})
        self.request_template: str | None = opts.get("request_template")
        self.request_path: str | None = opts.get("request_path")
        self.response_path: str = opts.get("response_path", "$")
        self.usage_path: str | None = opts.get("usage_path")
        self.trace_path: str | None = opts.get("trace_path")
        self.trace_mapping: dict[str, Any] | None = opts.get("trace_mapping")

    async def run(self, task: Task) -> AgentRunResult:
        trace_id = uuid.uuid4().hex
        t0 = time.perf_counter()

        # Build request payload
        payload: Any
        if self.request_path is not None:
            payload = _jsonpath_get({"task": task.model_dump(mode="json")}, self.request_path)
        elif self.request_template is not None:
            rendered = _render_template(self.request_template, task)
            try:
                import json
                payload = json.loads(rendered)
            except Exception:
                payload = rendered  # plain string body
        else:
            payload = {"input": task.input}

        request_kwargs: dict[str, Any] = {
            "method": self.method,
            "url": self.endpoint,
            "headers": self.headers,
            "timeout": self.timeout_s,
        }
        if isinstance(payload, str) and self.request_template:
            request_kwargs["content"] = payload
        else:
            request_kwargs["json"] = payload

        # Execute HTTP call
        client: httpx.AsyncClient | None = getattr(self, "_client", None)
        try:
            if client is None:
                async with httpx.AsyncClient() as client:
                    resp = await client.request(**request_kwargs)
            else:
                resp = await client.request(**request_kwargs)
        except httpx.TimeoutException:
            elapsed_ms = (time.perf_counter() - t0) * 1000
            return AgentRunResult(
                trial_id=current_trial_id(task),
                output="",
                trace=Transcript(),
                status="timeout",
                error=f"HTTP request timed out after {self.timeout_s}s",
                latency_ms=elapsed_ms,
            )
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = (time.perf_counter() - t0) * 1000
            return AgentRunResult(
                trial_id=current_trial_id(task),
                output="",
                trace=Transcript(),
                status="error",
                error=f"{type(exc).__name__}: {exc}",
                latency_ms=elapsed_ms,
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000

        # Extract final answer
        answer = _jsonpath_get(resp.json(), self.response_path)
        answer_str = answer if isinstance(answer, str) else "" if answer is None else str(answer)

        # Extract usage
        prompt_tokens = completion_tokens = cost_usd = 0
        data = resp.json()
        if self.usage_path:
            usage = _jsonpath_get(data, self.usage_path)
            if isinstance(usage, dict):
                prompt_tokens = int(usage.get("prompt_tokens", 0) or 0)
                completion_tokens = int(usage.get("completion_tokens", 0) or 0)
                cost_usd = float(usage.get("cost_usd", 0.0) or 0.0)

        # Build trace (including optional intermediate steps)
        trace = Transcript.from_http_response(
            trace_id,
            data,
            final_answer=answer_str,
            steps_path=self.trace_path,
            step_mapping=self.trace_mapping,
            run_id="",
            trial_id=current_trial_id(task),
            agent_name=self.name,
        )

        return AgentRunResult(
            trial_id=current_trial_id(task),
            output=answer_str,
            trace=trace,
            status="success",
            latency_ms=elapsed_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=cost_usd,
        )
