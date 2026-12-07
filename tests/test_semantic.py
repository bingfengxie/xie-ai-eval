from __future__ import annotations

from com.ai.eval.config import EvaluatorConfig
from com.ai.eval.evaluators.semantic import EmbeddingSimilarityEvaluator
from tests.support import make_context


async def test_identical_answer_scores_one() -> None:
    config = EvaluatorConfig(
        type="embedding_similarity", params={"embedder": {"dimensions": 256}}
    )
    evaluator = EmbeddingSimilarityEvaluator(config)
    metric = await evaluator.evaluate(
        make_context(
            output="Paris is the capital of France",
            expected="Paris is the capital of France",
            config=config,
        )
    )
    assert metric.score == 1.0
    assert metric.passed is True


async def test_related_answer_beats_unrelated() -> None:
    config = EvaluatorConfig(type="embedding_similarity", threshold=0.3)
    evaluator = EmbeddingSimilarityEvaluator(config)
    related = await evaluator.evaluate(
        make_context(
            output="The capital of France is Paris",
            expected="Paris is the capital of France.",
            config=config,
        )
    )
    unrelated = await evaluator.evaluate(
        make_context(
            output="Industrial robots and sensors",
            expected="Paris is the capital of France.",
            config=config,
        )
    )
    assert related.score > unrelated.score
    assert related.score > 0.3


async def test_missing_reference_fails() -> None:
    config = EvaluatorConfig(type="embedding_similarity")
    metric = await EmbeddingSimilarityEvaluator(config).evaluate(
        make_context(output="anything", expected=None, config=config)
    )
    assert metric.score == 0.0
    assert metric.passed is False
