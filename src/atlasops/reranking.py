"""Cross-Encoder reranker adapters over fused retrieval candidates."""

from __future__ import annotations

import math
import os
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Protocol

from atlasops.access import UserContext
from atlasops.retrieval import RetrievalResult
from atlasops.sparse import tokenize_for_bm25


class RerankerError(RuntimeError):
    """Raised when a reranker is unavailable or returns invalid scores."""


class RerankerProvider(Protocol):
    def score(self, query: str, documents: Sequence[str]) -> list[float]: ...


class LexicalCrossEncoderReranker:
    """Deterministic query/document interaction fallback for local evaluation."""

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        query_tokens = tuple(tokenize_for_bm25(query))
        if not query_tokens:
            return [0.0 for _ in documents]
        query_counts = Counter(query_tokens)
        normalized_query = _normalize_phrase(query)

        scores: list[float] = []
        for document in documents:
            document_tokens = set(tokenize_for_bm25(document))
            covered = sum(
                query_counts[token]
                for token in query_counts
                if token in document_tokens
            )
            coverage = covered / len(query_tokens)
            phrase_bonus = (
                1.0
                if normalized_query
                and normalized_query in _normalize_phrase(document)
                else 0.0
            )
            scores.append(min(1.0, 0.75 * coverage + 0.25 * phrase_bonus))
        return scores


class SentenceTransformersCrossEncoderReranker:
    def __init__(
        self,
        model_name: str,
        *,
        batch_size: int = 16,
        max_length: int = 512,
        device: str | None = None,
        model: object | None = None,
    ) -> None:
        if batch_size <= 0 or max_length <= 0:
            raise ValueError("batch_size and max_length must be positive")
        self.model_name = model_name
        self.batch_size = batch_size
        self.max_length = max_length
        self.device = device
        if model is not None:
            self.model = model
            return
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as error:
            raise RerankerError(
                "sentence-transformers is required for this reranker; "
                "install the optional runtime before selecting it"
            ) from error
        self.model = CrossEncoder(
            model_name,
            max_length=max_length,
            device=device,
        )

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        try:
            raw_scores = self.model.predict(
                [(query, document) for document in documents],
                batch_size=self.batch_size,
            )
            scores = [float(value) for value in raw_scores]
        except Exception as error:
            raise RerankerError(f"cross-encoder scoring failed: {error}") from error
        if len(scores) != len(documents) or not all(
            math.isfinite(score) for score in scores
        ):
            raise RerankerError("cross-encoder returned invalid scores")
        return scores


class RerankRetrievalConfig:
    def __init__(
        self,
        *,
        candidate_limit: int = 20,
        minimum_score: float = 0.05,
        max_per_logical_document: int = 2,
    ) -> None:
        if candidate_limit <= 0:
            raise ValueError("candidate_limit must be positive")
        if max_per_logical_document <= 0:
            raise ValueError("max_per_logical_document must be positive")
        self.candidate_limit = candidate_limit
        self.minimum_score = minimum_score
        self.max_per_logical_document = max_per_logical_document


class RerankRetrievalService:
    def __init__(
        self,
        base_retrieval,
        reranker: RerankerProvider,
        *,
        config: RerankRetrievalConfig | None = None,
        max_top_k: int = 20,
    ) -> None:
        if max_top_k <= 0:
            raise ValueError("max_top_k must be positive")
        self.base_retrieval = base_retrieval
        self.reranker = reranker
        self.config = config or RerankRetrievalConfig()
        self.max_top_k = max_top_k

    def search(
        self,
        context: UserContext,
        query: str,
        *,
        top_k: int = 5,
        at: datetime | None = None,
    ) -> RetrievalResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query must not be blank")
        if not 1 <= top_k <= self.max_top_k:
            raise ValueError(f"top_k must be between 1 and {self.max_top_k}")
        if top_k > self.config.candidate_limit:
            raise ValueError("top_k cannot exceed rerank candidate_limit")

        base_result = self.base_retrieval.search(
            context,
            normalized_query,
            top_k=self.config.candidate_limit,
            at=at or datetime.now(UTC),
        )
        if not base_result.hits:
            return RetrievalResult(
                query=normalized_query,
                hits=(),
                status="no_evidence",
            )

        documents = [
            " ".join([*candidate.heading_path, candidate.text])
            for candidate in base_result.hits
        ]
        scores = self.reranker.score(normalized_query, documents)
        if len(scores) != len(base_result.hits):
            raise RerankerError("reranker returned a mismatched score count")

        scored = []
        for candidate, score in zip(base_result.hits, scores, strict=True):
            if not math.isfinite(score):
                raise RerankerError("reranker returned a non-finite score")
            if score < self.config.minimum_score:
                continue
            scored.append((candidate, float(score)))
        scored.sort(key=lambda item: (-item[1], item[0].chunk_id))

        hits = []
        document_counts: Counter[str] = Counter()
        for candidate, score in scored:
            logical_id = candidate.logical_document_id
            if (
                document_counts[logical_id]
                >= self.config.max_per_logical_document
            ):
                continue
            document_counts[logical_id] += 1
            hits.append(
                replace(
                    candidate,
                    score=score,
                    original_score=candidate.score,
                    rerank_score=score,
                    retriever="reranked",
                )
            )
            if len(hits) >= top_k:
                break
        return RetrievalResult(
            query=normalized_query,
            hits=tuple(hits),
            status="ok" if hits else "no_evidence",
        )


def reranker_from_environment() -> RerankerProvider:
    mode = os.getenv("ATLASOPS_RERANKER_MODE", "lexical").strip().lower()
    if mode == "lexical":
        return LexicalCrossEncoderReranker()
    if mode == "sentence_transformers":
        return SentenceTransformersCrossEncoderReranker(
            model_name=os.getenv(
                "ATLASOPS_RERANKER_MODEL",
                "BAAI/bge-reranker-v2-m3",
            ),
            batch_size=int(os.getenv("ATLASOPS_RERANKER_BATCH_SIZE", "16")),
            max_length=int(os.getenv("ATLASOPS_RERANKER_MAX_LENGTH", "512")),
            device=os.getenv("ATLASOPS_RERANKER_DEVICE") or None,
        )
    raise RerankerError(f"unsupported reranker mode: {mode}")


def _normalize_phrase(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())

