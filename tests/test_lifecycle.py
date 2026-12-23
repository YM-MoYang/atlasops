from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.access import UserContext, UserRole
from atlasops.api.dependencies import get_dense_index_service, get_object_store
from atlasops.db import (
    Base,
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
)
from atlasops.db.session import get_session
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import FeatureHashEmbedder
from atlasops.ingestion import IngestionWorker
from atlasops.lifecycle import (
    DocumentAuthorizationError,
    DocumentLifecycleService,
)
from atlasops.main import app
from atlasops.storage import LocalObjectStore
from atlasops.uploads import UploadService


class RecordingDispatcher:
    def __init__(self) -> None:
        self.job_ids: list[str] = []

    def enqueue(self, job_id: str) -> None:
        self.job_ids.append(job_id)


@dataclass
class LifecycleEnvironment:
    session: Session
    client: QdrantClient
    dense: DenseIndexService
    store: LocalObjectStore
    collection: str


def _admin(groups: str = "ops") -> UserContext:
    return UserContext(
        tenant_id="tenant-a",
        user_id="admin-1",
        groups=frozenset(groups.split(",")),
        role=UserRole.TENANT_ADMIN,
    )


def _add_document_graph(
    session: Session,
    store: LocalObjectStore,
    *,
    tenant_id: str,
    logical_id: str,
    prefix: str,
) -> tuple[str, str]:
    document = LogicalDocument(
        tenant_id=tenant_id,
        logical_document_id=logical_id,
    )
    session.add(document)
    session.flush()
    revision_ids: list[str] = []
    for state, current in (("old", False), ("current", True)):
        content = f"# {logical_id}\n\n{state} policy content.".encode()
        checksum = sha256(content).hexdigest()
        stored = store.put(
            tenant_id=tenant_id,
            checksum=checksum,
            filename=f"{prefix}-{state}.md",
            content=content,
        )
        revision_id = f"rev-{prefix}-{state}"
        revision_ids.append(revision_id)
        session.add(
            DocumentRevision(
                revision_id=revision_id,
                tenant_id=tenant_id,
                logical_document_id=logical_id,
                title=f"{logical_id} {state}",
                source_path=stored.relative_path,
                checksum=checksum,
                is_current=current,
            )
        )
        session.flush()
        session.add(
            RevisionAclGroup(
                tenant_id=tenant_id,
                revision_id=revision_id,
                group_name="ops",
            )
        )
        session.add(
            DocumentChunk(
                chunk_id=f"{revision_id}:child",
                tenant_id=tenant_id,
                revision_id=revision_id,
                ordinal=0,
                content=f"{logical_id} {state} policy",
                token_count=4,
                chunk_kind="child",
                heading_path=[logical_id, state],
            )
        )
        if current:
            session.add(
                IngestionJob(
                    job_id=f"job-{prefix}",
                    tenant_id=tenant_id,
                    revision_id=revision_id,
                    status="succeeded",
                )
            )
    return revision_ids[0], revision_ids[1]


@pytest.fixture
def lifecycle_env(tmp_path: Path) -> Generator[LifecycleEnvironment]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session = Session(engine)
    for tenant_id in ("tenant-a", "tenant-b"):
        session.add(Tenant(tenant_id=tenant_id, name=tenant_id))
        session.add(TenantGroup(tenant_id=tenant_id, group_name="ops"))
    session.flush()
    store = LocalObjectStore(tmp_path / "objects")
    _add_document_graph(
        session,
        store,
        tenant_id="tenant-a",
        logical_id="payment-runbook",
        prefix="a-payment",
    )
    _add_document_graph(
        session,
        store,
        tenant_id="tenant-b",
        logical_id="payment-runbook",
        prefix="b-payment",
    )
    session.commit()
    client = QdrantClient(":memory:")
    embedder = FeatureHashEmbedder(dimension=16)
    index = QdrantDenseIndex(
        client,
        collection_name="lifecycle-test",
        vector_size=16,
    )
    dense = DenseIndexService(session, index, embedder)
    dense.index_current_revisions("tenant-a")
    dense.index_current_revisions("tenant-b")
    environment = LifecycleEnvironment(
        session=session,
        client=client,
        dense=dense,
        store=store,
        collection="lifecycle-test",
    )
    yield environment
    session.close()
    client.close()
    engine.dispose()


def test_delete_removes_tenant_rows_dense_points_and_objects(
    lifecycle_env: LifecycleEnvironment,
) -> None:
    service = DocumentLifecycleService(
        lifecycle_env.session,
        dense_index=lifecycle_env.dense,
        object_store=lifecycle_env.store,
    )

    result = service.delete_document(_admin(), "payment-runbook")

    assert result.deleted_revisions == 2
    assert result.deleted_chunks == 2
    assert result.deleted_jobs == 1
    assert result.removed_objects == 2
    session = lifecycle_env.session
    assert session.scalar(
        select(func.count())
        .select_from(DocumentRevision)
        .where(DocumentRevision.tenant_id == "tenant-a")
    ) == 0
    assert session.scalar(
        select(func.count())
        .select_from(LogicalDocument)
        .where(LogicalDocument.tenant_id == "tenant-a")
    ) == 0
    points, _ = lifecycle_env.client.scroll(
        collection_name=lifecycle_env.collection,
        limit=100,
        with_payload=True,
    )
    assert {point.payload["tenant_id"] for point in points} == {"tenant-b"}


def test_delete_requires_admin_role_and_matching_acl(
    lifecycle_env: LifecycleEnvironment,
) -> None:
    service = DocumentLifecycleService(
        lifecycle_env.session,
        dense_index=lifecycle_env.dense,
        object_store=lifecycle_env.store,
    )
    employee = UserContext(
        tenant_id="tenant-a",
        user_id="employee-1",
        groups=frozenset({"ops"}),
    )
    admin_without_acl = _admin(groups="finance")

    with pytest.raises(DocumentAuthorizationError):
        service.delete_document(employee, "payment-runbook")
    with pytest.raises(DocumentAuthorizationError):
        service.delete_document(admin_without_acl, "payment-runbook")

    assert lifecycle_env.session.get(
        LogicalDocument,
        ("tenant-a", "payment-runbook"),
    ) is not None


def test_activate_revision_switches_database_and_dense_index(
    lifecycle_env: LifecycleEnvironment,
) -> None:
    service = DocumentLifecycleService(
        lifecycle_env.session,
        dense_index=lifecycle_env.dense,
        object_store=lifecycle_env.store,
    )

    result = service.activate_revision(
        _admin(),
        "payment-runbook",
        "rev-a-payment-old",
    )

    assert result.revision_id == "rev-a-payment-old"
    assert result.previous_revision_id == "rev-a-payment-current"
    assert result.indexed_chunks == 1
    current = lifecycle_env.session.scalars(
        select(DocumentRevision).where(
            DocumentRevision.tenant_id == "tenant-a",
            DocumentRevision.logical_document_id == "payment-runbook",
            DocumentRevision.is_current.is_(True),
        )
    ).one()
    assert current.revision_id == "rev-a-payment-old"
    points, _ = lifecycle_env.client.scroll(
        collection_name=lifecycle_env.collection,
        limit=100,
        with_payload=True,
    )
    tenant_a_points = [
        point
        for point in points
        if point.payload["tenant_id"] == "tenant-a"
    ]
    assert {
        point.payload["revision_id"] for point in tenant_a_points
    } == {"rev-a-payment-old"}


def test_late_old_ingestion_job_does_not_publish_over_new_revision(
    lifecycle_env: LifecycleEnvironment,
) -> None:
    dispatcher = RecordingDispatcher()
    uploader = UploadService(
        lifecycle_env.session,
        lifecycle_env.store,
        dispatcher,
    )
    context = UserContext(
        tenant_id="tenant-a",
        user_id="employee-1",
        groups=frozenset({"ops"}),
    )
    first = uploader.upload(
        context=context,
        filename="upload.md",
        content=b"# Upload\n\nVersion one.",
        logical_document_id="upload-doc",
        title="Upload",
        acl_groups=frozenset({"ops"}),
    )
    second = uploader.upload(
        context=context,
        filename="upload.md",
        content=b"# Upload\n\nVersion two.",
        logical_document_id="upload-doc",
        title="Upload",
        acl_groups=frozenset({"ops"}),
    )
    published: list[str] = []
    worker = IngestionWorker(
        lifecycle_env.session,
        lifecycle_env.store,
        revision_publisher=lambda _session, revision: published.append(
            revision.revision_id
        ),
    )
    worker.process(str(first.job_id))
    assert published == []
    worker.process(str(second.job_id))

    assert published == [second.revision_id]
    assert first.revision_id != second.revision_id


def test_lifecycle_api_activates_then_deletes_document(
    lifecycle_env: LifecycleEnvironment,
) -> None:
    def override_session() -> Generator[Session]:
        yield lifecycle_env.session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_dense_index_service] = (
        lambda: lifecycle_env.dense
    )
    app.dependency_overrides[get_object_store] = (
        lambda: lifecycle_env.store
    )
    headers = {
        "X-Atlas-Tenant-Id": "tenant-a",
        "X-Atlas-User-Id": "admin-1",
        "X-Atlas-Groups": "ops",
        "X-Atlas-Role": "tenant_admin",
    }
    client = TestClient(app)
    try:
        activated = client.post(
            "/api/v1/documents/payment-runbook/revisions/"
            "rev-a-payment-old/activate",
            headers=headers,
        )
        deleted = client.delete(
            "/api/v1/documents/payment-runbook",
            headers=headers,
        )
    finally:
        app.dependency_overrides.clear()

    assert activated.status_code == 200
    assert activated.json()["revision_id"] == "rev-a-payment-old"
    assert deleted.status_code == 200
    assert deleted.json()["deleted_revisions"] == 2
