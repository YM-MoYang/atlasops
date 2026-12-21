from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.api.uploads import get_object_store
from atlasops.db import (
    Base,
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    Tenant,
    TenantGroup,
)
from atlasops.db.session import get_session
from atlasops.main import app
from atlasops.storage import LocalObjectStore


@pytest.fixture
def upload_client(tmp_path: Path) -> Generator[tuple[TestClient, Engine, Path]]:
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

    def override_session() -> Generator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_object_store] = lambda: store
    client = TestClient(app)
    yield client, engine, storage_root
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
    upload_client: tuple[TestClient, Engine, Path],
) -> None:
    client, engine, storage_root = upload_client
    content = b"# Payment Runbook\n\nPage the on-call SRE.\n\nRollback first."

    status, first = upload_markdown(client, content)
    duplicate_status, duplicate = upload_markdown(client, content)

    assert status == 201
    assert first["deduplicated"] is False
    assert first["chunk_count"] == 2
    assert first["media_type"] == "text/markdown"
    assert duplicate_status == 200
    assert duplicate["deduplicated"] is True
    assert duplicate["revision_id"] == first["revision_id"]
    assert duplicate["chunk_count"] == first["chunk_count"]

    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(DocumentRevision)) == 1
        assert session.scalar(select(func.count()).select_from(DocumentChunk)) == 2
        assert session.scalar(select(func.count()).select_from(IngestionJob)) == 1
    assert len(list((storage_root / "tenant-acme").rglob("*.md"))) == 1


def test_new_content_replaces_current_revision(
    upload_client: tuple[TestClient, Engine, Path],
) -> None:
    client, engine, _storage_root = upload_client

    first_status, first = upload_markdown(client, b"# Runbook\n\nVersion one.")
    second_status, second = upload_markdown(client, b"# Runbook\n\nVersion two.")

    assert first_status == 201
    assert second_status == 201
    assert first["revision_id"] != second["revision_id"]
    with Session(engine) as session:
        revisions = session.scalars(
            select(DocumentRevision).order_by(DocumentRevision.created_at)
        ).all()
        current = [revision for revision in revisions if revision.is_current]
        assert len(current) == 1
        assert current[0].revision_id == second["revision_id"]


def test_uploader_cannot_grant_unowned_groups(
    upload_client: tuple[TestClient, Engine, Path],
) -> None:
    client, _engine, _storage_root = upload_client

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

