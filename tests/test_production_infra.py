from __future__ import annotations

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from atlasops.access import UserContext, UserRole
from atlasops.api.auth import AuthError, issue_bearer_token, verify_bearer_token
from atlasops.api.dependencies import get_dense_index_service
from atlasops.audit import AuditAuthorizationError, list_audit_events, record_audit_event
from atlasops.db.models import (
    Base,
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    IngestionStatus,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
)
from atlasops.db.session import get_session
from atlasops.dense_index import DenseIndexService, QdrantDenseIndex
from atlasops.embedding import FeatureHashEmbedder
from atlasops.main import app
from atlasops.metrics import METRICS
from atlasops.rate_limit import DEFAULT_RATE_LIMITER, SlidingWindowRateLimiter
from atlasops.reconciliation import reconcile_tenant_index
from atlasops.sparse_cache import (
    SPARSE_CACHE,
    get_cached_sparse_service,
    invalidate_sparse_cache,
)
from atlasops.storage import LocalObjectStore
from atlasops.worker import process_next_queued_job, recover_stale_running_jobs

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_memory_db() -> Session:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return Session(engine)


def _seed_tenant_doc(
    session: Session,
    *,
    tenant_id: str = "tenant-a",
    logical_id: str = "doc-1",
    revision_id: str = "rev-1",
    content: str = "Production backups are retained for 35 days.",
    is_current: bool = True,
) -> DocumentRevision:
    if session.get(Tenant, tenant_id) is None:
        session.add(Tenant(tenant_id=tenant_id, name=tenant_id))
        session.add(TenantGroup(tenant_id=tenant_id, group_name="ops"))
        session.flush()
    if session.get(LogicalDocument, (tenant_id, logical_id)) is None:
        session.add(LogicalDocument(tenant_id=tenant_id, logical_document_id=logical_id))
        session.flush()
    rev = DocumentRevision(
        revision_id=revision_id,
        tenant_id=tenant_id,
        logical_document_id=logical_id,
        title=logical_id,
        source_path=f"{revision_id}.md",
        checksum=sha256(f"{revision_id}:{content}".encode()).hexdigest(),
        is_current=is_current,
    )
    session.add(rev)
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
            chunk_id=f"{revision_id}:child:0",
            tenant_id=tenant_id,
            revision_id=revision_id,
            ordinal=0,
            content=content,
            token_count=8,
            chunk_kind="child",
            heading_path=["Policy"],
        )
    )
    session.commit()
    return rev


def test_jwt_issue_verify_and_strict_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = UserContext(
        tenant_id="tenant-a",
        user_id="admin-1",
        groups=frozenset({"all", "ops"}),
        role=UserRole.TENANT_ADMIN,
    )
    token = issue_bearer_token(
        admin,
        secret="top-secret-key",
        issuer="atlasops",
        expires_in_seconds=600,
        now=1_700_000_000,
    )
    verified = verify_bearer_token(
        token,
        secret="top-secret-key",
        expected_issuer="atlasops",
        now=1_700_000_100,
    )
    assert verified == admin

    with pytest.raises(AuthError, match="signature"):
        verify_bearer_token(token, secret="wrong-secret", now=1_700_000_100)
    with pytest.raises(AuthError, match="expired"):
        verify_bearer_token(token, secret="top-secret-key", now=1_700_001_000)
    with pytest.raises(AuthError, match="issuer"):
        verify_bearer_token(
            token,
            secret="top-secret-key",
            expected_issuer="other",
            now=1_700_000_100,
        )

    session = _make_memory_db()
    monkeypatch.setenv("ATLASOPS_AUTH_MODE", "jwt")
    monkeypatch.setenv("ATLASOPS_JWT_SECRET", "top-secret-key")
    monkeypatch.setenv("ATLASOPS_JWT_ISSUER", "atlasops")
    app.dependency_overrides[get_session] = lambda: session
    client = TestClient(app)
    try:
        unauth = client.get(
            "/api/v1/admin/audit-events",
            headers={
                "X-Atlas-Tenant-Id": "tenant-a",
                "X-Atlas-User-Id": "admin-1",
                "X-Atlas-Role": "tenant_admin",
            },
        )
        assert unauth.status_code == 401

        live_token = issue_bearer_token(
            admin,
            secret="top-secret-key",
            issuer="atlasops",
        )
        ok = client.get(
            "/api/v1/admin/audit-events",
            headers={"Authorization": f"Bearer {live_token}"},
        )
        assert ok.status_code == 200
        assert ok.json() == []
    finally:
        app.dependency_overrides.clear()
        session.close()


def test_sliding_window_rate_limiter_enforces_limit_and_recovers() -> None:
    limiter = SlidingWindowRateLimiter(window_seconds=60.0)
    assert limiter.check("u1", limit=2, now=100.0).allowed is True
    assert limiter.check("u1", limit=2, now=110.0).allowed is True
    blocked = limiter.check("u1", limit=2, now=120.0)
    assert blocked.allowed is False
    assert blocked.retry_after_seconds == 40
    assert limiter.check("u1", limit=2, now=161.0).allowed is True
    DEFAULT_RATE_LIMITER.reset()


def test_audit_log_enforces_admin_role_and_tenant_isolation() -> None:
    session = _make_memory_db()
    admin_a = UserContext(
        tenant_id="tenant-a",
        user_id="admin-a",
        groups=frozenset({"ops"}),
        role=UserRole.TENANT_ADMIN,
    )
    emp_a = UserContext(
        tenant_id="tenant-a",
        user_id="emp-a",
        groups=frozenset({"ops"}),
        role=UserRole.EMPLOYEE,
    )
    admin_b = UserContext(
        tenant_id="tenant-b",
        user_id="admin-b",
        groups=frozenset({"ops"}),
        role=UserRole.TENANT_ADMIN,
    )
    try:
        record_audit_event(
            session,
            admin_a,
            action="document_delete",
            resource_type="document",
            resource_id="doc-1",
            outcome="allowed",
        )
        record_audit_event(
            session,
            admin_b,
            action="document_delete",
            resource_type="document",
            resource_id="doc-2",
            outcome="allowed",
        )
        with pytest.raises(AuditAuthorizationError):
            list_audit_events(session, emp_a)

        rows_a = list_audit_events(session, admin_a)
        assert len(rows_a) == 1
        assert rows_a[0].tenant_id == "tenant-a"
        assert rows_a[0].resource_id == "doc-1"
    finally:
        session.close()


def test_bm25_sparse_cache_hits_and_refreshes_on_corpus_change() -> None:
    session = _make_memory_db()
    invalidate_sparse_cache()
    METRICS.reset()
    try:
        _seed_tenant_doc(session, revision_id="rev-1", content="Backup retention 35 days.")
        svc_1 = get_cached_sparse_service(session)
        svc_2 = get_cached_sparse_service(session)
        assert svc_1.index is svc_2.index
        assert METRICS.get_counter("atlasops_sparse_cache_events_total", event="miss") == 1
        assert METRICS.get_counter("atlasops_sparse_cache_events_total", event="hit") == 1

        _seed_tenant_doc(
            session,
            logical_id="doc-2",
            revision_id="rev-2",
            content="Token rotation 30 days.",
        )
        svc_3 = get_cached_sparse_service(session)
        assert svc_3.index is not svc_1.index
        assert METRICS.get_counter("atlasops_sparse_cache_events_total", event="miss") == 2
    finally:
        SPARSE_CACHE.invalidate()
        session.close()


def test_reconciler_detects_and_repairs_missing_and_stale_qdrant_points() -> None:
    session = _make_memory_db()
    client = QdrantClient(":memory:")
    embedder = FeatureHashEmbedder(dimension=64)
    qdrant_index = QdrantDenseIndex(client, collection_name="test_reconcile", vector_size=64)
    dense_service = DenseIndexService(session, qdrant_index, embedder)
    try:
        old_rev = _seed_tenant_doc(
            session,
            logical_id="doc-old",
            revision_id="rev-old",
            content="Old obsolete policy.",
            is_current=True,
        )
        dense_service.index_revision("tenant-a", old_rev.revision_id)
        old_rev.is_current = False
        session.commit()

        _seed_tenant_doc(
            session,
            logical_id="doc-new",
            revision_id="rev-new",
            content="Current active policy.",
            is_current=True,
        )
        # Do NOT index rev-new yet: Qdrant now has stale rev-old and is missing rev-new.
        check = reconcile_tenant_index(
            session,
            dense_service,
            tenant_id="tenant-a",
            repair=False,
        )
        assert check.drift_detected is True
        assert check.stale_revisions == ("rev-old",)
        assert check.missing_revisions == ("rev-new",)

        app.dependency_overrides[get_session] = lambda: session
        app.dependency_overrides[get_dense_index_service] = lambda: dense_service
        api_client = TestClient(app)
        try:
            resp = api_client.post(
                "/api/v1/admin/reconcile",
                headers={
                    "X-Atlas-Tenant-Id": "tenant-a",
                    "X-Atlas-User-Id": "admin-1",
                    "X-Atlas-Role": "tenant_admin",
                },
                json={"repair": True},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["deleted_stale_revisions"] == 1
            assert body["reindexed_revisions"] == 1
        finally:
            app.dependency_overrides.clear()

        after = reconcile_tenant_index(
            session,
            dense_service,
            tenant_id="tenant-a",
            repair=False,
        )
        assert after.drift_detected is False
        assert after.missing_revisions == ()
        assert after.stale_revisions == ()
    finally:
        client.close()
        session.close()


def test_persistent_worker_recovers_stale_job_and_processes_queue(tmp_path: Path) -> None:
    session = _make_memory_db()
    store = LocalObjectStore(tmp_path / "storage")
    try:
        raw = b"# Policy\n\nProduction backups are encrypted with AES-256.\n"
        stored = store.put(
            tenant_id="tenant-a",
            checksum=sha256(raw).hexdigest(),
            filename="policy.md",
            content=raw,
        )
        session.add(Tenant(tenant_id="tenant-a", name="Tenant A"))
        session.add(TenantGroup(tenant_id="tenant-a", group_name="ops"))
        session.add(LogicalDocument(tenant_id="tenant-a", logical_document_id="doc-w"))
        session.flush()
        session.add(
            DocumentRevision(
                revision_id="rev-w",
                tenant_id="tenant-a",
                logical_document_id="doc-w",
                title="Policy",
                source_path=stored.relative_path,
                checksum=sha256(raw).hexdigest(),
                is_current=True,
            )
        )
        session.flush()
        session.add(
            IngestionJob(
                job_id="job-stale",
                tenant_id="tenant-a",
                revision_id="rev-w",
                status=IngestionStatus.RUNNING,
                attempts=1,
                started_at=datetime.now(UTC) - timedelta(minutes=15),
            )
        )
        session.commit()

        recovered = recover_stale_running_jobs(session, stale_after_seconds=300)
        assert recovered == 1

        processed = process_next_queued_job(session, store)
        assert processed is not None
        assert processed.job_id == "job-stale"
        assert processed.status is IngestionStatus.SUCCEEDED
        assert processed.attempts == 2
        assert process_next_queued_job(session, store) is None
    finally:
        session.close()


def test_readyz_metrics_and_container_manifests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "ready.db"
    monkeypatch.setenv("ATLASOPS_DATABASE_URL", f"sqlite+pysqlite:///{db_file.as_posix()}")
    monkeypatch.delenv("ATLASOPS_QDRANT_URL", raising=False)
    monkeypatch.setenv("ATLASOPS_QDRANT_PATH", str(tmp_path / "qdrant"))
    from atlasops.db.session import clear_engine_cache
    from atlasops.runtime import clear_runtime_caches

    clear_engine_cache()
    clear_runtime_caches()
    METRICS.inc("atlasops_qa_requests_total", status="answered", mode="stream")
    client = TestClient(app)
    try:
        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json()["status"] == "ready"
        assert ready.json()["checks"] == {"database": "ok", "qdrant": "ok"}

        metrics_resp = client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert "atlasops_qa_requests_total" in metrics_resp.text
    finally:
        clear_runtime_caches()
        clear_engine_cache()

    assert (PROJECT_ROOT / "Dockerfile").is_file()
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for svc in ("postgres:", "qdrant:", "redis:", "migrate:", "api:", "worker:"):
        assert svc in compose
    ci = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "uv run pytest" in ci
    assert "uv run ruff check ." in ci


def test_list_documents_enforces_tenant_and_acl_isolation() -> None:
    session = _make_memory_db()
    try:
        _seed_tenant_doc(
            session,
            tenant_id="tenant-a",
            logical_id="doc-ops",
            revision_id="rev-ops-1",
            content="Ops policy v1.",
            is_current=False,
        )
        _seed_tenant_doc(
            session,
            tenant_id="tenant-a",
            logical_id="doc-ops",
            revision_id="rev-ops-2",
            content="Ops policy v2.",
            is_current=True,
        )
        _seed_tenant_doc(
            session,
            tenant_id="tenant-b",
            logical_id="doc-other",
            revision_id="rev-other-1",
            content="Tenant B secret.",
            is_current=True,
        )
        app.dependency_overrides[get_session] = lambda: session
        client = TestClient(app)
        try:
            ops_admin = client.get(
                "/api/v1/documents",
                headers={
                    "X-Atlas-Tenant-Id": "tenant-a",
                    "X-Atlas-User-Id": "admin-1",
                    "X-Atlas-Groups": "ops",
                    "X-Atlas-Role": "tenant_admin",
                },
            )
            assert ops_admin.status_code == 200
            docs = ops_admin.json()
            assert len(docs) == 1
            assert docs[0]["logical_document_id"] == "doc-ops"
            assert docs[0]["can_manage"] is True
            assert len(docs[0]["revisions"]) == 2
            assert docs[0]["revisions"][0]["is_current"] is True

            sales_user = client.get(
                "/api/v1/documents",
                headers={
                    "X-Atlas-Tenant-Id": "tenant-a",
                    "X-Atlas-User-Id": "sales-1",
                    "X-Atlas-Groups": "sales",
                    "X-Atlas-Role": "employee",
                },
            )
            assert sales_user.status_code == 200
            assert sales_user.json() == []
        finally:
            app.dependency_overrides.clear()
    finally:
        session.close()
