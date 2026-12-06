"""A minimal LangChain ReAct agent used as the reference system under test.

The loop is intentionally explicit rather than hidden inside a framework
helper: every Thought / Action / Observation is recorded in the trace, which
is exactly what an evaluation platform needs in order to explain failures.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.tools import BaseTool

from ..config import TargetConfig
from ..models import EvalSample, TargetResult, TargetTrace, ToolCallRecord
from .base import BaseTarget, Usage, compute_cost, truncate, usage_from_messages
from .direct import format_context
from .knowledge import build_knowledge_base
from .tools import build_tools

REACT_SYSTEM_TEMPLATE = """{persona}

You are a ReAct agent. Solve the task step by step and use tools when needed.

Available tools: {tool_names}

Tool details:
{tool_details}

Respond using exactly this format:

Thought: your reasoning for the next step
Action: one of [{tool_names}]
Action Input: a valid JSON object with the tool arguments

After you receive an Observation, continue with another Thought/Action pair,
or finish with:

Thought: I now know the final answer
Final Answer: the final answer to the user

Rules:
- Use at most one tool per turn.
- Action Input MUST be valid JSON, for example {{"expression": "12 * 7"}}.
- Never invent an Observation; the system provides it.
- If no tool is needed, answer directly with Final Answer.
"""

FINAL_RE = re.compile(r"Final Answer\s*:\s*(.*)", re.IGNORECASE | re.DOTALL)
ACTION_RE = re.compile(r"Action\s*:\s*([^\n]+)", re.IGNORECASE)
ACTION_INPUT_RE = re.compile(
    r"Action Input\s*:\s*(.*?)(?=\n\s*(?:Observation|Thought|Action|Final Answer)\s*:|\Z)",
    re.IGNORECASE | re.DOTALL,
)


class ReActParseError(ValueError):
    pass


def parse_react_response(text: str) -> tuple[str, str | None, dict[str, Any] | None]:
    """Return ``(kind, action, arguments)`` where kind is final/action/invalid."""

    final_match = FINAL_RE.search(text)
    if final_match:
        answer = final_match.group(1).strip()
        if answer:
            return "final", None, None
    action_match = ACTION_RE.search(text)
    if not action_match:
        raise ReActParseError("response contains neither Final Answer nor Action")
    action = action_match.group(1).strip()
    if not action:
        raise ReActParseError("Action is empty")

    input_match = ACTION_INPUT_RE.search(text)
    if not input_match:
        raise ReActParseError("Action is missing Action Input")
    raw_arguments = _strip_code_fence(input_match.group(1).strip())
    try:
        arguments = json.loads(raw_arguments)
    except json.JSONDecodeError as exc:
        raise ReActParseError(f"Action Input is not valid JSON: {exc}") from exc
    if not isinstance(arguments, dict):
        raise ReActParseError("Action Input must be a JSON object")
    return "action", action, arguments


def _strip_code_fence(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def _tool_details(tools: list[BaseTool]) -> str:
    details = []
    for tool in tools:
        arguments = json.dumps(tool.args or {}, ensure_ascii=False)
        details.append(f"- {tool.name}: {tool.description}\n  arguments: {arguments}")
    return "\n".join(details)


def _message_dicts(messages: list[BaseMessage]) -> list[dict[str, str]]:
    role_map = {"system": "system", "human": "user", "ai": "assistant"}
    return [
        {"role": role_map.get(message.type, message.type), "content": str(message.content)}
        for message in messages
    ]


class ReActAgentTarget(BaseTarget):
    """Reference ReAct agent implemented with LangChain primitives."""

    kind = "react_agent"

    def __init__(
        self,
        config: TargetConfig,
        model: BaseChatModel | None = None,
        tools: list[BaseTool] | None = None,
    ) -> None:
        super().__init__(config)

        knowledge_base = None
        if config.retriever is not None and "knowledge_search" in config.tools:
            knowledge_base = build_knowledge_base(
                config.retriever.knowledge_base,
                top_k=config.retriever.top_k,
                min_score=config.retriever.min_score,
                embedder_config=config.retriever.embedder,
            )
        self.tools = tools if tools is not None else build_tools(config.tools, knowledge_base)
        self._tools_by_name = {tool.name: tool for tool in self.tools}

        if model is None:
            from .factory import build_chat_model

            model = build_chat_model(config, role="target")
        self.model = model

        tool_names = ", ".join(self._tools_by_name) or "none"
        self.system_text = REACT_SYSTEM_TEMPLATE.format(
            persona=config.system_prompt or "You are a careful assistant.",
            tool_names=tool_names,
            tool_details=_tool_details(self.tools),
        )

    def _initial_messages(self, sample: EvalSample) -> list[BaseMessage]:
        context = format_context(sample.context)
        if context:
            user_content = f"Context:\n{context}\n\nQuestion: {sample.input}"
        else:
            user_content = sample.input
        return [SystemMessage(content=self.system_text), HumanMessage(content=user_content)]

    async def run(self, sample: EvalSample) -> TargetResult:
        trace = TargetTrace()
        messages = self._initial_messages(sample)
        usage = Usage()
        start = time.perf_counter()
        last_text = ""

        for _ in range(self.config.max_steps):
            llm_start = time.perf_counter()
            try:
                response = await self.model.ainvoke(messages)
            except Exception as exc:  # noqa: BLE001
                latency_ms = (time.perf_counter() - llm_start) * 1000
                error = f"{type(exc).__name__}: {exc}"
                trace.add_step("error", name=self.config.model, error=error, latency_ms=latency_ms)
                return TargetResult(
                    sample_id=sample.id,
                    output=last_text,
                    trace=trace,
                    status="error",
                    error=error,
                    latency_ms=(time.perf_counter() - start) * 1000,
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=compute_cost(usage, self.config),
                )

            llm_ms = (time.perf_counter() - llm_start) * 1000
            step_usage = usage_from_messages(messages, response)
            usage = usage + step_usage
            text = str(response.content)
            last_text = text
            trace.add_step(
                "llm",
                name=self.config.model,
                input=_message_dicts(messages),
                output=truncate(text),
                latency_ms=llm_ms,
                tokens=step_usage.total_tokens,
            )
            messages.append(AIMessage(content=text))

            try:
                kind, action, arguments = parse_react_response(text)
            except ReActParseError as exc:
                observation = (
                    f"Invalid response: {exc}. Reply with either "
                    "'Action:' + 'Action Input:' JSON or 'Final Answer:'."
                )
                messages.append(HumanMessage(content=f"Observation: {observation}"))
                continue

            if kind == "final":
                answer = FINAL_RE.search(text).group(1).strip()  # type: ignore[union-attr]
                trace.final_answer = answer
                trace.add_step("final", name="answer", output=truncate(answer))
                return TargetResult(
                    sample_id=sample.id,
                    output=answer,
                    trace=trace,
                    status="success",
                    latency_ms=(time.perf_counter() - start) * 1000,
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                    cost_usd=compute_cost(usage, self.config),
                )

            assert action is not None and arguments is not None
            tool = self._tools_by_name.get(action)
            if tool is None:
                observation = (
                    f"Tool {action!r} does not exist. "
                    f"Available tools: {', '.join(self._tools_by_name)}."
                )
                trace.add_step(
                    "tool",
                    name=action,
                    input=arguments,
                    output=observation,
                    error=observation,
                )
                trace.tool_calls.append(
                    ToolCallRecord(name=action, arguments=arguments, error=observation)
                )
                messages.append(HumanMessage(content=f"Observation: {observation}"))
                continue

            tool_start = time.perf_counter()
            tool_error: str | None = None
            try:
                raw_output = await asyncio.to_thread(tool.invoke, arguments)
                observation = str(raw_output)
            except Exception as exc:  # noqa: BLE001 - surfaced back to the agent
                tool_error = f"{type(exc).__name__}: {exc}"
                observation = f"Tool error: {tool_error}"
            tool_ms = (time.perf_counter() - tool_start) * 1000

            trace.add_step(
                "tool",
                name=action,
                input=arguments,
                output=truncate(observation),
                latency_ms=tool_ms,
                error=tool_error,
            )
            trace.tool_calls.append(
                ToolCallRecord(
                    name=action,
                    arguments=arguments,
                    output=truncate(observation),
                    error=tool_error,
                    latency_ms=tool_ms,
                )
            )
            messages.append(HumanMessage(content=f"Observation: {observation}"))

        error = f"agent exceeded max_steps={self.config.max_steps} without a final answer"
        trace.add_step("error", name="max_steps", error=error)
        return TargetResult(
            sample_id=sample.id,
            output=last_text,
            trace=trace,
            status="error",
            error=error,
            latency_ms=(time.perf_counter() - start) * 1000,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=compute_cost(usage, self.config),
        )
