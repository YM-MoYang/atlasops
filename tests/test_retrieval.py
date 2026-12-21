from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.access import UserContext
from atlasops.api.dependencies import get_retrieval_service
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

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def add_document(
    session: Session,
    *,
    tenant_id: str,
    logical_id: str,
    revision_id: str,
    text: str,
    acl_groups: tuple[str, ...],
    effective_from: datetime = NOW - timedelta(days=1),
    effective_to: datetime | None = NOW + timedelta(days=30),
) -> None:
    session.add(
        LogicalDocument(
            tenant_id=tenant_id,
            logical_document_id=logical_id,
        )
    )
    session.flush()
    session.add(
        DocumentRevision(
            revision_id=revision_id,
            tenant_id=tenant_id,
            logical_document_id=logical_id,
            title=logical_id,
            source_path=f"{tenant_id}/{revision_id}.md",
            checksum=sha256(revision_id.encode()).hexdigest(),
            is_current=True,
            effective_from=effective_from,
            effective_to=effective_to,
        )
    )
    session.flush()
    session.add_all(
        RevisionAclGroup(
            tenant_id=tenant_id,
            revision_id=revision_id,
            group_name=group_name,
        )
        for group_name in acl_groups
    )
    parent_id = f"{revision_id}:parent"
    session.add(
        DocumentChunk(
            chunk_id=parent_id,
            tenant_id=tenant_id,
            revision_id=revision_id,
            ordinal=0,
            content=f"{text}\n\nNotify the incident commander.",
            token_count=10,
            chunk_kind="parent",
            page_start=2,
            page_end=3,
            heading_path=["Payment Runbook"],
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
            token_count=7,
            chunk_kind="child",
            page_start=2,
            page_end=2,
            heading_path=["Payment Runbook"],
            parent_chunk_id=parent_id,
        )
    )
    session.commit()


@pytest.fixture
def retrieval_environment() -> Generator[
    tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ]
]:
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

    client = QdrantClient(":memory:")
    embedder = FeatureHashEmbedder(dimension=128)
    qdrant_index = QdrantDenseIndex(
        client,
        collection_name="atlasops_dense",
        vector_size=embedder.dimension,
    )
    index_service = DenseIndexService(session, qdrant_index, embedder)
    retrieval_service = DenseRetrievalService(
        session,
        qdrant_index,
        embedder,
        min_score=0.25,
    )
    yield session, index_service, retrieval_service
    session.close()
    client.close()
    engine.dispose()


def context(
    tenant_id: str = "tenant-a",
    groups: frozenset[str] = frozenset({"all", "ops"}),
) -> UserContext:
    return UserContext(
        tenant_id=tenant_id,
        user_id="user-1",
        groups=groups,
    )


def test_retrieval_returns_only_same_tenant_and_expands_parent(
    retrieval_environment: tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ],
) -> None:
    session, index_service, retrieval = retrieval_environment
    text = "Rollback payment API after 502 errors."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-a",
        text=text,
        acl_groups=("ops",),
    )
    add_document(
        session,
        tenant_id="tenant-b",
        logical_id="payment-runbook",
        revision_id="rev-b",
        text=text,
        acl_groups=("ops",),
    )
    index_service.index_revision("tenant-a", "rev-a")
    index_service.index_revision("tenant-b", "rev-b")

    result = retrieval.search(context(), text, top_k=5, at=NOW)

    assert result.status == "ok"
    assert len(result.hits) == 1
    hit = result.hits[0]
    assert hit.revision_id == "rev-a"
    assert hit.parent_text is not None
    assert "Notify the incident commander." in hit.parent_text
    assert hit.page_start == 2
    assert hit.heading_path == ("Payment Runbook",)


def test_retrieval_denies_missing_acl_group_without_leak(
    retrieval_environment: tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ],
) -> None:
    session, index_service, retrieval = retrieval_environment
    forbidden_text = "Confidential finance chargeback fee assessment."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="finance-policy",
        revision_id="rev-finance",
        text=forbidden_text,
        acl_groups=("finance",),
    )
    index_service.index_revision("tenant-a", "rev-finance")

    result = retrieval.search(
        context(groups=frozenset({"all", "ops"})),
        forbidden_text,
        at=NOW,
    )

    assert result.status == "no_evidence"
    assert result.hits == ()
    assert all(hit.revision_id != "rev-finance" for hit in result.hits)


def test_expired_document_is_excluded_before_retrieval(
    retrieval_environment: tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ],
) -> None:
    session, index_service, retrieval = retrieval_environment
    text = "Legacy token rotation guidance."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="legacy-token-policy",
        revision_id="rev-expired",
        text=text,
        acl_groups=("all",),
        effective_from=NOW - timedelta(days=30),
        effective_to=NOW - timedelta(days=1),
    )
    index_service.index_revision("tenant-a", "rev-expired")

    result = retrieval.search(
        context(groups=frozenset({"all"})),
        text,
        at=NOW,
    )

    assert result.status == "no_evidence"
    assert result.hits == ()


def test_unrelated_question_returns_no_evidence(
    retrieval_environment: tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ],
) -> None:
    session, index_service, retrieval = retrieval_environment
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-a",
        text="Rollback payment API after 502 errors.",
        acl_groups=("ops",),
    )
    index_service.index_revision("tenant-a", "rev-a")

    result = retrieval.search(
        context(),
        "martian orbital weather forecast",
        at=NOW,
    )

    assert result.status == "no_evidence"
    assert result.hits == ()


def test_retrieval_api_returns_grounded_hit(
    retrieval_environment: tuple[
        Session,
        DenseIndexService,
        DenseRetrievalService,
    ],
) -> None:
    session, index_service, retrieval = retrieval_environment
    text = "Rollback payment API after 502 errors."
    add_document(
        session,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        revision_id="rev-a",
        text=text,
        acl_groups=("ops",),
    )
    index_service.index_revision("tenant-a", "rev-a")
    app.dependency_overrides[get_retrieval_service] = lambda: retrieval
    client = TestClient(app)

    response = client.post(
        "/api/v1/retrieval/search",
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
    assert len(payload["hits"]) == 1
    assert payload["hits"][0]["revision_id"] == "rev-a"
    assert payload["hits"][0]["parent_text"] is not None

