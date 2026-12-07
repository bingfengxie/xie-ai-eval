"""Embedding providers used by retrieval and semantic evaluators.

The default provider is a deterministic, dependency-free hashing embedder.
It is intentionally simple (lexical n-grams) but is fast, offline and stable,
which makes it suitable for unit tests and air-gapped demos.  Production
deployments can plug a sentence-transformers or hosted embedding model via the
same :class:`Embedder` protocol.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from typing import Any, Protocol, runtime_checkable

from ..errors import ConfigError

_WORD_RE = re.compile(r"[a-z0-9]+|[一-鿿]")


@runtime_checkable
class Embedder(Protocol):
    dimensions: int

    def embed(self, text: str) -> list[float]: ...


def _hash_index(token: str, dimensions: int) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % dimensions


def _tokenize(text: str) -> list[tuple[str, float]]:
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    tokens: list[tuple[str, float]] = [
        (word, 1.0) for word in _WORD_RE.findall(normalized)
    ]

    compact = re.sub(r"\s+", " ", normalized).strip()
    for size in (2, 3):
        for index in range(max(0, len(compact) - size + 1)):
            gram = compact[index : index + size]
            if " " in gram:
                continue
            tokens.append((gram, 0.35))
    return tokens


class HashingEmbedder:
    """Hashing TF embedder with L2 normalisation.

    Identical text always produces an identical vector, even across processes
    (blake2b instead of Python's salted ``hash``).
    """

    def __init__(self, dimensions: int = 1024) -> None:
        if dimensions < 8:
            raise ValueError("dimensions must be >= 8")
        self.dimensions = dimensions

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for token, weight in _tokenize(text):
            vector[_hash_index(token, self.dimensions)] += weight
        norm = math.sqrt(sum(value * value for value in vector))
        if norm == 0.0:
            return vector
        return [value / norm for value in vector]


class SentenceTransformerEmbedder:
    """Optional high-quality embedder (requires ``sentence-transformers``)."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ConfigError(
                "sentence-transformers is not installed; run "
                "`uv add sentence-transformers` or use provider=hashing"
            ) from exc
        self._model = SentenceTransformer(model_name)
        self.dimensions = int(self._model.get_sentence_embedding_dimension())

    def embed(self, text: str) -> list[float]:
        vector = self._model.encode(text or "", normalize_embeddings=True)
        return [float(value) for value in vector]


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("vectors must have the same dimension")
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    similarity = dot / (left_norm * right_norm)
    return max(-1.0, min(1.0, similarity))


def get_embedder(params: dict[str, Any] | None = None) -> Embedder:
    params = params or {}
    provider = str(params.get("provider", "hashing")).lower()
    if provider in {"hashing", "offline", "local"}:
        return HashingEmbedder(int(params.get("dimensions", 1024)))
    if provider in {"sentence-transformers", "sentence_transformers", "st"}:
        return SentenceTransformerEmbedder(str(params.get("model", "all-MiniLM-L6-v2")))
    raise ConfigError(
        f"unknown embedding provider {provider!r}; expected 'hashing' or 'sentence-transformers'"
    )
