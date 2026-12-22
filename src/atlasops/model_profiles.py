"""Locked retrieval settings for fallback and real local model profiles."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelProfile:
    name: str
    embedding_mode: str
    embedding_model: str | None
    dense_min_score: float
    sparse_min_score: float
    reranker_mode: str
    reranker_model: str | None
    rerank_min_score: float
    rrf_k: int
    dense_weight: float
    sparse_weight: float


FALLBACK_PROFILE = ModelProfile(
    name="fallback",
    embedding_mode="feature_hash",
    embedding_model=None,
    dense_min_score=0.25,
    sparse_min_score=3.0,
    reranker_mode="lexical",
    reranker_model=None,
    rerank_min_score=0.05,
    rrf_k=60,
    dense_weight=1.0,
    sparse_weight=1.0,
)

REAL_LOCAL_PROFILE = ModelProfile(
    name="real_local",
    embedding_mode="sentence_transformers",
    embedding_model="BAAI/bge-m3",
    dense_min_score=0.60,
    sparse_min_score=2.5,
    reranker_mode="sentence_transformers",
    reranker_model="BAAI/bge-reranker-base",
    rerank_min_score=0.0,
    rrf_k=60,
    dense_weight=0.5,
    sparse_weight=1.0,
)


def profile_for_embedding_mode(mode: str) -> ModelProfile:
    return REAL_LOCAL_PROFILE if mode == "sentence_transformers" else FALLBACK_PROFILE

