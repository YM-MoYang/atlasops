"""ACL-filtered Dense retrieval with parent-context expansion."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import (
    DocumentAccessScope,
    UserContext,
    build_retrieval_scope,
    evaluate_document_access,
)
from atlasops.db.models import DocumentChunk, DocumentRevision, RevisionAclGroup
from atlasops.dense_index import DenseSearchHit, QdrantDenseIndex
from atlasops.embedding import EmbeddingProvider


@dataclass(frozen=True)
class RetrieverContribution:
    retriever: str
    rank: int
    raw_score: float


@dataclass(frozen=True)
class RetrievalCandidate:
    chunk_id: str
    parent_chunk_id: str | None
    logical_document_id: str
    revision_id: str
    score: float
    text: str
    parent_text: str | None
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    retriever: str = "dense"
    component_scores: tuple[RetrieverContribution, ...] = ()
    original_score: float | None = None
    rerank_score: float | None = None


RetrievedChunk = RetrievalCandidate


@dataclass(frozen=True)
class RetrievalResult:
    query: str
    hits: tuple[RetrievedChunk, ...]
    status: str


class DenseRetrievalService:
    def __init__(
        self,
        session: Session,
        index: QdrantDenseIndex,
        embedder: EmbeddingProvider,
        *,
        min_score: float = 0.25,
        max_top_k: int = 20,
    ) -> None:
        if not -1.0 <= min_score <= 1.0:
            raise ValueError("min_score must be within the cosine score range")
        if max_top_k <= 0:
            raise ValueError("max_top_k must be positive")
        self.session = session
        self.index = index
        self.embedder = embedder
        self.min_score = min_score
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
        scope = build_retrieval_scope(context, at=now)
        query_vector = self.embedder.embed_query(normalized_query)
        qdrant_hits = self.index.search(
            scope,
            query_vector=query_vector,
            limit=top_k,
            score_threshold=self.min_score,
        )

        hits: list[RetrievedChunk] = []
        seen_chunk_ids: set[str] = set()
        for hit in qdrant_hits:
            retrieved = self._validate_and_expand(context, hit, at=now)
            if retrieved is None or retrieved.chunk_id in seen_chunk_ids:
                continue
            seen_chunk_ids.add(retrieved.chunk_id)
            hits.append(retrieved)

        return RetrievalResult(
            query=normalized_query,
            hits=tuple(hits),
            status="ok" if hits else "no_evidence",
        )

    def _validate_and_expand(
        self,
        context: UserContext,
        hit: DenseSearchHit,
        *,
        at: datetime,
    ) -> RetrievedChunk | None:
        payload = hit.payload
        payload_groups = {
            str(group) for group in payload.get("acl_groups", [])
        }
        if (
            payload.get("tenant_id") != context.tenant_id
            or payload.get("chunk_kind") != "child"
            or payload.get("is_current") is not True
            or not context.groups.intersection(payload_groups)
        ):
            return None

        revision_id = payload.get("revision_id")
        chunk_id = payload.get("chunk_id")
        if not isinstance(revision_id, str) or not isinstance(chunk_id, str):
            return None
        revision = self.session.get(DocumentRevision, revision_id)
        if revision is None or revision.tenant_id != context.tenant_id:
            return None
        decision = evaluate_document_access(
            context,
            self._revision_access_scope(revision),
            at=at,
        )
        if not decision.allowed:
            return None

        child = self.session.get(DocumentChunk, chunk_id)
        if (
            child is None
            or child.tenant_id != context.tenant_id
            or child.revision_id != revision.revision_id
            or child.chunk_kind != "child"
        ):
            return None
        parent_text: str | None = None
        if child.parent_chunk_id is not None:
            parent = self.session.get(DocumentChunk, child.parent_chunk_id)
            if (
                parent is None
                or parent.tenant_id != context.tenant_id
                or parent.revision_id != revision.revision_id
                or parent.chunk_kind != "parent"
            ):
                return None
            parent_text = parent.content

        return RetrievedChunk(
            chunk_id=child.chunk_id,
            parent_chunk_id=child.parent_chunk_id,
            logical_document_id=revision.logical_document_id,
            revision_id=revision.revision_id,
            score=hit.score,
            text=child.content,
            parent_text=parent_text,
            page_start=child.page_start,
            page_end=child.page_end,
            heading_path=tuple(child.heading_path),
        )

    def _revision_access_scope(
        self,
        revision: DocumentRevision,
    ) -> DocumentAccessScope:
        acl_groups = frozenset(
            self.session.scalars(
                select(RevisionAclGroup.group_name).where(
                    RevisionAclGroup.tenant_id == revision.tenant_id,
                    RevisionAclGroup.revision_id == revision.revision_id,
                )
            ).all()
        )
        return DocumentAccessScope(
            tenant_id=revision.tenant_id,
            acl_groups=acl_groups,
            is_current=revision.is_current,
            effective_from=(
                revision.effective_from.replace(tzinfo=UTC)
                if revision.effective_from is not None
                and revision.effective_from.tzinfo is None
                else revision.effective_from
            ),
            effective_to=(
                revision.effective_to.replace(tzinfo=UTC)
                if revision.effective_to is not None
                and revision.effective_to.tzinfo is None
                else revision.effective_to
            ),
        )

