from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlasops.db import (
    Base,
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    IngestionStatus,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
    User,
    UserGroupMembership,
)
from atlasops.db.models import UserRole

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)


def make_sqlite_engine(database_path: Path) -> Engine:
    engine = create_engine(f"sqlite+pysqlite:///{database_path}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection: object, _connection_record: object) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def add_document_graph(session: Session, *, revision_id: str, is_current: bool) -> None:
    checksum = sha256(revision_id.encode()).hexdigest()
    if session.get(Tenant, "tenant-a") is None:
        session.add(Tenant(tenant_id="tenant-a", name="Tenant A"))
        session.add_all(
            [
                TenantGroup(tenant_id="tenant-a", group_name="all"),
                TenantGroup(tenant_id="tenant-a", group_name="ops"),
            ]
        )
        session.flush()

    if session.get(LogicalDocument, ("tenant-a", "payment-runbook")) is None:
        session.add(
            LogicalDocument(
                tenant_id="tenant-a",
                logical_document_id="payment-runbook",
            )
        )
        session.flush()

    session.add(
        DocumentRevision(
            revision_id=revision_id,
            tenant_id="tenant-a",
            logical_document_id="payment-runbook",
            title="Payment Runbook",
            source_path=f"corpus/{revision_id}.md",
            checksum=checksum,
            is_current=is_current,
            effective_from=NOW,
            effective_to=NOW + timedelta(days=30),
        )
    )
    session.flush()


@pytest.fixture
def migrated_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    database_path = tmp_path / "migrated.db"
    url = f"sqlite:///{database_path.as_posix()}"
    monkeypatch.setenv("ATLASOPS_DATABASE_URL", url)

    alembic_config = Config(str(PROJECT_ROOT / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    command.upgrade(alembic_config, "head")

    engine = make_sqlite_engine(database_path)
    yield engine
    engine.dispose()


def test_initial_migration_creates_document_schema(migrated_engine: Engine) -> None:
    tables = set(inspect(migrated_engine).get_table_names())

    assert {
        "audit_logs",
        "document_chunks",
        "document_revisions",
        "documents",
        "ingestion_jobs",
        "revision_acl_groups",
        "tenant_groups",
        "tenants",
        "user_group_memberships",
        "users",
    }.issubset(tables)


def test_document_graph_round_trip(migrated_engine: Engine) -> None:
    with Session(migrated_engine) as session:
        add_document_graph(session, revision_id="rev-1", is_current=True)
        session.add(
            User(
                tenant_id="tenant-a",
                user_id="user-1",
                display_name="Operator",
                role=UserRole.EMPLOYEE,
            )
        )
        session.add(
            UserGroupMembership(
                tenant_id="tenant-a",
                user_id="user-1",
                group_name="ops",
            )
        )
        session.add(
            RevisionAclGroup(
                tenant_id="tenant-a",
                revision_id="rev-1",
                group_name="ops",
            )
        )
        session.add(
            DocumentChunk(
                chunk_id="parent-1",
                tenant_id="tenant-a",
                revision_id="rev-1",
                ordinal=0,
                content="Parent context",
                token_count=2,
                heading_path=["Emergency", "Rollback"],
            )
        )
        session.add(
            DocumentChunk(
                chunk_id="child-1",
                tenant_id="tenant-a",
                revision_id="rev-1",
                ordinal=1,
                content="Rollback immediately.",
                token_count=2,
                heading_path=["Emergency", "Rollback"],
                parent_chunk_id="parent-1",
            )
        )
        session.add(
            IngestionJob(
                job_id="job-1",
                tenant_id="tenant-a",
                revision_id="rev-1",
                status=IngestionStatus.QUEUED,
            )
        )
        session.commit()

        chunk = session.scalar(select(DocumentChunk).where(DocumentChunk.chunk_id == "child-1"))
        job = session.get(IngestionJob, "job-1")

        assert chunk is not None
        assert chunk.parent_chunk_id == "parent-1"
        assert chunk.heading_path == ["Emergency", "Rollback"]
        assert job is not None
        assert job.status is IngestionStatus.QUEUED


def test_only_one_current_revision_is_allowed(tmp_path: Path) -> None:
    engine = make_sqlite_engine(tmp_path / "constraints.db")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        add_document_graph(session, revision_id="rev-1", is_current=True)
        session.commit()

        with pytest.raises(IntegrityError):
            add_document_graph(session, revision_id="rev-2", is_current=True)
            session.commit()
        session.rollback()

        add_document_graph(session, revision_id="rev-2", is_current=False)
        session.commit()

        current_count = len(
            session.scalars(
                select(DocumentRevision).where(DocumentRevision.is_current.is_(True))
            ).all()
        )
        assert current_count == 1

    engine.dispose()


def test_invalid_acl_group_is_rejected(tmp_path: Path) -> None:
    engine = make_sqlite_engine(tmp_path / "foreign-keys.db")
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        add_document_graph(session, revision_id="rev-1", is_current=True)
        session.add(
            RevisionAclGroup(
                tenant_id="tenant-a",
                revision_id="rev-1",
                group_name="undeclared-group",
            )
        )

        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    engine.dispose()
