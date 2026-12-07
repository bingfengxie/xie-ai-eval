from __future__ import annotations

import pytest

from com.ai.eval.errors import ConfigError
from com.ai.eval.retrieval import HashingEmbedder, cosine_similarity, get_embedder


def test_embedding_is_deterministic() -> None:
    embedder = HashingEmbedder(256)
    assert embedder.embed("Paris is the capital of France") == embedder.embed(
        "Paris is the capital of France"
    )
    assert len(embedder.embed("text")) == 256


def test_similar_text_scores_higher_than_unrelated() -> None:
    embedder = HashingEmbedder(512)
    reference = embedder.embed("Paris is the capital of France")
    similar = embedder.embed("The capital of France is Paris")
    unrelated = embedder.embed("Industrial robots and sensors")
    assert cosine_similarity(reference, similar) > 0.5
    assert cosine_similarity(reference, similar) > cosine_similarity(
        reference, unrelated
    )


def test_zero_vector_similarity() -> None:
    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_dimension_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        cosine_similarity([1.0], [1.0, 2.0])


def test_get_embedder_unknown_provider() -> None:
    with pytest.raises(ConfigError, match="unknown embedding provider"):
        get_embedder({"provider": "nope"})


def test_get_embedder_hashing() -> None:
    embedder = get_embedder({"provider": "hashing", "dimensions": 64})
    assert embedder.dimensions == 64


def test_minimum_dimensions() -> None:
    with pytest.raises(ValueError):
        HashingEmbedder(2)
