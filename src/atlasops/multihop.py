"""Deterministic multi-hop query decomposition and evidence grouping."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.db.models import DocumentRevision
from atlasops.query_planning import QueryRoute, RuleBasedQueryPlanner
from atlasops.retrieval import (
    RetrievalCandidate,
    RetrievalResult,
    RetrieverContribution,
)


class SearchableRetriever(Protocol):
    def search(
        self,
        context: UserContext,
        query: str,
        *,
        top_k: int = 5,
        at: datetime | None = None,
    ) -> RetrievalResult: ...


@dataclass(frozen=True)
class MultiHopRetrievalConfig:
    rrf_k: int = 60
    route_candidate_limit: int = 5
    max_per_logical_document: int = 1
    max_routes: int = 4

    def __post_init__(self) -> None:
        if self.rrf_k <= 0:
            raise ValueError("rrf_k must be positive")
        if self.route_candidate_limit <= 0:
            raise ValueError("route_candidate_limit must be positive")
        if self.max_per_logical_document <= 0:
            raise ValueError("max_per_logical_document must be positive")
        if self.max_routes <= 0:
            raise ValueError("max_routes must be positive")


@dataclass(frozen=True)
class EvidenceGroup:
    route: QueryRoute
    hits: tuple[RetrievalCandidate, ...]
    status: str


@dataclass(frozen=True)
class FusedEvidence:
    logical_document_id: str
    revision_id: str
    chunk_id: str
    supporting_routes: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class MultiHopRetrievalResult:
    query: str
    routes: tuple[QueryRoute, ...]
    evidence_groups: tuple[EvidenceGroup, ...]
    hits: tuple[RetrievalCandidate, ...]
    fused_evidence: tuple[FusedEvidence, ...]
    rejected_stale_revision_ids: tuple[str, ...]
    status: str


class MultiHopRetrievalService:
    def __init__(
        self,
        base_retrieval: SearchableRetriever,
        *,
        planner: RuleBasedQueryPlanner | None = None,
        config: MultiHopRetrievalConfig | None = None,
        session: Session | None = None,
        max_top_k: int = 20,
    ) -> None:
        if max_top_k <= 0:
            raise ValueError("max_top_k must be positive")
        self.base_retrieval = base_retrieval
        self.session = session
        self.config = config or MultiHopRetrievalConfig()
        self.planner = planner or RuleBasedQueryPlanner(
            max_routes=self.config.max_routes
        )
        self.max_top_k = max_top_k

    def search(
        self,
        context: UserContext,
        query: str,
        *,
        top_k: int = 5,
        at: datetime | None = None,
    ) -> RetrievalResult:
        result = self.search_with_trace(
            context,
            query,
            top_k=top_k,
            at=at,
        )
        return RetrievalResult(
            query=result.query,
            hits=result.hits,
            status=result.status,
        )

    def search_with_trace(
        self,
        context: UserContext,
        query: str,
        *,
        top_k: int = 5,
        at: datetime | None = None,
    ) -> MultiHopRetrievalResult:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query must not be blank")
        if not 1 <= top_k <= self.max_top_k:
            raise ValueError(f"top_k must be between 1 and {self.max_top_k}")
        now = at or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("retrieval time must include a timezone")

        plan = self.planner.plan(normalized_query)
        route_results = [
            (
                route,
                self.base_retrieval.search(
                    context,
                    route.query,
                    top_k=self.config.route_candidate_limit,
                    at=now,
                ),
            )
            for route in plan.routes
        ]
        all_candidates = [
            candidate
            for _, route_result in route_results
            for candidate in route_result.hits
        ]
        current_revision_ids = self._current_revision_ids(
            context,
            {candidate.revision_id for candidate in all_candidates},
        )
        rejected_stale = sorted(
            {
                candidate.revision_id
                for candidate in all_candidates
                if candidate.revision_id not in current_revision_ids
            }
        )
        groups: list[EvidenceGroup] = []
        fused: dict[
            str,
            tuple[RetrievalCandidate, float, list[RetrieverContribution]],
        ] = {}
        for route_index, (route, route_result) in enumerate(
            route_results,
            start=1,
        ):
            route_hits = tuple(
                candidate
                for candidate in route_result.hits
                if candidate.revision_id in current_revision_ids
            )
            groups.append(
                EvidenceGroup(
                    route=route,
                    hits=route_hits,
                    status="ok" if route_hits else "no_evidence",
                )
            )
            label = f"route_{route_index}:{route.kind}"
            for rank, candidate in enumerate(route_hits, start=1):
                contribution_score = route.weight / (
                    self.config.rrf_k + rank
                )
                contribution = RetrieverContribution(
                    retriever=label,
                    rank=rank,
                    raw_score=candidate.score,
                )
                existing = fused.get(candidate.chunk_id)
                if existing is None:
                    fused[candidate.chunk_id] = (
                        candidate,
                        contribution_score,
                        [contribution],
                    )
                    continue
                base, current_score, contributions = existing
                contributions.append(contribution)
                fused[candidate.chunk_id] = (
                    base,
                    current_score + contribution_score,
                    contributions,
                )

        ranked = [
            replace(
                candidate,
                score=score,
                retriever="multihop",
                original_score=(
                    candidate.original_score
                    if candidate.original_score is not None
                    else candidate.score
                ),
                component_scores=tuple(
                    sorted(
                        contributions,
                        key=lambda item: item.retriever,
                    )
                ),
            )
            for candidate, score, contributions in fused.values()
        ]
        ranked.sort(key=lambda candidate: (-candidate.score, candidate.chunk_id))

        hits: list[RetrievalCandidate] = []
        document_counts: Counter[str] = Counter()
        for candidate in ranked:
            logical_id = candidate.logical_document_id
            if (
                document_counts[logical_id]
                >= self.config.max_per_logical_document
            ):
                continue
            document_counts[logical_id] += 1
            hits.append(candidate)
            if len(hits) >= top_k:
                break

        fused_evidence = tuple(
            FusedEvidence(
                logical_document_id=hit.logical_document_id,
                revision_id=hit.revision_id,
                chunk_id=hit.chunk_id,
                supporting_routes=tuple(
                    contribution.retriever
                    for contribution in hit.component_scores
                ),
                score=hit.score,
            )
            for hit in hits
        )
        return MultiHopRetrievalResult(
            query=normalized_query,
            routes=plan.routes,
            evidence_groups=tuple(groups),
            hits=tuple(hits),
            fused_evidence=fused_evidence,
            rejected_stale_revision_ids=tuple(rejected_stale),
            status="ok" if hits else "no_evidence",
        )

    def _current_revision_ids(
        self,
        context: UserContext,
        revision_ids: set[str],
    ) -> set[str]:
        if self.session is None or not revision_ids:
            return revision_ids
        return set(
            self.session.scalars(
                select(DocumentRevision.revision_id).where(
                    DocumentRevision.tenant_id == context.tenant_id,
                    DocumentRevision.is_current.is_(True),
                    DocumentRevision.revision_id.in_(revision_ids),
                )
            ).all()
        )
