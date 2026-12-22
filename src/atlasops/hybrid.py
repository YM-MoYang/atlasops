"""Weighted reciprocal-rank fusion for Dense and Sparse candidates."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.db.models import DocumentRevision
from atlasops.retrieval import (
    RetrievalCandidate,
    RetrievalResult,
    RetrieverContribution,
)


@dataclass(frozen=True)
class HybridRetrievalConfig:
    rrf_k: int = 60
    dense_weight: float = 1.0
    sparse_weight: float = 1.0
    dense_candidate_limit: int = 20
    sparse_candidate_limit: int = 20

    def __post_init__(self) -> None:
        if self.rrf_k <= 0:
            raise ValueError("rrf_k must be positive")
        if self.dense_weight < 0 or self.sparse_weight < 0:
            raise ValueError("RRF weights must be non-negative")
        if self.dense_weight == 0 and self.sparse_weight == 0:
            raise ValueError("at least one retriever weight must be positive")
        if self.dense_candidate_limit <= 0 or self.sparse_candidate_limit <= 0:
            raise ValueError("candidate limits must be positive")


class HybridRetrievalService:
    def __init__(
        self,
        session: Session,
        dense_retrieval,
        sparse_retrieval,
        *,
        config: HybridRetrievalConfig | None = None,
        max_top_k: int = 20,
    ) -> None:
        if max_top_k <= 0:
            raise ValueError("max_top_k must be positive")
        self.session = session
        self.dense_retrieval = dense_retrieval
        self.sparse_retrieval = sparse_retrieval
        self.config = config or HybridRetrievalConfig()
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
        now = at or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("retrieval time must include a timezone")

        dense_hits: tuple[RetrievalCandidate, ...] = ()
        sparse_hits: tuple[RetrievalCandidate, ...] = ()
        if self.config.dense_weight > 0:
            dense_result = self.dense_retrieval.search(
                context,
                normalized_query,
                top_k=self.config.dense_candidate_limit,
                at=now,
            )
            dense_hits = dense_result.hits
        if self.config.sparse_weight > 0:
            sparse_result = self.sparse_retrieval.search(
                context,
                normalized_query,
                top_k=self.config.sparse_candidate_limit,
                at=now,
            )
            sparse_hits = sparse_result.hits

        revision_ids = {
            hit.revision_id for hit in [*dense_hits, *sparse_hits]
        }
        current_revision_ids = (
            set(
                self.session.scalars(
                    select(DocumentRevision.revision_id).where(
                        DocumentRevision.tenant_id == context.tenant_id,
                        DocumentRevision.is_current.is_(True),
                        DocumentRevision.revision_id.in_(revision_ids),
                    )
                ).all()
            )
            if revision_ids
            else set()
        )

        fused: dict[str, tuple[RetrievalCandidate, float, list[RetrieverContribution]]] = {}
        self._add_component(
            fused,
            dense_hits,
            current_revision_ids=current_revision_ids,
            retriever="dense",
            rank_constant=self.config.rrf_k,
            weight=self.config.dense_weight,
        )
        self._add_component(
            fused,
            sparse_hits,
            current_revision_ids=current_revision_ids,
            retriever="sparse",
            rank_constant=self.config.rrf_k,
            weight=self.config.sparse_weight,
        )

        ranked = [
            replace(
                candidate,
                score=fused_score,
                retriever="hybrid",
                component_scores=tuple(
                    sorted(contributions, key=lambda item: item.retriever)
                ),
            )
            for candidate, fused_score, contributions in fused.values()
        ]
        ranked.sort(key=lambda candidate: (-candidate.score, candidate.chunk_id))
        hits = tuple(ranked[:top_k])
        return RetrievalResult(
            query=normalized_query,
            hits=hits,
            status="ok" if hits else "no_evidence",
        )

    @staticmethod
    def _add_component(
        fused: dict[
            str,
            tuple[RetrievalCandidate, float, list[RetrieverContribution]],
        ],
        hits: tuple[RetrievalCandidate, ...],
        *,
        current_revision_ids: set[str],
        retriever: str,
        rank_constant: int,
        weight: float,
    ) -> None:
        for rank, candidate in enumerate(hits, start=1):
            if candidate.revision_id not in current_revision_ids:
                continue
            contribution = 1.0 / (rank_constant + rank)
            weighted_score = weight * contribution
            existing = fused.get(candidate.chunk_id)
            if existing is None:
                fused[candidate.chunk_id] = (
                    candidate,
                    weighted_score,
                    [
                        RetrieverContribution(
                            retriever=retriever,
                            rank=rank,
                            raw_score=candidate.score,
                        )
                    ],
                )
                continue
            base, current_score, contributions = existing
            contributions.append(
                RetrieverContribution(
                    retriever=retriever,
                    rank=rank,
                    raw_score=candidate.score,
                )
            )
            fused[candidate.chunk_id] = (
                base,
                current_score + weighted_score,
                contributions,
            )

