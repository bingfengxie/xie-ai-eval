"""Text matching evaluators: exact match, contains and regex."""

from __future__ import annotations

import re

from ...config import GraderConfig
from ...domain import GraderResult
from ...errors import ConfigError
from ..base import BaseGrader, EvalContext
from ..utils import normalize_text


class ExactMatchGrader(BaseGrader):
    type = "exact_match"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expected = context.expected
        if expected is None:
            reason = "sample has no expected value"
            return self.result(
                reason=reason,
                assertions=[self.assertion("exact_match", False, reason=reason)],
            )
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
        reason = (
            "exact match"
            if passed
            else f"expected one of {candidates}, got {actual!r}"
        )
        return self.result(
            reason=reason,
            assertions=[self.assertion("exact_match", passed, reason=reason)],
            details={"expected": candidates, "actual": actual},
        )


class ContainsGrader(BaseGrader):
    type = "contains"

    def _default_assertion_mode(self, config: GraderConfig) -> str:
        mode = str(config.params.get("mode", "all")).lower()
        return "any" if mode == "any" else "all"

    async def evaluate(self, context: EvalContext) -> GraderResult:
        expected = context.expected
        if expected is None:
            reason = "sample has no expected value"
            return self.result(
                reason=reason,
                assertions=[self.assertion("expected", False, reason=reason)],
            )
        raw_values = expected if isinstance(expected, list) else [expected]
        # An expected item may be a plain fragment or a list of equivalent
        # alternatives, e.g. ``"0.7"`` vs ``"7 折"``.  A group counts as
        # matched when any of its alternatives is present.
        groups: list[list[str]] = []
        for item in raw_values:
            if isinstance(item, (list, tuple)):
                alternatives = [str(alt) for alt in item if str(alt).strip()]
            else:
                text = str(item)
                alternatives = [text] if text.strip() else []
            if alternatives:
                groups.append(alternatives)
        if not groups:
            reason = "expected value is empty"
            return self.result(
                reason=reason,
                assertions=[self.assertion("expected", False, reason=reason)],
            )

        params = self.config.params
        mode = str(params.get("mode", "all")).lower()
        if mode not in {"all", "any"}:
            raise ConfigError("contains.params.mode must be 'all' or 'any'")
        case_sensitive = bool(params.get("case_sensitive", False))

        actual = normalize_text(context.result.output, case_sensitive=case_sensitive)
        matches = [
            any(
                normalize_text(alternative, case_sensitive=case_sensitive) in actual
                for alternative in alternatives
            )
            for alternatives in groups
        ]
        matched = sum(matches)
        missing = [
            alternatives[0] if len(alternatives) == 1 else alternatives
            for alternatives, ok in zip(groups, matches)
            if not ok
        ]
        assertions = []
        for index, (alternatives, ok) in enumerate(zip(groups, matches), start=1):
            label = (
                alternatives[0]
                if len(alternatives) == 1
                else " / ".join(alternatives)
            )
            assertions.append(
                self.assertion(
                    label,
                    ok,
                    reason=f"fragment {index} matched" if ok else f"fragment {index} missing",
                )
            )
        if mode == "any":
            score = 1.0 if matched else 0.0
            passed = matched > 0
            reason = (
                "at least one expected fragment found"
                if passed
                else "no expected fragment found"
            )
        else:
            score = matched / len(groups)
            passed = matched == len(groups)
            reason = (
                "all expected fragments found"
                if passed
                else f"missing fragments: {missing}"
            )
        return self.result(
            reason=reason,
            assertions=assertions,
            details={
                "expected": [
                    alternatives[0] if len(alternatives) == 1 else alternatives
                    for alternatives in groups
                ],
                "matched": matched,
                "missing": missing,
                "mode": mode,
            },
        )


class RegexGrader(BaseGrader):
    type = "regex"

    def __init__(self, config: GraderConfig) -> None:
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

    async def evaluate(self, context: EvalContext) -> GraderResult:
        match = self._regex.search(context.result.output or "")
        passed = bool(match)
        reason = "pattern matched" if passed else "pattern not found"
        return self.result(
            reason=reason,
            assertions=[self.assertion("pattern_matches", passed, reason=reason)],
            details={
                "pattern": self._regex.pattern,
                "match": match.group(0) if match else None,
            },
        )
