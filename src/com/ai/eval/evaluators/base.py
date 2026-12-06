"""Evaluator contract and shared helpers."""

from __future__ import annotations

import json
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ..config import EvaluatorConfig
from ..errors import EvaluatorError
from ..models import EvalSample, MetricResult, TargetResult


@dataclass
class EvalContext:
    sample: EvalSample
    result: TargetResult
    config: EvaluatorConfig

    @property
    def expected(self) -> Any:
        return self.config.params.get("expected", self.sample.expected)


class BaseEvaluator(ABC):
    """One evaluator produces exactly one metric per sample."""

    type = "base"
    default_threshold = 1.0

    def __init__(self, config: EvaluatorConfig) -> None:
        self.config = config
        self.name = config.name or config.type
        self.metric = self.name
        self.threshold = (
            config.threshold if config.threshold is not None else self.default_threshold
        )

    @property
    def weight(self) -> float:
        return self.config.weight

    @property
    def required(self) -> bool:
        return self.config.required

    @abstractmethod
    async def evaluate(self, context: EvalContext) -> MetricResult:
        ...

    def result(
        self,
        score: float,
        reason: str,
        *,
        details: dict[str, Any] | None = None,
        passed: bool | None = None,
    ) -> MetricResult:
        score = max(0.0, min(1.0, float(score)))
        if passed is None:
            passed = score >= self.threshold
        return MetricResult(
            evaluator=self.config.type,
            metric=self.metric,
            score=score,
            passed=passed,
            reason=reason,
            details=details or {},
        )


def normalize_text(
    text: Any,
    *,
    case_sensitive: bool = False,
    collapse_whitespace: bool = True,
    strip_punctuation: bool = False,
) -> str:
    value = unicodedata.normalize("NFKC", str(text if text is not None else "")).strip()
    if collapse_whitespace:
        value = re.sub(r"\s+", " ", value)
    if strip_punctuation:
        value = value.strip(" \t\r\n.!?。！？,，;；:：\"'")
    if not case_sensitive:
        value = value.lower()
    return value


def extract_json(text: str) -> Any:
    """Extract a JSON value from raw model output.

    Handles plain JSON, ```json fenced blocks and JSON embedded in prose.
    Raises :class:`EvaluatorError` when nothing parseable is found.
    """

    if text is None:
        raise EvaluatorError("cannot extract JSON from empty output")
    stripped = str(text).strip()
    if not stripped:
        raise EvaluatorError("cannot extract JSON from empty output")

    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    fence = re.search(r"```(?:json)?\s*(.*?)```", stripped, re.IGNORECASE | re.DOTALL)
    if fence:
        try:
            return json.loads(fence.group(1).strip())
        except json.JSONDecodeError:
            pass

    for start_char, end_char in (("{", "}"), ("[", "]")):
        start = stripped.find(start_char)
        if start == -1:
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(stripped)):
            char = stripped[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == start_char:
                depth += 1
            elif char == end_char:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stripped[start : index + 1])
                    except json.JSONDecodeError:
                        break
    raise EvaluatorError(f"no parseable JSON found in output: {stripped[:200]!r}")
