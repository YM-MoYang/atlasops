from __future__ import annotations

import math

from atlasops.embedding import (
    FeatureHashEmbedder,
    SentenceTransformerEmbeddingProvider,
)


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def test_feature_hash_embedding_is_deterministic_and_normalized() -> None:
    embedder = FeatureHashEmbedder(dimension=64)

    first = embedder.embed_query("Rollback the previous payment release")
    second = embedder.embed_documents(["Rollback the previous payment release"])[0]

    assert first == second
    assert len(first) == 64
    assert math.isclose(math.sqrt(sum(value * value for value in first)), 1.0)


def test_related_text_has_higher_similarity_than_unrelated_text() -> None:
    embedder = FeatureHashEmbedder(dimension=256)
    query = embedder.embed_query("production token rotation interval")
    related = embedder.embed_documents(
        ["Production token rotation interval is 30 days."]
    )[0]
    unrelated = embedder.embed_documents(
        ["Domestic cross-border payment fees and chargebacks."]
    )[0]

    assert cosine(query, related) > cosine(query, unrelated)


def test_invalid_embedding_dimension_is_rejected() -> None:
    try:
        FeatureHashEmbedder(dimension=8)
    except ValueError as error:
        assert "at least 16" in str(error)
    else:
        raise AssertionError("dimension validation did not run")


def test_sentence_transformer_adapter_supports_query_prefix_and_batches() -> None:
    class FakeSentenceTransformer:
        def get_embedding_dimension(self) -> int:
            return 3

        def encode(
            self,
            texts: list[str],
            *,
            batch_size: int,
            normalize_embeddings: bool,
            show_progress_bar: bool,
        ) -> list[list[float]]:
            assert batch_size == 2
            assert normalize_embeddings is True
            assert show_progress_bar is False
            return [
                [float(index + 1), float(len(text)), 1.0]
                for index, text in enumerate(texts)
            ]

    provider = SentenceTransformerEmbeddingProvider(
        "fake-model",
        batch_size=2,
        query_prefix="query: ",
        model=FakeSentenceTransformer(),
    )

    documents = provider.embed_documents(["short", "a passage"])
    query = provider.embed_query("value")

    assert provider.dimension == 3
    assert documents == [[1.0, 5.0, 1.0], [2.0, 9.0, 1.0]]
    assert query == [1.0, len("query: value"), 1.0]

