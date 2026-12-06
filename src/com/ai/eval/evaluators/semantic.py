"""Embedding-based semantic similarity evaluator."""

from __future__ import annotations

from typing import Any

from ..config import EvaluatorConfig
from ..embeddings import cosine_similarity, get_embedder
from ..models import MetricResult
from .base import BaseEvaluator, EvalContext


def _reference_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    return str(value)


class EmbeddingSimilarityEvaluator(BaseEvaluator):
    """Cosine similarity between answer and reference embeddings.

    The metric is model-dependent: the default hashing embedder captures
    lexical overlap, while a sentence-transformers embedder captures deeper
    semantic similarity.  Thresholds should be calibrated per embedder.
    """

    type = "embedding_similarity"
    default_threshold = 0.6

    def __init__(self, config: EvaluatorConfig) -> None:
        super().__init__(config)
        self.embedder = get_embedder(config.params.get("embedder"))

    async def evaluate(self, context: EvalContext) -> MetricResult:
        reference = _reference_text(context.expected)
        if not reference.strip():
            return self.result(0.0, "sample has no expected value")
        candidate = context.result.output or ""
        similarity = cosine_similarity(
            self.embedder.embed(candidate), self.embedder.embed(reference)
        )
        score = max(0.0, similarity)
        return self.result(
            score,
            f"embedding cosine similarity = {similarity:.4f}",
            details={
                "similarity": round(similarity, 6),
                "reference": reference,
                "embedder": type(self.embedder).__name__,
            },
            passed=score >= self.threshold,
        )
