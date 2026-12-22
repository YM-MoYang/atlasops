from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.access import UserContext
from atlasops.api.dependencies import get_hybrid_retrieval_service
from atlasops.db import Base, DocumentRevision, LogicalDocument, Tenant
from atlasops.hybrid import HybridRetrievalConfig, HybridRetrievalService
from atlasops.main import app
from atlasops.retrieval import RetrievalCandidate, RetrievalResult

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def candidate(
    chunk_id: str,
    revision_id: str,
    score: float,
    retriever: str,
) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=chunk_id,
        parent_chunk_id=f"{revision_id}:parent",
        logical_document_id=f"doc-{revision_id}",
        revision_id=revision_id,
        score=score,
        text=f"Evidence for {chunk_id}",
        parent_text=f"Parent for {chunk_id}",
        page_start=1,
        page_end=1,
        heading_path=("Runbook",),
        retriever=retriever,
    )


class FakeRetriever:
    def __init__(self, hits: tuple[RetrievalCandidate, ...]) -> None:
        self.hits = hits
        self.requested_limits: list[int] = []

    def search(
        self,
        _context: UserContext,
        query: str,
        *,
        top_k: int,
        at: datetime,
    ) -> RetrievalResult:
        self.requested_limits.append(top_k)
        selected = self.hits[:top_k]
        return RetrievalResult(
            query=query,
            hits=selected,
            status="ok" if selected else "no_evidence",
        )


def context() -> UserContext:
    return UserContext(
        tenant_id="tenant-a",
        user_id="user-1",
        groups=frozenset({"all", "ops"}),
    )


def session_with_revisions(*revision_ids: str) -> Session:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    session.add(Tenant(tenant_id="tenant-a", name="Tenant A"))
    session.flush()
    for revision_id in revision_ids:
        logical_id = f"doc-{revision_id}"
        session.add(
            LogicalDocument(
                tenant_id="tenant-a",
                logical_document_id=logical_id,
            )
        )
        session.flush()
        session.add(
            DocumentRevision(
                revision_id=revision_id,
                tenant_id="tenant-a",
                logical_document_id=logical_id,
                title=logical_id,
                source_path=f"tenant-a/{revision_id}.md",
                checksum=sha256(revision_id.encode()).hexdigest(),
                is_current=True,
                effective_from=NOW - timedelta(days=1),
                effective_to=NOW + timedelta(days=30),
            )
        )
    session.commit()
    return session


def test_weighted_rrf_deduplicates_and_tracks_contributions() -> None:
    session = session_with_revisions("rev-a", "rev-b", "rev-c")
    dense = FakeRetriever(
        (
            candidate("chunk-a", "rev-a", 0.9, "dense"),
            candidate("chunk-b", "rev-b", 0.8, "dense"),
        )
    )
    sparse = FakeRetriever(
        (
            candidate("chunk-b", "rev-b", 7.0, "sparse"),
            candidate("chunk-c", "rev-c", 5.0, "sparse"),
        )
    )
    service = HybridRetrievalService(
        session,
        dense,
        sparse,
        config=HybridRetrievalConfig(
            rrf_k=60,
            dense_candidate_limit=2,
            sparse_candidate_limit=2,
        ),
    )

    result = service.search(context(), "rollback payment API", at=NOW)

    assert [hit.chunk_id for hit in result.hits] == [
        "chunk-b",
        "chunk-a",
        "chunk-c",
    ]
    best = result.hits[0]
    assert best.retriever == "hybrid"
    assert len(best.component_scores) == 2
    assert best.component_scores[0].retriever == "dense"
    assert best.component_scores[0].rank == 2
    assert best.component_scores[1].retriever == "sparse"
    assert best.component_scores[1].rank == 1
    assert best.score == pytest.approx(1 / 62 + 1 / 61)
    assert dense.requested_limits == [2]
    assert sparse.requested_limits == [2]
    session.close()


def test_final_top_k_and_weighted_component_switching() -> None:
    session = session_with_revisions("rev-a", "rev-b")
    dense = FakeRetriever(
        (
            candidate("chunk-a", "rev-a", 0.9, "dense"),
            candidate("chunk-b", "rev-b", 0.8, "dense"),
        )
    )
    sparse = FakeRetriever((candidate("chunk-b", "rev-b", 8.0, "sparse"),))
    service = HybridRetrievalService(
        session,
        dense,
        sparse,
        config=HybridRetrievalConfig(
            rrf_k=10,
            dense_weight=2.0,
            sparse_weight=0.0,
        ),
    )

    result = service.search(
        context(),
        "rollback",
        top_k=1,
        at=NOW,
    )

    assert len(result.hits) == 1
    assert result.hits[0].chunk_id == "chunk-a"
    assert result.hits[0].score == pytest.approx(2 / 11)
    assert sparse.requested_limits == []
    session.close()


def test_hybrid_drops_revisions_that_are_no_longer_current() -> None:
    session = session_with_revisions("rev-current")
    dense = FakeRetriever(
        (
            candidate("chunk-stale", "rev-stale", 0.99, "dense"),
            candidate("chunk-current", "rev-current", 0.5, "dense"),
        )
    )
    sparse = FakeRetriever(())
    service = HybridRetrievalService(
        session,
        dense,
        sparse,
        config=HybridRetrievalConfig(sparse_weight=0.0),
    )

    result = service.search(context(), "rollback", at=NOW)

    assert [hit.revision_id for hit in result.hits] == ["rev-current"]
    session.close()


def test_invalid_rrf_configuration_is_rejected() -> None:
    with pytest.raises(ValueError, match="weight"):
        HybridRetrievalConfig(dense_weight=0, sparse_weight=0)
    with pytest.raises(ValueError, match="rrf_k"):
        HybridRetrievalConfig(rrf_k=0)


def test_hybrid_search_api() -> None:
    session = session_with_revisions("rev-a", "rev-b")
    dense = FakeRetriever(
        (candidate("chunk-a", "rev-a", 0.9, "dense"),)
    )
    sparse = FakeRetriever(
        (candidate("chunk-b", "rev-b", 6.0, "sparse"),)
    )
    service = HybridRetrievalService(session, dense, sparse)
    app.dependency_overrides[get_hybrid_retrieval_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/api/v1/retrieval/hybrid/search",
        headers={
            "X-Atlas-Tenant-Id": "tenant-a",
            "X-Atlas-User-Id": "user-1",
            "X-Atlas-Groups": "all,ops",
        },
        json={"query": "rollback", "top_k": 5},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert {hit["retriever"] for hit in payload["hits"]} == {"hybrid"}
    assert all(hit["component_scores"] for hit in payload["hits"])
    session.close()

