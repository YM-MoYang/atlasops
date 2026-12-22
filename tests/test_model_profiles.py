from __future__ import annotations

from atlasops.model_profiles import (
    FALLBACK_PROFILE,
    REAL_LOCAL_PROFILE,
    profile_for_embedding_mode,
)


def test_fallback_profile_keeps_lexical_safe_defaults() -> None:
    profile = profile_for_embedding_mode("feature_hash")

    assert profile is FALLBACK_PROFILE
    assert profile.embedding_model is None
    assert profile.dense_min_score == 0.25
    assert profile.sparse_min_score == 3.0
    assert profile.reranker_mode == "lexical"
    assert profile.rerank_min_score == 0.05
    assert profile.dense_weight == 1.0
    assert profile.sparse_weight == 1.0


def test_real_local_profile_locks_calibrated_configuration() -> None:
    profile = profile_for_embedding_mode("sentence_transformers")

    assert profile is REAL_LOCAL_PROFILE
    assert profile.embedding_model == "BAAI/bge-m3"
    assert profile.dense_min_score == 0.60
    assert profile.sparse_min_score == 2.5
    assert profile.reranker_mode == "sentence_transformers"
    assert profile.reranker_model == "BAAI/bge-reranker-base"
    assert profile.rerank_min_score == 0.0
    assert profile.rrf_k == 60
    assert profile.dense_weight == 0.5
    assert profile.sparse_weight == 1.0
