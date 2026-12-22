"""Tenant-aware in-memory BM25 sparse indexing and retrieval."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import UserContext, build_retrieval_scope
from atlasops.db.models import (
    DocumentChunk,
    DocumentRevision,
    RevisionAclGroup,
    Tenant,
)
from atlasops.retrieval import RetrievalCandidate, RetrievalResult

WORD_PATTERN = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
STOP_WORDS = frozenset(
    {"a", "an", "and", "are", "for", "in", "is", "of", "the", "to", "with"}
)


def tokenize_for_bm25(text: str) -> tuple[str, ...]:
    normalized = text.lower()
    words = [
        word
        for word in WORD_PATTERN.findall(normalized)
        if word not in STOP_WORDS
    ]
    cjk = CJK_PATTERN.findall(normalized)
    cjk_bigrams = [
        "".join(cjk[index : index + 2])
        for index in range(len(cjk) - 1)
    ]
    return tuple(words + cjk + cjk_bigrams)


@dataclass(frozen=True)
class SparseDocument:
    chunk_id: str
    tenant_id: str
    logical_document_id: str
    revision_id: str
    parent_chunk_id: str | None
    acl_groups: frozenset[str]
    is_current: bool
    effective_from: datetime | None
    effective_to: datetime | None
    text: str
    parent_text: str | None
    page_start: int | None
    page_end: int | None
    heading_path: tuple[str, ...]
    tokens: tuple[str, ...]
    term_frequencies: dict[str, int]


class BM25SparseIndex:
    def __init__(self, *, k1: float = 1.5, b: float = 0.75) -> None:
        if k1 < 0:
            raise ValueError("k1 must be non-negative")
        if not 0.0 <= b <= 1.0:
            raise ValueError("b must be between 0 and 1")
        self.k1 = k1
        self.b = b
        self._documents: dict[str, SparseDocument] = {}

    def upsert(self, documents: list[SparseDocument]) -> None:
        for document in documents:
            self._documents[document.chunk_id] = document

    def delete_revision(self, tenant_id: str, revision_id: str) -> None:
        self._documents = {
            chunk_id: document
            for chunk_id, document in self._documents.items()
            if not (
                document.tenant_id == tenant_id
                and document.revision_id == revision_id
            )
        }

    def delete_other_revisions(
        self,
        *,
        tenant_id: str,
        logical_document_id: str,
        keep_revision_id: str,
    ) -> None:
        self._documents = {
            chunk_id: document
            for chunk_id, document in self._documents.items()
            if not (
                document.tenant_id == tenant_id
                and document.logical_document_id == logical_document_id
                and document.revision_id != keep_revision_id
            )
        }

    def delete_document(self, tenant_id: str, logical_document_id: str) -> None:
        self._documents = {
            chunk_id: document
            for chunk_id, document in self._documents.items()
            if not (
                document.tenant_id == tenant_id
                and document.logical_document_id == logical_document_id
            )
        }

    def search(
        self,
        scope,
        query: str,
        *,
        top_k: int,
        minimum_score: float = 0.0,
    ) -> list[RetrievalCandidate]:
        if top_k <= 0 or not scope.allowed_groups:
            return []
        query_tokens = tokenize_for_bm25(query)
        if not query_tokens:
            return []

        eligible = [
            document
            for document in self._documents.values()
            if self._is_eligible(document, scope)
        ]
        if not eligible:
            return []

        document_count = len(eligible)
        average_length = sum(len(doc.tokens) for doc in eligible) / document_count
        if average_length == 0:
            return []
        query_counts = Counter(query_tokens)
        document_frequencies = {
            token: sum(token in document.term_frequencies for document in eligible)
            for token in query_counts
        }
        scored: list[RetrievalCandidate] = []
        for document in eligible:
            score = 0.0
            document_length = len(document.tokens)
            for token, query_frequency in query_counts.items():
                term_frequency = document.term_frequencies.get(token, 0)
                if term_frequency == 0:
                    continue
                document_frequency = document_frequencies[token]
                inverse_document_frequency = math.log(
                    (document_count - document_frequency + 0.5)
                    / (document_frequency + 0.5)
                    + 1.0
                )
                normalization = self.k1 * (
                    1.0
                    - self.b
                    + self.b * document_length / average_length
                )
                score += (
                    inverse_document_frequency
                    * query_frequency
                    * term_frequency
                    * (self.k1 + 1.0)
                    / (term_frequency + normalization)
                )
            if score <= 0.0 or score < minimum_score:
                continue
            scored.append(
                RetrievalCandidate(
                    chunk_id=document.chunk_id,
                    parent_chunk_id=document.parent_chunk_id,
                    logical_document_id=document.logical_document_id,
                    revision_id=document.revision_id,
                    score=score,
                    text=document.text,
                    parent_text=document.parent_text,
                    page_start=document.page_start,
                    page_end=document.page_end,
                    heading_path=document.heading_path,
                    retriever="sparse",
                )
            )
        scored.sort(key=lambda candidate: (-candidate.score, candidate.chunk_id))
        return scored[:top_k]

    @staticmethod
    def _is_eligible(document: SparseDocument, scope) -> bool:
        if document.tenant_id != scope.tenant_id:
            return False
        if not document.is_current:
            return False
        if not scope.allowed_groups.intersection(document.acl_groups):
            return False
        effective_from = _as_utc(document.effective_from)
        effective_to = _as_utc(document.effective_to)
        if effective_from is not None and scope.as_of < effective_from:
            return False
        if effective_to is not None and scope.as_of >= effective_to:
            return False
        return True


class SparseIndexService:
    def __init__(self, session: Session, index: BM25SparseIndex) -> None:
        self.session = session
        self.index = index

    def index_revision(self, tenant_id: str, revision_id: str) -> int:
        revision = self.session.get(DocumentRevision, revision_id)
        if revision is None or revision.tenant_id != tenant_id:
            raise ValueError("revision does not exist in the requested tenant")
        if not revision.is_current:
            raise ValueError("only the current revision can be indexed")
        chunks = self.session.scalars(
            select(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == tenant_id,
                DocumentChunk.revision_id == revision_id,
                DocumentChunk.chunk_kind == "child",
            )
            .order_by(DocumentChunk.ordinal)
        ).all()
        if not chunks:
            raise ValueError("revision has no child chunks to index")
        acl_groups = frozenset(
            self.session.scalars(
                select(RevisionAclGroup.group_name).where(
                    RevisionAclGroup.tenant_id == tenant_id,
                    RevisionAclGroup.revision_id == revision_id,
                )
            ).all()
        )
        if not acl_groups:
            raise ValueError("revision has no ACL groups")

        documents: list[SparseDocument] = []
        for chunk in chunks:
            parent_text: str | None = None
            if chunk.parent_chunk_id is not None:
                parent = self.session.get(DocumentChunk, chunk.parent_chunk_id)
                if parent is not None:
                    parent_text = parent.content
            indexed_text = " ".join([*chunk.heading_path, chunk.content])
            tokens = tokenize_for_bm25(indexed_text)
            documents.append(
                SparseDocument(
                    chunk_id=chunk.chunk_id,
                    tenant_id=tenant_id,
                    logical_document_id=revision.logical_document_id,
                    revision_id=revision.revision_id,
                    parent_chunk_id=chunk.parent_chunk_id,
                    acl_groups=acl_groups,
                    is_current=revision.is_current,
                    effective_from=revision.effective_from,
                    effective_to=revision.effective_to,
                    text=chunk.content,
                    parent_text=parent_text,
                    page_start=chunk.page_start,
                    page_end=chunk.page_end,
                    heading_path=tuple(chunk.heading_path),
                    tokens=tokens,
                    term_frequencies=dict(Counter(tokens)),
                )
            )
        self.index.delete_other_revisions(
            tenant_id=tenant_id,
            logical_document_id=revision.logical_document_id,
            keep_revision_id=revision.revision_id,
        )
        self.index.upsert(documents)
        return len(documents)

    def index_current_revisions(self, tenant_id: str) -> int:
        revisions = self.session.scalars(
            select(DocumentRevision)
            .join(
                DocumentChunk,
                (DocumentChunk.tenant_id == DocumentRevision.tenant_id)
                & (DocumentChunk.revision_id == DocumentRevision.revision_id),
            )
            .where(
                DocumentRevision.tenant_id == tenant_id,
                DocumentRevision.is_current.is_(True),
                DocumentChunk.chunk_kind == "child",
            )
            .distinct()
            .order_by(DocumentRevision.revision_id)
        ).all()
        return sum(
            self.index_revision(tenant_id, revision.revision_id)
            for revision in revisions
        )


class SparseRetrievalService:
    def __init__(
        self,
        index: BM25SparseIndex,
        *,
        max_top_k: int = 20,
        minimum_score: float = 0.0,
    ) -> None:
        if max_top_k <= 0:
            raise ValueError("max_top_k must be positive")
        if minimum_score < 0:
            raise ValueError("minimum_score must be non-negative")
        self.index = index
        self.max_top_k = max_top_k
        self.minimum_score = minimum_score

    @classmethod
    def from_session(
        cls,
        session: Session,
        *,
        max_top_k: int = 20,
        minimum_score: float = 0.0,
    ) -> SparseRetrievalService:
        index = BM25SparseIndex()
        service = SparseIndexService(session, index)
        for tenant_id in session.scalars(select(Tenant.tenant_id)).all():
            service.index_current_revisions(tenant_id)
        return cls(
            index,
            max_top_k=max_top_k,
            minimum_score=minimum_score,
        )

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
        scope = build_retrieval_scope(context, at=at or datetime.now(UTC))
        hits = self.index.search(
            scope,
            normalized_query,
            top_k=top_k,
            minimum_score=self.minimum_score,
        )
        return RetrievalResult(
            query=normalized_query,
            hits=tuple(hits),
            status="ok" if hits else "no_evidence",
        )


def _as_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value

