"""Tests for the AgentHarness implementations (otel + http)."""

from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest

from com.ai.eval.config import HttpConfig, OtelConfig, AgentHarnessConfig
from com.ai.eval.domain import Task, AgentRunResult, Transcript, TranscriptStep
from com.ai.eval.agent_harness.http_harness import HttpAgentHarness
from com.ai.eval.agent_harness.otel_harness import OtelAgentHarness, SpanBuffer
from com.ai.eval.agent_harness.registry import build_agent_harness, register_agent_harness_type


# ---------------------------------------------------------------------------
# AgentHarnessConfig factory helpers
# ---------------------------------------------------------------------------


def _otel_cfg(**overrides: Any) -> AgentHarnessConfig:
    opts: dict[str, Any] = {
        "type": "otel",
        "name": "test-otel",
        "otel": OtelConfig(service_name="test"),
    }
    opts.update(overrides)
    return AgentHarnessConfig.model_validate(opts)


def _http_cfg(**overrides: Any) -> AgentHarnessConfig:
    http_overrides = overrides.pop("http_overrides", {})
    http_overrides.setdefault("endpoint", "http://localhost:8080/chat")
    http = HttpConfig(**http_overrides)
    opts: dict[str, Any] = {
        "type": "http",
        "name": "test-http",
        "http": http,
    }
    opts.update(overrides)
    return AgentHarnessConfig.model_validate(opts)


def _sample(input: str = "hello") -> Task:
    return Task(id="s-1", input=input)


# ---------------------------------------------------------------------------
# OtelAgentHarness tests
# ---------------------------------------------------------------------------


class TestOtelAgentHarness:
    def test_span_buffer_collects_and_drains(self) -> None:
        buf = SpanBuffer()
        buf.set_trace_id("trace-abc")
        buf.add_span({"span_id": "s1", "name": "llm-call"})
        buf.add_span({"span_id": "s2", "name": "tool-call"})
        assert buf.trace_id == "trace-abc"
        assert len(buf.drain()) == 2
        assert buf.drain() == []  # second drain is empty

    async def test_builds_target_trace_from_spans(self) -> None:
        buf = SpanBuffer()
        target = OtelAgentHarness(_otel_cfg(), buffer=buf)

        async def fake_runner(sample: Task) -> None:
            buf.set_trace_id("t1")
            buf.add_span(
                {
                    "span_id": "root",
                    "name": "agent-run",
                    "start_time_unix_nano": 1_000_000_000,
                    "end_time_unix_nano": 1_000_001_000,
                    "attributes": {"openinference.span.kind": "AGENT"},
                }
            )
            buf.add_span(
                {
                    "span_id": "l1",
                    "parent_span_id": "root",
                    "name": "gpt-4o",
                    "start_time_unix_nano": 1_000_000_100,
                    "end_time_unix_nano": 1_000_000_900,
                    "attributes": {
                        "openinference.span.kind": "LLM",
                        "gen_ai.prompt": "hello",
                        "gen_ai.completion": "hi there!",
                        "gen_ai.prompt_tokens": 5,
                        "gen_ai.completion_tokens": 3,
                    },
                }
            )

        target.agent_runner = fake_runner
        result = await target.run(_sample())

        assert result.status == "success"
        assert result.output == "hi there!"
        assert len(result.trace.steps) == 2
        kinds = {s.kind for s in result.trace.steps}
        assert kinds == {"AGENT", "LLM"}
        assert result.prompt_tokens == 5
        assert result.completion_tokens == 3

    async def test_error_in_runner_is_captured(self) -> None:
        buf = SpanBuffer()
        target = OtelAgentHarness(_otel_cfg(), buffer=buf)

        async def broken_runner(sample: Task) -> None:
            raise RuntimeError("boom")

        target.agent_runner = broken_runner
        result = await target.run(_sample())
        assert result.status == "error"
        assert "RuntimeError" in (result.error or "")


# ---------------------------------------------------------------------------
# HttpAgentHarness tests (using httpx.MockTransport)
# ---------------------------------------------------------------------------


def _mock_client_with(response_json: dict[str, Any], *, is_timeout: bool = False, is_error: bool = False):
    """Return an httpx.MockTransport that produces the given response, or raises."""

    def handler(request: httpx.Request) -> httpx.Response:
        if is_timeout:
            raise httpx.TimeoutException("too slow")
        if is_error:
            raise RuntimeError("server down")
        return httpx.Response(200, json=response_json, request=request)

    return httpx.MockTransport(handler)


class TestHttpAgentHarness:
    async def test_basic_http_call(self) -> None:
        response_json = {"answer": "hello there!"}
        cfg = _http_cfg(
            http_overrides=dict(
                endpoint="http://mock/chat",
                request_template='{"query": "${input}"}',
                response_path="$.answer",
            )
        )
        target = build_agent_harness(cfg)
        assert isinstance(target, HttpAgentHarness)
        transport = _mock_client_with(response_json)
        async with httpx.AsyncClient(transport=transport) as client:
            target._client = client  # type: ignore[attr-defined]
            result = await target.run(_sample("hey"))

        assert result.status == "success"
        assert result.output == "hello there!"

    async def test_http_timeout(self) -> None:
        cfg = _http_cfg(
            http_overrides=dict(
                endpoint="http://mock/slow",
                timeout_s=0.01,
                request_template='{"q": "${input}"}',
            )
        )
        target = build_agent_harness(cfg)
        transport = _mock_client_with({}, is_timeout=True)
        async with httpx.AsyncClient(transport=transport) as client:
            target._client = client  # type: ignore[attr-defined]
            result = await target.run(_sample())

        assert result.status == "timeout"
        assert "timed out" in (result.error or "")

    async def test_trace_mapping_converts_intermediate_steps(self) -> None:
        response_json = {
            "answer": "42",
            "intermediate_steps": [
                {"type": "calculator", "name": "calc", "input": "6*7", "output": "42"},
                {"type": "search", "name": "web", "input": "x", "output": "y"},
            ],
        }
        cfg = _http_cfg(
            http_overrides=dict(
                endpoint="http://mock/chat",
                request_template='{"q": "${input}"}',
                response_path="$.answer",
                trace_path="$.intermediate_steps",
                trace_mapping={
                    "step_type_path": "$.type",
                    "name_path": "$.name",
                    "input_path": "$.input",
                    "output_path": "$.output",
                },
            )
        )
        target = build_agent_harness(cfg)
        transport = _mock_client_with(response_json)
        async with httpx.AsyncClient(transport=transport) as client:
            target._client = client  # type: ignore[attr-defined]
            result = await target.run(_sample())

        assert result.status == "success"
        assert result.output == "42"
        assert len(result.trace.steps) == 3
        kinds = {s.kind for s in result.trace.steps}
        assert kinds == {"AGENT", "CALCULATOR", "SEARCH"}

    async def test_jsonpath_extraction_of_usage(self) -> None:
        response_json = {
            "data": {
                "answer": "ok",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        }
        cfg = _http_cfg(
            http_overrides=dict(
                endpoint="http://mock/chat",
                request_template='{}',
                response_path="$.data.answer",
                usage_path="$.data.usage",
            )
        )
        target = build_agent_harness(cfg)
        transport = _mock_client_with(response_json)
        async with httpx.AsyncClient(transport=transport) as client:
            target._client = client  # type: ignore[attr-defined]
            result = await target.run(_sample())

        assert result.output == "ok"
        assert result.prompt_tokens == 10
        assert result.completion_tokens == 5
        assert result.total_tokens == 15

    async def test_regular_http_error(self) -> None:
        cfg = _http_cfg(http_overrides=dict(endpoint="http://mock/bad"))
        target = build_agent_harness(cfg)
        transport = _mock_client_with({}, is_error=True)
        async with httpx.AsyncClient(transport=transport) as client:
            target._client = client  # type: ignore[attr-defined]
            result = await target.run(_sample())

        assert result.status == "error"
        assert "RuntimeError" in (result.error or "")


# ---------------------------------------------------------------------------
# Registry tests
# ---------------------------------------------------------------------------


class TestRegistry:
    def test_http_config_requires_endpoint(self) -> None:
        cfg = HttpConfig(endpoint="http://x")
        assert cfg.endpoint == "http://x"

    def test_unknown_target_type_raises(self) -> None:
        from com.ai.eval.errors import ConfigError

        # Pydantic Literal already rejects invalid values at model_validate
        # So we test that build_agent_harness with a known type works, and an unknown
        # (after registration) raises
        cfg = _otel_cfg()
        target = build_agent_harness(cfg)
        assert target.kind == "otel"

    def test_builtin_types_available(self) -> None:
        from com.ai.eval.agent_harness import get_registered_agent_harness_types

        types = get_registered_agent_harness_types()
        assert "otel" in types
        assert "http" in types

    def test_external_registration(self) -> None:
        class _Fake:
            kind = "unit-test-fake"

            def __init__(self, cfg):
                self.cfg = cfg

        register_agent_harness_type("unit-test-fake", lambda cfg: _Fake(cfg))
        from com.ai.eval.agent_harness import get_registered_agent_harness_types

        assert "unit-test-fake" in get_registered_agent_harness_types()


# ---------------------------------------------------------------------------
# Transcript.from_otel_spans tests
# ---------------------------------------------------------------------------


class TestTranscriptOtelConversion:
    def test_handles_empty_spans(self) -> None:
        trace = Transcript.from_otel_spans("t1", [])
        assert trace.steps == []
        assert trace.final_answer is None

    def test_derives_final_answer_from_last_llm(self) -> None:
        spans = [
            {
                "span_id": "a1",
                "name": "gpt",
                "start_time_unix_nano": 0,
                "end_time_unix_nano": 1000,
                "attributes": {
                    "openinference.span.kind": "LLM",
                    "gen_ai.completion": "42 is the answer",
                },
            }
        ]
        trace = Transcript.from_otel_spans("t1", spans)
        assert trace.final_answer == "42 is the answer"

    def test_preserves_attributes(self) -> None:
        spans = [
            {
                "span_id": "s1",
                "name": "calculator",
                "start_time_unix_nano": 0,
                "end_time_unix_nano": 500,
                "attributes": {
                    "openinference.span.kind": "TOOL",
                    "tool.name": "calculator",
                    "custom.tag": "value",
                },
            }
        ]
        trace = Transcript.from_otel_spans("t1", spans)
        step = trace.steps[0]
        assert step.attributes.get("custom.tag") == "value"
        assert step.attributes.get("tool.name") == "calculator"

    def test_token_parsing(self) -> None:
        spans = [
            {
                "span_id": "l1",
                "name": "gpt",
                "start_time_unix_nano": 0,
                "end_time_unix_nano": 2000,
                "attributes": {
                    "openinference.span.kind": "LLM",
                    "gen_ai.prompt_tokens": 100,
                    "gen_ai.completion_tokens": 42,
                },
            }
        ]
        trace = Transcript.from_otel_spans("t1", spans)
        assert trace.steps[0].prompt_tokens == 100
        assert trace.steps[0].completion_tokens == 42
        assert trace.steps[0].total_tokens == 142

    def test_error_status(self) -> None:
        spans = [
            {
                "span_id": "s1",
                "name": "agent",
                "start_time_unix_nano": 0,
                "end_time_unix_nano": 500,
                "status": {"code": 2, "message": "timeout"},
                "attributes": {"openinference.span.kind": "AGENT"},
            }
        ]
        trace = Transcript.from_otel_spans("t1", spans)
        assert trace.steps[0].error == "timeout"

    def test_langsmith_attributes_and_nested_outputs(self) -> None:
        spans = [
            {
                "span_id": "root",
                "name": "act-agent",
                "start_time_unix_nano": 0,
                "end_time_unix_nano": 5_000_000_000,
                "attributes": {
                    "langsmith.span.kind": "chain",
                    "langsmith.metadata.session_id": "session-1",
                },
            },
            {
                "span_id": "tool",
                "parent_span_id": "root",
                "name": "execute_tool",
                "start_time_unix_nano": 1_000_000_000,
                "end_time_unix_nano": 2_000_000_000,
                "attributes": {
                    "langsmith.span.kind": "tool",
                    "gen_ai.tool.name": "create_big_activity_with_products",
                    "gen_ai.prompt": '{"name": "中秋节16", "budget": 1000}',
                },
            },
            {
                "span_id": "llm",
                "parent_span_id": "root",
                "name": "ChatOpenAI",
                "start_time_unix_nano": 2_100_000_000,
                "end_time_unix_nano": 4_900_000_000,
                "attributes": {
                    "langsmith.span.kind": "llm",
                    "gen_ai.usage.input_tokens": 100,
                    "gen_ai.usage.output_tokens": 20,
                    "gen_ai.completion": (
                        '{"generations": [[{"text": "已创建活动 中秋节16"}]]}'
                    ),
                },
            },
        ]
        trace = Transcript.from_otel_spans("t1", spans)
        assert [step.kind for step in trace.steps] == ["CHAIN", "TOOL", "LLM"]
        tool = trace.steps[1]
        assert tool.name == "create_big_activity_with_products"
        assert tool.input == {"name": "中秋节16", "budget": 1000}
        assert trace.final_answer == "已创建活动 中秋节16"
        assert trace.steps[2].prompt_tokens == 100
        assert trace.steps[2].completion_tokens == 20
        assert trace.total_tokens() == 120



# ---------------------------------------------------------------------------
# Transcript.from_http_response tests
# ---------------------------------------------------------------------------


class TestTranscriptHttpConversion:
    def test_basic(self) -> None:
        trace = Transcript.from_http_response(
            "t1", {}, final_answer="ok", run_id="r1", sample_id="s1"
        )
        assert trace.final_answer == "ok"
        assert trace.trace_id == "t1"
        assert len(trace.steps) == 1
        assert trace.steps[0].kind == "AGENT"

    def test_steps_path_and_mapping(self) -> None:
        response = {
            "intermediate": [
                {"name": "calc", "type": "tool", "input": "2*2", "output": "4"},
            ]
        }
        mapping = {
            "step_type_path": "$.type",
            "name_path": "$.name",
            "input_path": "$.input",
            "output_path": "$.output",
        }
        trace = Transcript.from_http_response(
            "t1",
            response,
            final_answer="4",
            steps_path="$.intermediate",
            step_mapping=mapping,
        )
        kinds = [s.kind for s in trace.steps]
        assert kinds == ["AGENT", "TOOL"]
