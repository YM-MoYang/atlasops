from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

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


def sqlite_session() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine), engine


def add_revision(
    session: Session,
    *,
    revision_id: str,
    content: str,
    is_current: bool = True,
) -> None:
    if session.get(Tenant, "tenant-a") is None:
        session.add(Tenant(tenant_id="tenant-a", name="Tenant A"))
        session.add_all(
            [
                TenantGroup(tenant_id="tenant-a", group_name="all"),
                TenantGroup(tenant_id="tenant-a", group_name="ops"),
            ]
        )
        session.add(
            LogicalDocument(
                tenant_id="tenant-a",
                logical_document_id="payment-runbook",
            )
        )
        session.flush()

    revision = DocumentRevision(
        revision_id=revision_id,
        tenant_id="tenant-a",
        logical_document_id="payment-runbook",
        title="Payment Runbook",
        source_path=f"tenant-a/{revision_id}.md",
        checksum=(revision_id.encode().hex() + "0" * 64)[:64],
        is_current=is_current,
        effective_from=datetime(2026, 12, 21, tzinfo=UTC),
    )
    session.add(revision)
    session.flush()
    session.add(
        RevisionAclGroup(
            tenant_id="tenant-a",
            revision_id=revision_id,
            group_name="ops",
        )
    )
    parent_id = f"{revision_id}:0"
    session.add(
        DocumentChunk(
            chunk_id=parent_id,
            tenant_id="tenant-a",
            revision_id=revision_id,
            ordinal=0,
            content=content,
            token_count=8,
            chunk_kind="parent",
            heading_path=["Runbook"],
        )
    )
    session.flush()
    session.add_all(
        [
            DocumentChunk(
                chunk_id=f"{revision_id}:1",
                tenant_id="tenant-a",
                revision_id=revision_id,
                ordinal=1,
                content=content,
                token_count=4,
                chunk_kind="child",
                page_start=2,
                page_end=2,
                heading_path=["Runbook"],
                parent_chunk_id=parent_id,
            ),
            DocumentChunk(
                chunk_id=f"{revision_id}:2",
                tenant_id="tenant-a",
                revision_id=revision_id,
                ordinal=2,
                content="Notify the incident commander.",
                token_count=4,
                chunk_kind="child",
                page_start=2,
                page_end=3,
                heading_path=["Runbook", "Escalation"],
                parent_chunk_id=parent_id,
            ),
        ]
    )
    session.commit()


@pytest.fixture
def dense_fixture() -> tuple[
    Session,
    object,
    QdrantClient,
    QdrantDenseIndex,
    DenseIndexService,
]:
    session, engine = sqlite_session()
    client = QdrantClient(":memory:")
    embedder = FeatureHashEmbedder(dimension=64)
    index = QdrantDenseIndex(
        client,
        collection_name="atlasops_dense",
        vector_size=embedder.dimension,
    )
    service = DenseIndexService(session, index, embedder, batch_size=1)
    yield session, engine, client, index, service
    session.close()
    client.close()
    engine.dispose()


def test_indexes_only_child_chunks_in_batches(
    dense_fixture: tuple[
        Session,
        object,
        QdrantClient,
        QdrantDenseIndex,
        DenseIndexService,
    ],
) -> None:
    session, _engine, client, _index, service = dense_fixture
    add_revision(
        session,
        revision_id="revision-1",
        content="Rollback the previous production release.",
    )

    result = service.index_revision("tenant-a", "revision-1")

    assert result.indexed_chunks == 2
    assert result.batches == 2
    assert client.count("atlasops_dense").count == 2
    points, _offset = client.scroll(
        "atlasops_dense",
        limit=10,
        with_payload=True,
    )
    assert {point.payload["chunk_kind"] for point in points} == {"child"}
    assert {point.payload["revision_id"] for point in points} == {"revision-1"}
    assert all(point.payload["acl_groups"] == ["ops"] for point in points)
    assert all(point.payload["tenant_id"] == "tenant-a" for point in points)
    assert all(point.payload["parent_chunk_id"] for point in points)


def test_reindexing_removes_previous_revision_points(
    dense_fixture: tuple[
        Session,
        object,
        QdrantClient,
        QdrantDenseIndex,
        DenseIndexService,
    ],
) -> None:
    session, _engine, client, _index, service = dense_fixture
    add_revision(
        session,
        revision_id="revision-1",
        content="Old rollback instructions.",
    )
    service.index_revision("tenant-a", "revision-1")
    old = session.get(DocumentRevision, "revision-1")
    assert old is not None
    old.is_current = False
    session.commit()
    add_revision(
        session,
        revision_id="revision-2",
        content="Current rollback instructions.",
    )

    service.index_revision("tenant-a", "revision-2")

    points, _offset = client.scroll(
        "atlasops_dense",
        limit=10,
        with_payload=True,
    )
    assert len(points) == 2
    assert {point.payload["revision_id"] for point in points} == {"revision-2"}
    assert {point.payload["is_current"] for point in points} == {True}


def test_revision_and_document_deletion_remove_index_points(
    dense_fixture: tuple[
        Session,
        object,
        QdrantClient,
        QdrantDenseIndex,
        DenseIndexService,
    ],
) -> None:
    session, _engine, client, _index, service = dense_fixture
    add_revision(
        session,
        revision_id="revision-1",
        content="Rollback the previous production release.",
    )
    service.index_revision("tenant-a", "revision-1")

    service.delete_revision("tenant-a", "revision-1")
    assert client.count("atlasops_dense").count == 0

    service.index_revision("tenant-a", "revision-1")
    service.delete_document("tenant-a", "payment-runbook")
    assert client.count("atlasops_dense").count == 0


def test_non_current_revision_cannot_be_indexed(
    dense_fixture: tuple[
        Session,
        object,
        QdrantClient,
        QdrantDenseIndex,
        DenseIndexService,
    ],
) -> None:
    session, _engine, _client, _index, service = dense_fixture
    add_revision(
        session,
        revision_id="revision-1",
        content="Historical runbook.",
        is_current=False,
    )

    with pytest.raises(ValueError, match="only the current revision"):
        service.index_revision("tenant-a", "revision-1")


def test_indexes_one_hundred_current_documents(
    dense_fixture: tuple[
        Session,
        object,
        QdrantClient,
        QdrantDenseIndex,
        DenseIndexService,
    ],
) -> None:
    session, _engine, client, _index, service = dense_fixture
    session.add(Tenant(tenant_id="tenant-a", name="Tenant A"))
    session.add(TenantGroup(tenant_id="tenant-a", group_name="ops"))
    session.flush()

    revision_ids: list[str] = []
    for index in range(100):
        logical_id = f"runbook-{index:03d}"
        revision_id = f"revision-{index:03d}"
        revision_ids.append(revision_id)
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
                title=f"Runbook {index}",
                source_path=f"tenant-a/{revision_id}.md",
                checksum=sha256(revision_id.encode()).hexdigest(),
                is_current=True,
                effective_from=datetime(2026, 12, 21, tzinfo=UTC),
            )
        )
        session.flush()
        session.add(
            RevisionAclGroup(
                tenant_id="tenant-a",
                revision_id=revision_id,
                group_name="ops",
            )
        )
        session.add(
            DocumentChunk(
                chunk_id=f"{revision_id}:child",
                tenant_id="tenant-a",
                revision_id=revision_id,
                ordinal=1,
                content=f"Rollback procedure for payment service {index}.",
                token_count=6,
                chunk_kind="child",
                heading_path=["Runbook"],
            )
        )
    session.commit()

    results = service.index_current_revisions("tenant-a")

    assert len(results) == 100
    assert sum(result.indexed_chunks for result in results) == 100
    assert client.count("atlasops_dense").count == 100
    points, _offset = client.scroll(
        "atlasops_dense",
        limit=200,
        with_payload=True,
    )
    assert len(points) == 100
    assert all(point.payload["chunk_kind"] == "child" for point in points)
    assert all(point.payload["tenant_id"] == "tenant-a" for point in points)

