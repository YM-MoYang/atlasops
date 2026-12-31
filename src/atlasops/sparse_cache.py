"""Fingerprint-validated BM25 sparse index cache to avoid per-request rebuilds."""

from __future__ import annotations

from threading import RLock

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from atlasops.db.models import DocumentChunk, DocumentRevision, Tenant
from atlasops.metrics import METRICS
from atlasops.sparse import (
    BM25SparseIndex,
    SparseIndexService,
    SparseRetrievalService,
)

Fingerprint = tuple[tuple[str, str, int], ...]


class CachedSparseIndexStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._cache: dict[str, tuple[Fingerprint, BM25SparseIndex]] = {}

    def get_index(self, session: Session) -> BM25SparseIndex:
        bind_key = _session_bind_key(session)
        fingerprint = compute_corpus_fingerprint(session)
        with self._lock:
            cached = self._cache.get(bind_key)
            if cached is not None and cached[0] == fingerprint:
                METRICS.inc("atlasops_sparse_cache_events_total", event="hit")
                return cached[1]

        index = BM25SparseIndex()
        indexer = SparseIndexService(session, index)
        for tenant_id in session.scalars(select(Tenant.tenant_id)).all():
            indexer.index_current_revisions(tenant_id)
        with self._lock:
            self._cache[bind_key] = (fingerprint, index)
        METRICS.inc("atlasops_sparse_cache_events_total", event="miss")
        return index

    def invalidate(self, bind_key: str | None = None) -> None:
        with self._lock:
            if bind_key is None:
                self._cache.clear()
            else:
                self._cache.pop(bind_key, None)
        METRICS.inc("atlasops_sparse_cache_events_total", event="invalidate")


def compute_corpus_fingerprint(session: Session) -> Fingerprint:
    rows = session.execute(
        select(
            DocumentRevision.tenant_id,
            DocumentRevision.revision_id,
            func.count(DocumentChunk.chunk_id),
        )
        .outerjoin(
            DocumentChunk,
            (DocumentChunk.tenant_id == DocumentRevision.tenant_id)
            & (DocumentChunk.revision_id == DocumentRevision.revision_id)
            & (DocumentChunk.chunk_kind == "child"),
        )
        .where(DocumentRevision.is_current.is_(True))
        .group_by(DocumentRevision.tenant_id, DocumentRevision.revision_id)
        .order_by(DocumentRevision.tenant_id, DocumentRevision.revision_id)
    ).all()
    return tuple((str(t), str(r), int(c)) for t, r, c in rows)


def _session_bind_key(session: Session) -> str:
    bind = session.get_bind()
    url = getattr(bind, "url", None)
    if url is None:
        return str(id(bind))
    rendered = str(url)
    if rendered.endswith(":memory:") or rendered == "sqlite+pysqlite://":
        return f"{rendered}#{id(bind)}"
    return rendered


SPARSE_CACHE = CachedSparseIndexStore()


def get_cached_sparse_service(
    session: Session,
    *,
    minimum_score: float = 0.0,
    max_top_k: int = 20,
) -> SparseRetrievalService:
    index = SPARSE_CACHE.get_index(session)
    return SparseRetrievalService(
        index,
        minimum_score=minimum_score,
        max_top_k=max_top_k,
    )


def invalidate_sparse_cache() -> None:
    SPARSE_CACHE.invalidate()
