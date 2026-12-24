"""Outcome Grader: inspect Environment final state, not agent output."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import jsonschema
from jsonschema import Draft202012Validator

from ...config import GraderConfig
from ...domain import AssertionResult, GraderResult
from ...errors import ConfigError
from ..base import BaseGrader, EvalContext
from ..jsonpath import JsonPath, compile_jsonpath
from ..utils import json_equal

_JSONPATH_TYPES = {"jsonpath", "json_path", "path"}
_SCHEMA_TYPES = {"json_schema", "schema"}
_SUBSET_TYPES = {"subset", "subset_match"}


def _match_list_items(
    expected: list[Any], actual: list[Any], index: int, used: set[int]
) -> bool:
    if index == len(expected):
        return True
    item = expected[index]
    for candidate_index, candidate in enumerate(actual):
        if candidate_index in used or not _is_subset(item, candidate):
            continue
        used.add(candidate_index)
        if _match_list_items(expected, actual, index + 1, used):
            return True
        used.remove(candidate_index)
    return False


def _is_subset(expected: Any, actual: Any) -> bool:
    """Return True when ``actual`` contains every part of ``expected``.

    Lists match unordered and one-to-one, so duplicate expected items require
    distinct actual items.
    """
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _is_subset(value, actual[key])
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and _match_list_items(
            expected, actual, 0, set()
        )
    return json_equal(expected, actual)


def _preview(value: Any, limit: int = 160) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


@dataclass(frozen=True)
class _OutcomeAssertion:
    name: str
    kind: str
    path_text: str
    path: JsonPath
    equals: Any = None
    has_equals: bool = False
    exists: bool | None = None
    schema: dict[str, Any] | None = None
    validator: Draft202012Validator | None = None
    expected: Any = None


class OutcomeGrader(BaseGrader):
    """Evaluate JSON-like Environment Outcome via declarative Assertions.

    Each entry in ``config.assertions`` defines one assertion in its ``params``:

    - ``type: jsonpath`` (default when ``path``/``equals``/``exists`` is set):
      query ``path``; optional ``equals`` requires every selected value to
      equal the expected value, optional ``exists`` checks presence, otherwise
      the path must exist.
    - ``type: json_schema``: validate the value(s) at ``path`` (default ``$``)
      against ``schema``; every selected value must pass.
    - ``type: subset``: ``expected`` must be a recursive subset of every value
      at ``path`` (default ``$``); lists match unordered and one-to-one.
    """

    type = "outcome"

    def __init__(self, config: GraderConfig) -> None:
        super().__init__(config)
        if not config.assertions:
            raise ConfigError("outcome grader requires assertions")
        assertions: list[_OutcomeAssertion] = []
        seen: set[str] = set()
        for item in config.assertions:
            if item.name in seen:
                raise ConfigError(f"duplicate outcome assertion name {item.name!r}")
            seen.add(item.name)
            assertions.append(self._compile_assertion(item.name, item.params))
        self.assertions = assertions

    def _compile_assertion(self, name: str, params: dict[str, Any]) -> _OutcomeAssertion:
        raw_type = params.get("type")
        if raw_type is None:
            if "schema" in params:
                raw_type = "json_schema"
            elif "expected" in params:
                raw_type = "subset"
            elif any(key in params for key in ("path", "equals", "exists")):
                raw_type = "jsonpath"
            else:
                raise ConfigError(
                    f"outcome assertion {name!r} has no type or recognizable params"
                )
        if not isinstance(raw_type, str):
            raise ConfigError(f"outcome assertion {name!r} params.type must be a string")
        kind_key = raw_type.strip().lower().replace("-", "_")
        if kind_key in _JSONPATH_TYPES:
            kind = "jsonpath"
        elif kind_key in _SCHEMA_TYPES:
            kind = "json_schema"
        elif kind_key in _SUBSET_TYPES:
            kind = "subset"
        else:
            raise ConfigError(
                f"unknown outcome assertion type {raw_type!r} for {name!r}; "
                "expected jsonpath, json_schema or subset"
            )

        path_text = params.get("path", "$")
        if not isinstance(path_text, str) or not path_text:
            raise ConfigError(f"outcome assertion {name!r} path must be a string")
        try:
            path = compile_jsonpath(path_text)
        except ValueError as exc:
            raise ConfigError(
                f"invalid JSONPath for outcome assertion {name!r}: {exc}"
            ) from exc

        if kind == "jsonpath":
            has_equals = "equals" in params
            exists = params.get("exists")
            if has_equals and "exists" in params:
                raise ConfigError(
                    f"outcome assertion {name!r} cannot set both equals and exists"
                )
            if exists is not None and not isinstance(exists, bool):
                raise ConfigError(
                    f"outcome assertion {name!r} exists must be a boolean"
                )
            return _OutcomeAssertion(
                name=name,
                kind=kind,
                path_text=path_text,
                path=path,
                equals=params.get("equals"),
                has_equals=has_equals,
                exists=exists,
            )

        if kind == "json_schema":
            schema = params.get("schema")
            if not isinstance(schema, dict):
                raise ConfigError(
                    f"outcome assertion {name!r} requires a JSON schema object"
                )
            try:
                Draft202012Validator.check_schema(schema)
            except jsonschema.SchemaError as exc:
                raise ConfigError(
                    f"invalid JSON schema for outcome assertion {name!r}: {exc.message}"
                ) from exc
            return _OutcomeAssertion(
                name=name,
                kind=kind,
                path_text=path_text,
                path=path,
                schema=schema,
                validator=Draft202012Validator(schema),
            )

        if "expected" not in params:
            raise ConfigError(
                f"outcome assertion {name!r} requires params.expected for subset"
            )
        return _OutcomeAssertion(
            name=name,
            kind=kind,
            path_text=path_text,
            path=path,
            expected=params.get("expected"),
        )

    @staticmethod
    def _actual_summary(matches: list[Any]) -> Any:
        if not matches:
            return None
        return matches[0] if len(matches) == 1 else matches

    def _evaluate_jsonpath(
        self, spec: _OutcomeAssertion, matches: list[Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        details: dict[str, Any] = {
            "path": spec.path_text,
            "actual": self._actual_summary(matches),
        }
        if spec.has_equals:
            details["expected"] = spec.equals
            passed = bool(matches) and all(
                json_equal(spec.equals, value) for value in matches
            )
            if passed:
                reason = f"path {spec.path_text} equals {_preview(spec.equals)}"
            elif not matches:
                reason = f"path {spec.path_text} not found"
            else:
                reason = (
                    f"path {spec.path_text} expected {_preview(spec.equals)}, "
                    f"got {_preview(self._actual_summary(matches))}"
                )
            return passed, reason, details

        expect_exists = True if spec.exists is None else spec.exists
        passed = bool(matches) is expect_exists
        if spec.exists is False:
            reason = (
                f"path {spec.path_text} is absent"
                if passed
                else f"path {spec.path_text} unexpectedly exists"
            )
        else:
            reason = (
                f"path {spec.path_text} exists"
                if passed
                else f"path {spec.path_text} not found"
            )
        return passed, reason, details

    @staticmethod
    def _evaluate_schema(
        spec: _OutcomeAssertion, matches: list[Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        assert spec.validator is not None
        if not matches:
            reason = f"path {spec.path_text} not found"
            return (
                False,
                reason,
                {"path": spec.path_text, "actual": None, "errors": [reason]},
            )
        errors: list[str] = []
        actual_summary = OutcomeGrader._actual_summary(matches)
        for index, value in enumerate(matches):
            value_errors = sorted(
                spec.validator.iter_errors(value),
                key=lambda error: [str(part) for part in error.path],
            )
            for error in value_errors:
                location = ".".join(str(part) for part in error.path) or "<root>"
                prefix = f"[{index}]" if len(matches) > 1 else ""
                errors.append(f"{prefix}{location}: {error.message}")
        if errors:
            return (
                False,
                f"schema validation failed at {spec.path_text}: {errors[0]}",
                {
                    "path": spec.path_text,
                    "actual": actual_summary,
                    "errors": errors[:5],
                },
            )
        return (
            True,
            f"value at {spec.path_text} matches JSON schema",
            {"path": spec.path_text, "actual": actual_summary},
        )

    @staticmethod
    def _evaluate_subset(
        spec: _OutcomeAssertion, matches: list[Any]
    ) -> tuple[bool, str, dict[str, Any]]:
        details: dict[str, Any] = {
            "path": spec.path_text,
            "expected": spec.expected,
            "actual": OutcomeGrader._actual_summary(matches),
        }
        passed = bool(matches) and all(
            _is_subset(spec.expected, value) for value in matches
        )
        if passed:
            reason = f"value at {spec.path_text} contains expected subset"
        elif not matches:
            reason = f"path {spec.path_text} not found"
        else:
            reason = f"value at {spec.path_text} does not contain expected subset"
        return passed, reason, details

    async def evaluate(self, context: EvalContext) -> GraderResult:
        assertions: list[AssertionResult] = []
        assertion_details: list[dict[str, Any]] = []
        for spec in self.assertions:
            matches = spec.path.find(context.outcome)
            if spec.kind == "jsonpath":
                passed, reason, details = self._evaluate_jsonpath(spec, matches)
            elif spec.kind == "json_schema":
                passed, reason, details = self._evaluate_schema(spec, matches)
            else:
                passed, reason, details = self._evaluate_subset(spec, matches)
            assertions.append(self.assertion(spec.name, passed, reason=reason))
            assertion_details.append(
                {"name": spec.name, "type": spec.kind, "passed": passed, **details}
            )
        failed = [item.name for item in assertions if not item.passed]
        reason = (
            "all outcome assertions passed"
            if not failed
            else f"failed outcome assertions: {', '.join(failed)}"
        )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={"assertion_details": assertion_details},
        )
