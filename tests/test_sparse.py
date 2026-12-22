from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.access import UserContext
from atlasops.api.dependencies import get_sparse_retrieval_service
from atlasops.db import (
    Base,
    DocumentChunk,
    DocumentRevision,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
)
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import FeatureHashEmbedder
from atlasops.main import app
from atlasops.retrieval import DenseRetrievalService
from atlasops.sparse import (
    BM25SparseIndex,
    SparseIndexService,
    SparseRetrievalService,
    tokenize_for_bm25,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def make_database() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    session.add_all(
        [
            Tenant(tenant_id="tenant-a", name="Tenant A"),
            Tenant(tenant_id="tenant-b", name="Tenant B"),
        ]
    )
    session.add_all(
        [
            TenantGroup(tenant_id="tenant-a", group_name="all"),
            TenantGroup(tenant_id="tenant-a", group_name="ops"),
            TenantGroup(tenant_id="tenant-a", group_name="finance"),
            TenantGroup(tenant_id="tenant-b", group_name="all"),
            TenantGroup(tenant_id="tenant-b", group_name="ops"),
        ]
    )
    session.commit()
    return session, engine


def add_document(
    session: Session,
    *,
    tenant_id: str,
    logical_id: str,
    revision_id: str,
    text: str,
    groups: tuple[str, ...] = ("ops",),
    is_current: bool = True,
    effective_from: datetime = NOW - timedelta(days=1),
    effective_to: datetime | None = NOW + timedelta(days=30),
) -> None:
    logical = session.get(LogicalDocument, (tenant_id, logical_id))
    if logical is None:
        logical = LogicalDocument(
            tenant_id=tenant_id,
            logical_document_id=logical_id,
        )
        session.add(logical)
        session.flush()
    session.add(
        DocumentRevision(
            revision_id=revision_id,
            tenant_id=tenant_id,
            logical_document_id=logical_id,
            title=logical_id,
            source_path=f"{tenant_id}/{revision_id}.md",
            checksum=sha256(revision_id.encode()).hexdigest(),
            is_current=is_current,
            effective_from=effective_from,
            effective_to=effective_to,
        )
    )
    session.flush()
    session.add_all(
        RevisionAclGroup(
            tenant_id=tenant_id,
            revision_id=revision_id,
            group_name=group,
        )
        for group in groups
    )
    parent_id = f"{revision_id}:parent"
    session.add(
        DocumentChunk(
            chunk_id=parent_id,
            tenant_id=tenant_id,
            revision_id=revision_id,
            ordinal=0,
            content=f"{text} Notify the incident commander.",
            token_count=10,
            chunk_kind="parent",
            heading_path=["Runbook"],
        )
    )
    session.flush()
    session.add(
        DocumentChunk(
            chunk_id=f"{revision_id}:child",
            tenant_id=tenant_id,
            revision_id=revision_id,
            ordinal=1,
            content=text,
            token_count=8,
            chunk_kind="child",
            page_start=1,
            page_end=1,
            heading_path=["Runbook"],
            parent_chunk_id=parent_id,
        )
    )
    session.commit()


def context(
    tenant_id: str = "tenant-a",
    groups: frozenset[str] = frozenset({"all", "ops"}),
) -> UserContext:
    return UserContext(
        tenant_id=tenant_id,
        user_id="user-1",
        groups=groups,
    )


def test_bm25_ranks_exact_terms_and_preserves_parent() -> None:
    session, _engine = make_database()
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-payment",
        text="Rollback payment API after 502 errors.",
    )
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="fee-policy",
        revision_id="rev-fee",
        text="Domestic payment fee policy.",
    )
    index = BM25SparseIndex()
    index_service = SparseIndexService(session, index)
    index_service.index_current_revisions("tenant-a")
    retrieval = SparseRetrievalService(index)

    result = retrieval.search(
        context(),
        "rollback payment API 502",
        top_k=5,
        at=NOW,
    )

    assert result.status == "ok"
    assert result.hits[0].revision_id == "rev-payment"
    assert result.hits[0].retriever == "sparse"
    assert result.hits[0].score > result.hits[1].score
    assert result.hits[0].parent_text is not None
    session.close()


def test_dense_and_sparse_run_independently_with_unified_candidates() -> None:
    session, _engine = make_database()
    text = "Rollback payment API after 502 errors."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-payment",
        text=text,
    )
    sparse_index = BM25SparseIndex()
    SparseIndexService(session, sparse_index).index_current_revisions("tenant-a")
    sparse = SparseRetrievalService(sparse_index)
    embedder = FeatureHashEmbedder(dimension=64)
    client = QdrantClient(":memory:")
    dense_index = QdrantDenseIndex(
        client,
        collection_name="test_dense",
        vector_size=embedder.dimension,
    )
    DenseIndexService(session, dense_index, embedder).index_current_revisions(
        "tenant-a"
    )
    dense = DenseRetrievalService(session, dense_index, embedder, min_score=0.25)

    dense_result = dense.search(context(), text, top_k=5, at=NOW)
    sparse_result = sparse.search(context(), text, top_k=5, at=NOW)

    assert dense_result.status == "ok"
    assert sparse_result.status == "ok"
    assert dense_result.hits[0].retriever == "dense"
    assert sparse_result.hits[0].retriever == "sparse"
    assert type(dense_result.hits[0]) is type(sparse_result.hits[0])
    session.close()
    client.close()


def test_sparse_filters_tenant_acl_and_expired_documents_before_scoring() -> None:
    session, _engine = make_database()
    forbidden = "Confidential finance chargeback policy."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="finance-policy",
        revision_id="rev-finance",
        text=forbidden,
        groups=("finance",),
    )
    add_document(
        session,
        tenant_id="tenant-b",
        logical_id="other-tenant",
        revision_id="rev-other",
        text=forbidden,
        groups=("ops",),
    )
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="expired-policy",
        revision_id="rev-expired",
        text=forbidden,
        groups=("ops",),
        effective_from=NOW - timedelta(days=30),
        effective_to=NOW - timedelta(days=1),
    )
    index = BM25SparseIndex()
    index_service = SparseIndexService(session, index)
    index_service.index_current_revisions("tenant-a")
    index_service.index_current_revisions("tenant-b")
    retrieval = SparseRetrievalService(index)

    result = retrieval.search(context(), forbidden, top_k=5, at=NOW)

    assert result.status == "no_evidence"
    assert result.hits == ()
    session.close()


def test_sparse_replaces_old_revision() -> None:
    session, _engine = make_database()
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="token-policy",
        revision_id="rev-old",
        text="Old token rotation interval.",
        is_current=True,
    )
    index = BM25SparseIndex()
    index_service = SparseIndexService(session, index)
    index_service.index_current_revisions("tenant-a")
    old_revision = session.get(DocumentRevision, "rev-old")
    assert old_revision is not None
    old_revision.is_current = False
    session.commit()
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="token-policy",
        revision_id="rev-current",
        text="Current token rotation interval.",
        is_current=True,
    )
    index_service.index_current_revisions("tenant-a")
    retrieval = SparseRetrievalService(index)

    result = retrieval.search(
        context(),
        "token rotation interval",
        at=NOW,
    )

    assert {hit.revision_id for hit in result.hits} == {"rev-current"}
    session.close()


def test_sparse_retrieval_api() -> None:
    session, _engine = make_database()
    text = "Rollback payment API after 502 errors."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-payment",
        text=text,
    )
    index = BM25SparseIndex()
    SparseIndexService(session, index).index_current_revisions("tenant-a")
    service = SparseRetrievalService(index)
    app.dependency_overrides[get_sparse_retrieval_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/api/v1/retrieval/sparse/search",
        headers={
            "X-Atlas-Tenant-Id": "tenant-a",
            "X-Atlas-User-Id": "user-1",
            "X-Atlas-Groups": "all,ops",
        },
        json={"query": text, "top_k": 5},
    )

    app.dependency_overrides.clear()
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["hits"][0]["revision_id"] == "rev-payment"
    assert payload["hits"][0]["retriever"] == "sparse"
    session.close()


def test_tokenizer_preserves_codes_and_chinese_bigrams() -> None:
    tokens = tokenize_for_bm25("Payment API 502 故障回滚")

    assert "payment" in tokens
    assert "502" in tokens
    assert "故障" in tokens
    assert "回滚" in tokens

