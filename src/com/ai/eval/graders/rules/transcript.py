"""Transcript Grader: process constraints over the recorded transcript."""

from __future__ import annotations

from typing import Any

from ...config import GraderConfig
from ...domain import AssertionResult, GraderResult
from ...errors import ConfigError
from ..base import BaseGrader, EvalContext


def _optional_count(params: dict[str, Any], key: str) -> int | None:
    if key not in params or params[key] is None:
        return None
    value = params[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"transcript.params.{key} must be a non-negative integer")
    return value


def _tool_list(params: dict[str, Any], key: str) -> list[str]:
    if key not in params or params[key] is None:
        return []
    value = params[key]
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        raise ConfigError(f"transcript.params.{key} must be a string or list of strings")
    tools: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                f"transcript.params.{key} entries must be non-empty strings"
            )
        tool = item.strip()
        if tool not in tools:
            tools.append(tool)
    return tools


class TranscriptGrader(BaseGrader):
    """Check process constraints derived from ``context.result.trace``.

    ``turns`` counts LLM steps; ``tool calls`` counts TOOL steps. Required tools
    must have at least one successful (non-error) TOOL step; forbidden tools
    fail if called at all, including failed calls.
    """

    type = "transcript"

    def __init__(self, config: GraderConfig) -> None:
        super().__init__(config)
        params = config.params
        self.max_turns = _optional_count(params, "max_turns")
        self.max_tool_calls = _optional_count(params, "max_tool_calls")
        self.required_tools = _tool_list(params, "required_tools")
        self.forbidden_tools = _tool_list(params, "forbidden_tools")
        if not (
            self.max_turns is not None
            or self.max_tool_calls is not None
            or self.required_tools
            or self.forbidden_tools
        ):
            raise ConfigError("transcript grader requires at least one constraint")
        conflicting = sorted(set(self.required_tools) & set(self.forbidden_tools))
        if conflicting:
            raise ConfigError(
                "transcript grader tools cannot be both required and forbidden: "
                + ", ".join(conflicting)
            )

    async def evaluate(self, context: EvalContext) -> GraderResult:
        trace = context.result.trace
        turns = len(trace.llm_steps())
        tool_steps = trace.tool_steps()
        tool_calls = len(tool_steps)
        successful_tools = {step.name for step in tool_steps if step.error is None}
        called_tools = {step.name for step in tool_steps}

        assertions: list[AssertionResult] = []
        if self.max_turns is not None:
            passed = turns <= self.max_turns
            reason = (
                f"turns {turns} <= max {self.max_turns}"
                if passed
                else f"turns {turns} > max {self.max_turns}"
            )
            assertions.append(self.assertion("max_turns", passed, reason=reason))
        if self.max_tool_calls is not None:
            passed = tool_calls <= self.max_tool_calls
            reason = (
                f"tool calls {tool_calls} <= max {self.max_tool_calls}"
                if passed
                else f"tool calls {tool_calls} > max {self.max_tool_calls}"
            )
            assertions.append(
                self.assertion("max_tool_calls", passed, reason=reason)
            )
        missing_required: list[str] = []
        for tool in self.required_tools:
            passed = tool in successful_tools
            if not passed:
                missing_required.append(tool)
            assertions.append(
                self.assertion(
                    f"required_tool:{tool}",
                    passed,
                    reason="called" if passed else "not called",
                )
            )
        called_forbidden: list[str] = []
        for tool in self.forbidden_tools:
            passed = tool not in called_tools
            if not passed:
                called_forbidden.append(tool)
            assertions.append(
                self.assertion(
                    f"forbidden_tool:{tool}",
                    passed,
                    reason="not called" if passed else "called",
                )
            )

        failed = [assertion.name for assertion in assertions if not assertion.passed]
        reason = (
            "transcript constraints satisfied"
            if not failed
            else f"failed transcript constraints: {', '.join(failed)}"
        )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={
                "turns": turns,
                "tool_calls": tool_calls,
                "required_tools": self.required_tools,
                "forbidden_tools": self.forbidden_tools,
                "missing_required": missing_required,
                "called_forbidden": called_forbidden,
            },
        )
