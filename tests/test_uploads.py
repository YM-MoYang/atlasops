from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.api.dependencies import get_job_dispatcher, get_object_store
from atlasops.db import (
    Base,
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    Tenant,
    TenantGroup,
)
from atlasops.db.session import get_session
from atlasops.ingestion import IngestionWorker
from atlasops.main import app
from atlasops.storage import LocalObjectStore


class RecordingDispatcher:
    def __init__(self) -> None:
        self.job_ids: list[str] = []

    def enqueue(self, job_id: str) -> None:
        self.job_ids.append(job_id)


@pytest.fixture
def upload_client(
    tmp_path: Path,
) -> Generator[tuple[TestClient, Engine, Path, RecordingDispatcher]]:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection: object, _connection_record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Tenant(tenant_id="tenant-acme", name="Acme Cloud"))
        session.add_all(
            [
                TenantGroup(tenant_id="tenant-acme", group_name="all"),
                TenantGroup(tenant_id="tenant-acme", group_name="ops"),
                TenantGroup(tenant_id="tenant-acme", group_name="payments"),
            ]
        )
        session.commit()

    storage_root = tmp_path / "objects"
    store = LocalObjectStore(storage_root)
    dispatcher = RecordingDispatcher()

    def override_session() -> Generator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_job_dispatcher] = lambda: dispatcher
    client = TestClient(app)
    yield client, engine, storage_root, dispatcher
    app.dependency_overrides.clear()
    engine.dispose()


def authorization_headers(groups: str = "all,ops,payments") -> dict[str, str]:
    return {
        "X-Atlas-Tenant-Id": "tenant-acme",
        "X-Atlas-User-Id": "user-1",
        "X-Atlas-Groups": groups,
    }


def upload_markdown(
    client: TestClient,
    content: bytes,
    *,
    groups: str = "all,ops,payments",
) -> tuple[int, dict[str, object]]:
    response = client.post(
        "/api/v1/documents/uploads",
        headers=authorization_headers(groups),
        data={
            "logical_document_id": "payment-runbook",
            "title": "Payment Runbook",
            "acl_groups": "all,ops",
        },
        files={
            "file": (
                "payment.md",
                content,
                "text/markdown",
            )
        },
    )
    return response.status_code, response.json()


def test_upload_parses_chunks_and_deduplicates_checksum(
    upload_client: tuple[TestClient, Engine, Path, RecordingDispatcher],
) -> None:
    client, engine, storage_root, dispatcher = upload_client
    content = b"# Payment Runbook\n\nPage the on-call SRE.\n\nRollback first."

    status, first = upload_markdown(client, content)
    duplicate_status, duplicate = upload_markdown(client, content)

    assert status == 201
    assert first["deduplicated"] is False
    assert first["chunk_count"] == 0
    assert first["status"] == "queued"
    assert first["media_type"] == "text/markdown"
    assert first["job_id"] is not None
    assert duplicate_status == 200
    assert duplicate["deduplicated"] is True
    assert duplicate["revision_id"] == first["revision_id"]
    assert duplicate["chunk_count"] == first["chunk_count"]

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(DocumentRevision)) == 1
        assert session.scalar(select(func.count()).select_from(DocumentChunk)) == 0
        job = session.scalar(select(IngestionJob))
        assert job is not None
        assert job.status.value == "queued"
    assert len(list((storage_root / "tenant-acme").rglob("*.md"))) == 1
    assert dispatcher.job_ids == [str(first["job_id"])]


def test_new_content_replaces_current_revision(
    upload_client: tuple[TestClient, Engine, Path, RecordingDispatcher],
) -> None:
    client, engine, _storage_root, dispatcher = upload_client

    first_status, first = upload_markdown(client, b"# Runbook\n\nVersion one.")
    second_status, second = upload_markdown(client, b"# Runbook\n\nVersion two.")

    assert first_status == 201
    assert second_status == 201
    assert first["revision_id"] != second["revision_id"]
    assert len(dispatcher.job_ids) == 2
    with Session(engine) as session:
        revisions = session.scalars(
            select(DocumentRevision).order_by(DocumentRevision.created_at)
        ).all()
        current = [revision for revision in revisions if revision.is_current]
        assert len(current) == 1
        assert current[0].revision_id == second["revision_id"]


def test_uploader_cannot_grant_unowned_groups(
    upload_client: tuple[TestClient, Engine, Path, RecordingDispatcher],
) -> None:
    client, _engine, _storage_root, _dispatcher = upload_client

    status, payload = upload_markdown(
        client,
        b"# Restricted\n\nOnly operations may read this.",
        groups="all,ops",
    )
    # ACL requests all+ops, which are both held. This request should succeed.
    assert status == 201
    assert payload["deduplicated"] is False

    response = client.post(
        "/api/v1/documents/uploads",
        headers=authorization_headers("all,ops"),
        data={
            "logical_document_id": "restricted-runbook",
            "title": "Restricted Runbook",
            "acl_groups": "all,payments",
        },
        files={"file": ("restricted.md", b"# Restricted\n\nSecret.", "text/markdown")},
    )
    assert response.status_code == 403


def test_worker_creates_parent_child_chunks_and_job_tracking(
    upload_client: tuple[TestClient, Engine, Path, RecordingDispatcher],
) -> None:
    client, engine, storage_root, dispatcher = upload_client
    content = b"# Payment Runbook\n\nPage the on-call SRE.\n\nRollback first."
    status, uploaded = upload_markdown(client, content)
    assert status == 201
    job_id = str(uploaded["job_id"])

    with Session(engine) as session:
        job = IngestionWorker(session, LocalObjectStore(storage_root)).process(job_id)
        assert job.status.value == "succeeded"
        assert job.attempts == 1
        chunks = session.scalars(
            select(DocumentChunk).order_by(DocumentChunk.ordinal)
        ).all()
        parent_ids = {
            chunk.chunk_id for chunk in chunks if chunk.chunk_kind == "parent"
        }
        children = [chunk for chunk in chunks if chunk.chunk_kind == "child"]
        assert len(parent_ids) == 1
        assert len(children) == 2
        assert all(child.parent_chunk_id in parent_ids for child in children)
        assert all(
            child.heading_path == ["Payment Runbook"] for child in children
        )

    response = client.get(
        f"/api/v1/ingestion-jobs/{job_id}",
        headers=authorization_headers(),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    assert response.json()["attempts"] == 1
    assert response.json()["duration_ms"] >= 0

    duplicate_status, duplicate = upload_markdown(client, content)
    assert duplicate_status == 200
    assert duplicate["deduplicated"] is True
    assert duplicate["chunk_count"] == 3
    assert duplicate["parent_count"] == 1
    assert duplicate["child_count"] == 2
    assert duplicate["status"] == "succeeded"
    assert dispatcher.job_ids == [job_id]


def test_failed_job_can_be_retried(
    upload_client: tuple[TestClient, Engine, Path, RecordingDispatcher],
) -> None:
    client, engine, storage_root, dispatcher = upload_client
    response = client.post(
        "/api/v1/documents/uploads",
        headers=authorization_headers(),
        data={
            "logical_document_id": "broken-pdf",
            "title": "Broken PDF",
            "acl_groups": "all,ops",
        },
        files={"file": ("broken.pdf", b"not a valid PDF", "application/pdf")},
    )
    assert response.status_code == 201
    job_id = response.json()["job_id"]

    with Session(engine) as session:
        job = IngestionWorker(session, LocalObjectStore(storage_root)).process(job_id)
        assert job.status.value == "failed"
        assert job.attempts == 1
        assert job.error_message is not None

    retry_response = client.post(
        f"/api/v1/ingestion-jobs/{job_id}/retry",
        headers=authorization_headers(),
    )
    assert retry_response.status_code == 200
    assert retry_response.json()["status"] == "queued"
    assert retry_response.json()["attempts"] == 1
    assert retry_response.json()["error_message"] is None
    assert retry_response.json()["duration_ms"] is None
    assert dispatcher.job_ids == [job_id, job_id]

