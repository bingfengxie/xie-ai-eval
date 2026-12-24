"""Structured-output evaluators: JSON Schema, tool calls, retrieval and numbers."""

from __future__ import annotations

import json
import re
from typing import Any

import jsonschema
from jsonschema import Draft202012Validator

from ...config import GraderConfig
from ...domain import GraderResult
from ...errors import ConfigError, GraderError
from ..base import BaseGrader, EvalContext
from ..utils import extract_json

_NUMBER_RE = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?")


def _decode_json_string(value: Any) -> Any:
    """Tool arguments often carry nested payloads as JSON strings."""
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in {"{", "["}:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _value_matches(expected: Any, actual: Any) -> bool:
    actual = _decode_json_string(actual)
    if isinstance(expected, dict) and isinstance(actual, dict):
        return all(
            key in actual and _value_matches(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            _value_matches(item, actual_item)
            for item, actual_item in zip(expected, actual)
        )
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return float(expected) == float(actual)
    return expected == actual



class JSONSchemaGrader(BaseGrader):
    type = "json_schema"

    def __init__(self, config: GraderConfig) -> None:
        super().__init__(config)
        schema = config.params.get("schema")
        if not isinstance(schema, dict):
            raise ConfigError(
                "json_schema evaluator requires params.schema (an object)"
            )
        try:
            Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise ConfigError(f"invalid JSON schema: {exc.message}") from exc
        self.schema = schema
        self._validator = Draft202012Validator(schema)

    async def evaluate(self, context: EvalContext) -> GraderResult:
        try:
            parsed = extract_json(context.result.output)
        except GraderError as exc:
            reason = f"output is not JSON: {exc}"
            return self.result(
                reason=reason,
                assertions=[self.assertion("json_schema", False, reason=reason)],
            )
        errors = sorted(
            self._validator.iter_errors(parsed), key=lambda error: list(error.path)
        )
        if errors:
            first = errors[0]
            path = ".".join(str(part) for part in first.path) or "<root>"
            reason = f"schema validation failed at {path}: {first.message}"
            return self.result(
                reason=reason,
                assertions=[self.assertion("json_schema", False, reason=reason)],
                details={"errors": [error.message for error in errors[:5]]},
            )
        return self.result(
            reason="output matches JSON schema",
            assertions=[
                self.assertion(
                    "json_schema", True, reason="output matches JSON schema"
                )
            ],
            details={"parsed": parsed},
        )


class ToolCallGrader(BaseGrader):
    """Check that expected tools were called (via TranscriptStep of kind TOOL)."""

    type = "tool_call"

    def _default_assertion_mode(self, config: GraderConfig) -> str:
        return "weighted"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expected = self.config.params.get("expected_tools")
        if expected is None:
            expected = context.task.metadata.get("expected_tools")
        if expected is None:
            expected = context.task.metadata.get("expected_tool")
        if expected is None:
            reason = "no expected tool calls for this sample"
            return self.result(
                reason=reason,
                assertions=[
                    self.assertion("expected_tools", True, reason=reason)
                ],
                details={},
            )
        expected_tools = (
            [str(expected)]
            if isinstance(expected, str)
            else [str(item) for item in expected]
        )
        expected_tools = [item for item in expected_tools if item]
        if not expected_tools:
            reason = "no expected tool calls for this sample"
            return self.result(
                reason=reason,
                assertions=[
                    self.assertion("expected_tools", True, reason=reason)
                ],
                details={},
            )

        mode = str(self.config.params.get("mode", "all")).lower()
        if mode not in {"all", "any", "sequence"}:
            raise ConfigError("tool_call.params.mode must be all, any or sequence")

        tool_steps = [s for s in context.result.trace.steps if s.kind == "TOOL"]
        successful_names = [s.name for s in tool_steps if s.error is None]
        actual_names = [s.name for s in tool_steps]
        matched_names: list[str] = []
        missing: list[str] = []

        if mode == "sequence":
            cursor = 0
            for name in successful_names:
                if cursor < len(expected_tools) and name == expected_tools[cursor]:
                    matched_names.append(name)
                    cursor += 1
            missing = expected_tools[cursor:]
            name_score = len(matched_names) / len(expected_tools)
            names_ok = not missing
        elif mode == "any":
            matched_names = [
                name for name in expected_tools if name in successful_names
            ]
            missing = [name for name in expected_tools if name not in successful_names]
            name_score = 1.0 if matched_names else 0.0
            names_ok = bool(matched_names)
        else:
            matched_names = [
                name for name in expected_tools if name in successful_names
            ]
            missing = [name for name in expected_tools if name not in successful_names]
            name_score = len(matched_names) / len(expected_tools)
            names_ok = not missing

        expected_arguments = self.config.params.get("expected_arguments") or {}
        if not expected_arguments:
            metadata_args = context.task.metadata.get("expected_arguments")
            if isinstance(metadata_args, dict):
                expected_arguments = metadata_args
        argument_checks: list[dict[str, Any]] = []
        arguments_ok = True
        for tool_name, expected_args in expected_arguments.items():
            candidates = [s for s in tool_steps if s.name == tool_name]
            matched_inputs = [_decode_json_string(call.input) for call in candidates]
            ok = any(
                isinstance(call_input, dict)
                and all(
                    _value_matches(value, call_input.get(key))
                    for key, value in expected_args.items()
                )
                for call_input in matched_inputs
            )
            arguments_ok = arguments_ok and ok
            argument_checks.append(
                {
                    "tool": tool_name,
                    "expected": expected_args,
                    "actual": matched_inputs,
                    "passed": ok,
                }
            )

        assertions = []
        if expected_arguments:
            tool_weight = 0.5 / len(expected_tools)
            argument_weight = 0.5 / len(expected_arguments)
        else:
            tool_weight = 1.0 / len(expected_tools)
            argument_weight = 0.0

        if mode == "sequence":
            cursor = 0
            passed_tools: set[int] = set()
            for name in successful_names:
                if cursor < len(expected_tools) and name == expected_tools[cursor]:
                    passed_tools.add(cursor)
                    cursor += 1
            for index, tool_name in enumerate(expected_tools):
                ok = index in passed_tools
                assertions.append(
                    self.assertion(
                        f"tool:{tool_name}",
                        ok,
                        weight=tool_weight,
                        reason="called in order" if ok else "not matched in sequence",
                    )
                )
        else:
            for tool_name in expected_tools:
                ok = tool_name in successful_names
                assertions.append(
                    self.assertion(
                        f"tool:{tool_name}",
                        ok,
                        weight=tool_weight,
                        reason="called" if ok else "not called",
                    )
                )
        for check in argument_checks:
            ok = bool(check["passed"])
            assertions.append(
                self.assertion(
                    f"arguments:{check['tool']}",
                    ok,
                    weight=argument_weight,
                    reason="arguments matched" if ok else "arguments did not match",
                )
            )

        if expected_arguments:
            score = (name_score + (1.0 if arguments_ok else 0.0)) / 2
            passed = names_ok and arguments_ok
        else:
            score = name_score
            passed = names_ok

        reason = (
            "expected tool calls satisfied"
            if passed
            else f"missing expected tool calls: {missing}"
            + ("" if arguments_ok else "; tool arguments did not match")
        )
        details = {
            "expected_tools": expected_tools,
            "actual_tools": actual_names,
            "successful_tools": successful_names,
            "matched": matched_names,
            "missing": missing,
            "mode": mode,
            "argument_checks": argument_checks,
        }
        if not self.assertion_mode_explicit:
            return self.result(
                score,
                reason,
                assertions=assertions,
                details=details,
                passed=passed,
            )
        return self.result(reason=reason, assertions=assertions, details=details)


class RetrievalHitGrader(BaseGrader):
    """Check that expected documents were retrieved (via TranscriptStep of kind RETRIEVER)."""

    type = "retrieval_hit"
    default_threshold = 1.0

    def _default_assertion_mode(self, config: GraderConfig) -> str:
        return "mean"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expected = (
            self.config.params.get("expected_doc_ids")
            or context.task.metadata.get("expected_doc_ids")
            or context.task.metadata.get("expected_doc_id")
        )
        if expected is None and isinstance(context.task.expected, list):
            expected = context.task.expected
        if expected is None:
            reason = "sample has no expected_doc_ids"
            return self.result(
                reason=reason,
                assertions=[self.assertion("expected_doc_ids", False, reason=reason)],
            )
        expected_ids = (
            [str(expected)]
            if isinstance(expected, str)
            else [str(item) for item in expected]
        )
        if not expected_ids:
            reason = "expected_doc_ids is empty"
            return self.result(
                reason=reason,
                assertions=[self.assertion("expected_doc_ids", False, reason=reason)],
            )

        limit = self.config.params.get("k")
        retriever_steps = [s for s in context.result.trace.steps if s.kind == "RETRIEVER"]
        retrieved_ids: list[str] = []
        for step in retriever_steps:
            if isinstance(step.output, list):
                for item in step.output:
                    if isinstance(item, dict) and "id" in item:
                        retrieved_ids.append(str(item["id"]))
                    elif isinstance(item, str):
                        retrieved_ids.append(item)
            elif "doc_ids" in step.attributes:
                doc_ids = step.attributes["doc_ids"]
                if isinstance(doc_ids, list):
                    retrieved_ids.extend(str(d) for d in doc_ids)

        if isinstance(limit, int) and limit > 0:
            retrieved_ids = retrieved_ids[:limit]

        hits = [doc_id for doc_id in expected_ids if doc_id in retrieved_ids]
        recall = len(hits) / len(expected_ids)
        assertions = [
            self.assertion(
                f"doc:{doc_id}",
                doc_id in hits,
                reason="retrieved" if doc_id in hits else "not retrieved",
            )
            for doc_id in expected_ids
        ]
        return self.result(
            reason=f"retrieved {len(hits)}/{len(expected_ids)} expected documents",
            assertions=assertions,
            details={
                "expected_doc_ids": expected_ids,
                "retrieved_doc_ids": retrieved_ids,
                "hits": hits,
            },
        )


class NumericGrader(BaseGrader):
    type = "numeric"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expected = context.expected
        try:
            expected_number = float(expected)
        except (TypeError, ValueError):
            reason = f"expected value {expected!r} is not numeric"
            return self.result(
                reason=reason,
                assertions=[self.assertion("numeric_match", False, reason=reason)],
            )
        tolerance = float(self.config.params.get("tolerance", 1e-6))
        numbers = [
            float(match) for match in _NUMBER_RE.findall(context.result.output or "")
        ]
        matched = next(
            (
                number
                for number in numbers
                if abs(number - expected_number) <= tolerance
            ),
            None,
        )
        passed = matched is not None
        reason = (
            f"found expected number {expected_number}"
            if passed
            else f"expected {expected_number}, found {numbers}"
        )
        return self.result(
            reason=reason,
            assertions=[self.assertion("numeric_match", passed, reason=reason)],
            details={
                "expected": expected_number,
                "numbers": numbers,
                "tolerance": tolerance,
            },
        )
