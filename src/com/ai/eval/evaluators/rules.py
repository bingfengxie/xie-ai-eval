"""Deterministic rule-based evaluators."""

from __future__ import annotations

import re
from typing import Any

import jsonschema
from jsonschema import Draft202012Validator

from ..config import EvaluatorConfig
from ..errors import ConfigError, EvaluatorError
from ..models import MetricResult
from .base import BaseEvaluator, EvalContext, extract_json, normalize_text

_NUMBER_RE = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?")


class ExactMatchEvaluator(BaseEvaluator):
    type = "exact_match"

    async def evaluate(self, context: EvalContext) -> MetricResult:
        expected = context.expected
        if expected is None:
            return self.result(0.0, "sample has no expected value")
        alternatives = expected if isinstance(expected, list) else [expected]
        params = self.config.params
        candidates = [
            normalize_text(
                item,
                case_sensitive=bool(params.get("case_sensitive", False)),
                collapse_whitespace=bool(params.get("collapse_whitespace", True)),
                strip_punctuation=bool(params.get("strip_punctuation", False)),
            )
            for item in alternatives
        ]
        actual = normalize_text(
            context.result.output,
            case_sensitive=bool(params.get("case_sensitive", False)),
            collapse_whitespace=bool(params.get("collapse_whitespace", True)),
            strip_punctuation=bool(params.get("strip_punctuation", False)),
        )
        passed = actual in candidates
        return self.result(
            1.0 if passed else 0.0,
            "exact match" if passed else f"expected one of {candidates}, got {actual!r}",
            details={"expected": candidates, "actual": actual},
            passed=passed,
        )


class ContainsEvaluator(BaseEvaluator):
    type = "contains"

    async def evaluate(self, context: EvalContext) -> MetricResult:
        expected = context.expected
        if expected is None:
            return self.result(0.0, "sample has no expected value")
        values = expected if isinstance(expected, list) else [expected]
        values = [item for item in values if str(item).strip()]
        if not values:
            return self.result(0.0, "expected value is empty")

        params = self.config.params
        mode = str(params.get("mode", "all")).lower()
        if mode not in {"all", "any"}:
            raise ConfigError("contains.params.mode must be 'all' or 'any'")
        case_sensitive = bool(params.get("case_sensitive", False))

        actual = normalize_text(context.result.output, case_sensitive=case_sensitive)
        matches = [
            normalize_text(item, case_sensitive=case_sensitive) in actual for item in values
        ]
        matched = sum(matches)
        missing = [str(item) for item, ok in zip(values, matches) if not ok]
        if mode == "any":
            score = 1.0 if matched else 0.0
            passed = matched > 0
            reason = "at least one expected fragment found" if passed else "no expected fragment found"
        else:
            score = matched / len(values)
            passed = matched == len(values)
            reason = (
                "all expected fragments found"
                if passed
                else f"missing fragments: {missing}"
            )
        return self.result(
            score,
            reason,
            details={"expected": values, "matched": matched, "missing": missing, "mode": mode},
            passed=passed,
        )


class RegexEvaluator(BaseEvaluator):
    type = "regex"

    def __init__(self, config: EvaluatorConfig) -> None:
        super().__init__(config)
        pattern = config.params.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise ConfigError("regex evaluator requires params.pattern")
        flags = 0
        for flag_name in config.params.get("flags", []):
            flag = getattr(re, str(flag_name).upper(), None)
            if flag is None:
                raise ConfigError(f"unknown regex flag {flag_name!r}")
            flags |= flag
        try:
            self._regex = re.compile(pattern, flags)
        except re.error as exc:
            raise ConfigError(f"invalid regex pattern: {exc}") from exc

    async def evaluate(self, context: EvalContext) -> MetricResult:
        match = self._regex.search(context.result.output or "")
        return self.result(
            1.0 if match else 0.0,
            "pattern matched" if match else "pattern not found",
            details={
                "pattern": self._regex.pattern,
                "match": match.group(0) if match else None,
            },
            passed=bool(match),
        )


class JSONSchemaEvaluator(BaseEvaluator):
    type = "json_schema"

    def __init__(self, config: EvaluatorConfig) -> None:
        super().__init__(config)
        schema = config.params.get("schema")
        if not isinstance(schema, dict):
            raise ConfigError("json_schema evaluator requires params.schema (an object)")
        try:
            Draft202012Validator.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise ConfigError(f"invalid JSON schema: {exc.message}") from exc
        self.schema = schema
        self._validator = Draft202012Validator(schema)

    async def evaluate(self, context: EvalContext) -> MetricResult:
        try:
            parsed = extract_json(context.result.output)
        except EvaluatorError as exc:
            return self.result(0.0, f"output is not JSON: {exc}")
        errors = sorted(self._validator.iter_errors(parsed), key=lambda error: list(error.path))
        if errors:
            first = errors[0]
            path = ".".join(str(part) for part in first.path) or "<root>"
            return self.result(
                0.0,
                f"schema validation failed at {path}: {first.message}",
                details={"errors": [error.message for error in errors[:5]]},
            )
        return self.result(1.0, "output matches JSON schema", details={"parsed": parsed})


class ToolCallEvaluator(BaseEvaluator):
    type = "tool_call"

    async def evaluate(self, context: EvalContext) -> MetricResult:
        expected = self.config.params.get("expected_tools")
        if expected is None:
            expected = context.sample.metadata.get("expected_tools")
        if expected is None:
            expected = context.sample.metadata.get("expected_tool")
        if expected is None:
            return self.result(1.0, "no expected tool calls for this sample", passed=True)
        expected_tools = [str(expected)] if isinstance(expected, str) else [str(item) for item in expected]
        expected_tools = [item for item in expected_tools if item]
        if not expected_tools:
            return self.result(1.0, "no expected tool calls for this sample", passed=True)

        mode = str(self.config.params.get("mode", "all")).lower()
        if mode not in {"all", "any", "sequence"}:
            raise ConfigError("tool_call.params.mode must be all, any or sequence")

        calls = context.result.trace.tool_calls
        successful_names = [call.name for call in calls if call.error is None]
        actual_names = [call.name for call in calls]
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
            matched_names = [name for name in expected_tools if name in successful_names]
            missing = [name for name in expected_tools if name not in successful_names]
            name_score = 1.0 if matched_names else 0.0
            names_ok = bool(matched_names)
        else:
            matched_names = [name for name in expected_tools if name in successful_names]
            missing = [name for name in expected_tools if name not in successful_names]
            name_score = len(matched_names) / len(expected_tools)
            names_ok = not missing

        expected_arguments = self.config.params.get("expected_arguments") or {}
        argument_checks: list[dict[str, Any]] = []
        arguments_ok = True
        for tool_name, expected_args in expected_arguments.items():
            candidates = [call for call in calls if call.name == tool_name]
            ok = any(
                all(call.arguments.get(key) == value for key, value in expected_args.items())
                for call in candidates
            )
            arguments_ok = arguments_ok and ok
            argument_checks.append(
                {"tool": tool_name, "expected": expected_args, "passed": ok}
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
        return self.result(
            score,
            reason,
            details={
                "expected_tools": expected_tools,
                "actual_tools": actual_names,
                "successful_tools": successful_names,
                "matched": matched_names,
                "missing": missing,
                "mode": mode,
                "argument_checks": argument_checks,
            },
            passed=passed,
        )


class RetrievalHitEvaluator(BaseEvaluator):
    type = "retrieval_hit"
    default_threshold = 1.0

    async def evaluate(self, context: EvalContext) -> MetricResult:
        expected = (
            self.config.params.get("expected_doc_ids")
            or context.sample.metadata.get("expected_doc_ids")
            or context.sample.metadata.get("expected_doc_id")
        )
        if expected is None and isinstance(context.sample.expected, list):
            expected = context.sample.expected
        if expected is None:
            return self.result(0.0, "sample has no expected_doc_ids")
        expected_ids = [str(expected)] if isinstance(expected, str) else [str(item) for item in expected]
        if not expected_ids:
            return self.result(0.0, "expected_doc_ids is empty")

        limit = self.config.params.get("k")
        retrieved = context.result.trace.retrieved
        if isinstance(limit, int) and limit > 0:
            retrieved = retrieved[:limit]
        retrieved_ids = [doc.id for doc in retrieved]
        hits = [doc_id for doc_id in expected_ids if doc_id in retrieved_ids]
        recall = len(hits) / len(expected_ids)
        return self.result(
            recall,
            f"retrieved {len(hits)}/{len(expected_ids)} expected documents",
            details={
                "expected_doc_ids": expected_ids,
                "retrieved_doc_ids": retrieved_ids,
                "hits": hits,
            },
            passed=recall >= self.threshold,
        )


class NumericEvaluator(BaseEvaluator):
    type = "numeric"

    async def evaluate(self, context: EvalContext) -> MetricResult:
        expected = context.expected
        try:
            expected_number = float(expected)
        except (TypeError, ValueError):
            return self.result(0.0, f"expected value {expected!r} is not numeric")
        tolerance = float(self.config.params.get("tolerance", 1e-6))
        numbers = [float(match) for match in _NUMBER_RE.findall(context.result.output or "")]
        matched = next((number for number in numbers if abs(number - expected_number) <= tolerance), None)
        passed = matched is not None
        return self.result(
            1.0 if passed else 0.0,
            f"found expected number {expected_number}" if passed else f"expected {expected_number}, found {numbers}",
            details={"expected": expected_number, "numbers": numbers, "tolerance": tolerance},
            passed=passed,
        )
