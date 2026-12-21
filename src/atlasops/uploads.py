"""Synchronous document upload service for the Day 4 vertical slice."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.db.models import (
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    IngestionStatus,
    LogicalDocument,
    RevisionAclGroup,
    Tenant,
    TenantGroup,
)
from atlasops.ingestion import JobDispatcher
from atlasops.parsing import detect_media_type
from atlasops.storage import ObjectStore

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class UploadError(ValueError):
    """Base class for upload-domain failures."""


class UploadAuthorizationError(UploadError):
    """Raised when the uploader requests ACL permissions they do not hold."""


@dataclass(frozen=True)
class UploadResult:
    revision_id: str
    logical_document_id: str
    job_id: str | None
    checksum: str
    deduplicated: bool
    chunk_count: int
    parent_count: int
    child_count: int
    media_type: str
    status: str


class UploadService:
    def __init__(
        self,
        session: Session,
        object_store: ObjectStore,
        dispatcher: JobDispatcher,
    ) -> None:
        self.session = session
        self.object_store = object_store
        self.dispatcher = dispatcher

    def upload(
        self,
        *,
        context: UserContext,
        filename: str,
        content: bytes,
        logical_document_id: str,
        title: str,
        acl_groups: frozenset[str],
    ) -> UploadResult:
        if not content:
            raise UploadError("uploaded file is empty")
        if len(content) > MAX_UPLOAD_BYTES:
            raise UploadError("uploaded file exceeds the 20 MB limit")
        media_type = detect_media_type(filename)
        if self.session.get(Tenant, context.tenant_id) is None:
            raise UploadError("current tenant does not exist")

        normalized_groups = frozenset(group.strip() for group in acl_groups if group.strip())
        if not normalized_groups:
            raise UploadError("at least one ACL group is required")
        if not normalized_groups.issubset(context.groups):
            raise UploadAuthorizationError(
                "uploader may only assign ACL groups from their own context"
            )
        declared_groups = set(
            self.session.scalars(
                select(TenantGroup.group_name).where(
                    TenantGroup.tenant_id == context.tenant_id,
                    TenantGroup.group_name.in_(normalized_groups),
                )
            ).all()
        )
        if declared_groups != normalized_groups:
            raise UploadError("one or more ACL groups are not declared by the tenant")

        checksum = sha256(content).hexdigest()
        existing = self.session.scalar(
            select(DocumentRevision).where(
                DocumentRevision.tenant_id == context.tenant_id,
                DocumentRevision.checksum == checksum,
            )
        )
        if existing is not None:
            return self._deduplicated_result(existing)

        stored = self.object_store.put(
            tenant_id=context.tenant_id,
            checksum=checksum,
            filename=filename,
            content=content,
        )

        logical_document = self.session.get(
            LogicalDocument,
            (context.tenant_id, logical_document_id),
        )
        if logical_document is None:
            logical_document = LogicalDocument(
                tenant_id=context.tenant_id,
                logical_document_id=logical_document_id,
            )
            self.session.add(logical_document)
            self.session.flush()

        previous_current = self.session.scalars(
            select(DocumentRevision).where(
                DocumentRevision.tenant_id == context.tenant_id,
                DocumentRevision.logical_document_id == logical_document_id,
                DocumentRevision.is_current.is_(True),
            )
        ).all()
        for revision in previous_current:
            revision.is_current = False
        self.session.flush()

        now = datetime.now(UTC)
        revision_uuid = uuid5(
            NAMESPACE_URL,
            f"{context.tenant_id}/{logical_document_id}/{checksum}",
        )
        revision_id = f"rev_{revision_uuid}"
        job_id = f"job_{uuid4().hex}"
        revision = DocumentRevision(
            revision_id=revision_id,
            tenant_id=context.tenant_id,
            logical_document_id=logical_document_id,
            title=title,
            source_path=stored.relative_path,
            checksum=checksum,
            is_current=True,
            effective_from=now,
        )
        self.session.add(revision)
        self.session.flush()
        self.session.add_all(
            RevisionAclGroup(
                tenant_id=context.tenant_id,
                revision_id=revision_id,
                group_name=group_name,
            )
            for group_name in normalized_groups
        )
        self.session.add(
            IngestionJob(
                job_id=job_id,
                tenant_id=context.tenant_id,
                revision_id=revision_id,
                status=IngestionStatus.QUEUED,
            )
        )
        self.session.commit()
        self.dispatcher.enqueue(job_id)

        return UploadResult(
            revision_id=revision_id,
            logical_document_id=logical_document_id,
            job_id=job_id,
            checksum=checksum,
            deduplicated=False,
            chunk_count=0,
            parent_count=0,
            child_count=0,
            media_type=media_type,
            status=IngestionStatus.QUEUED.value,
        )

    def _deduplicated_result(self, revision: DocumentRevision) -> UploadResult:
        job = self.session.scalar(
            select(IngestionJob)
            .where(
                IngestionJob.tenant_id == revision.tenant_id,
                IngestionJob.revision_id == revision.revision_id,
            )
            .order_by(IngestionJob.created_at.desc())
        )
        parent_count = self.session.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == revision.tenant_id,
                DocumentChunk.revision_id == revision.revision_id,
                DocumentChunk.chunk_kind == "parent",
            )
        )
        child_count = self.session.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(
                DocumentChunk.tenant_id == revision.tenant_id,
                DocumentChunk.revision_id == revision.revision_id,
                DocumentChunk.chunk_kind == "child",
            )
        )
        parent_total = int(parent_count or 0)
        child_total = int(child_count or 0)
        return UploadResult(
            revision_id=revision.revision_id,
            logical_document_id=revision.logical_document_id,
            job_id=job.job_id if job else None,
            checksum=revision.checksum,
            deduplicated=True,
            chunk_count=parent_total + child_total,
            parent_count=parent_total,
            child_count=child_total,
            media_type=detect_media_type(revision.source_path),
            status=job.status.value if job else IngestionStatus.QUEUED.value,
        )
