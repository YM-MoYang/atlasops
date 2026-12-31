"""Consistent document deletion and explicit revision activation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from atlasops.access import UserContext, UserRole
from atlasops.db.models import (
    DocumentChunk,
    DocumentRevision,
    IngestionJob,
    LogicalDocument,
    RevisionAclGroup,
)
from atlasops.dense_index import DenseIndexService
from atlasops.sparse_cache import invalidate_sparse_cache
from atlasops.storage import ObjectStore


class DocumentLifecycleError(ValueError):
    """Base error for document lifecycle operations."""


class DocumentNotFoundError(DocumentLifecycleError):
    """Raised when a logical document does not exist in the tenant."""


class DocumentAuthorizationError(DocumentLifecycleError):
    """Raised when lifecycle authority or document ACL is missing."""


@dataclass(frozen=True)
class DeleteDocumentResult:
    tenant_id: str
    logical_document_id: str
    deleted_revisions: int
    deleted_chunks: int
    deleted_jobs: int
    removed_objects: int


@dataclass(frozen=True)
class ActivateRevisionResult:
    tenant_id: str
    logical_document_id: str
    revision_id: str
    previous_revision_id: str | None
    indexed_chunks: int


class DocumentLifecycleService:
    def __init__(
        self,
        session: Session,
        *,
        dense_index: DenseIndexService,
        object_store: ObjectStore,
    ) -> None:
        self.session = session
        self.dense_index = dense_index
        self.object_store = object_store

    def delete_document(
        self,
        context: UserContext,
        logical_document_id: str,
    ) -> DeleteDocumentResult:
        revisions = self._revisions(context.tenant_id, logical_document_id)
        if not revisions:
            raise DocumentNotFoundError(logical_document_id)
        current = next(
            (revision for revision in revisions if revision.is_current),
            None,
        )
        if current is None:
            raise DocumentLifecycleError(
                "document has no current revision"
            )
        self._require_admin_access(
            context,
            current,
            action="delete document",
        )

        revision_ids = [revision.revision_id for revision in revisions]
        deleted_chunks = int(
            self.session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(
                    DocumentChunk.tenant_id == context.tenant_id,
                    DocumentChunk.revision_id.in_(revision_ids),
                )
            )
            or 0
        )
        deleted_jobs = int(
            self.session.scalar(
                select(func.count())
                .select_from(IngestionJob)
                .where(
                    IngestionJob.tenant_id == context.tenant_id,
                    IngestionJob.revision_id.in_(revision_ids),
                )
            )
            or 0
        )
        source_paths = {
            revision.source_path for revision in revisions
        }
        self.dense_index.delete_document(
            context.tenant_id,
            logical_document_id,
        )
        try:
            logical = self.session.get(
                LogicalDocument,
                (context.tenant_id, logical_document_id),
            )
            if logical is not None:
                self.session.delete(logical)
            self.session.commit()
        except Exception:
            self.session.rollback()
            for revision in revisions:
                if revision.is_current:
                    self.dense_index.index_revision(
                        context.tenant_id,
                        revision.revision_id,
                    )
            raise

        removed_objects = 0
        for source_path in source_paths:
            try:
                self.object_store.delete(source_path)
                removed_objects += 1
            except OSError:
                continue
        invalidate_sparse_cache()
        return DeleteDocumentResult(
            tenant_id=context.tenant_id,
            logical_document_id=logical_document_id,
            deleted_revisions=len(revisions),
            deleted_chunks=deleted_chunks,
            deleted_jobs=deleted_jobs,
            removed_objects=removed_objects,
        )

    def activate_revision(
        self,
        context: UserContext,
        logical_document_id: str,
        revision_id: str,
        *,
        at: datetime | None = None,
    ) -> ActivateRevisionResult:
        revisions = self._revisions(context.tenant_id, logical_document_id)
        if not revisions:
            raise DocumentNotFoundError(logical_document_id)
        target = next(
            (
                revision
                for revision in revisions
                if revision.revision_id == revision_id
            ),
            None,
        )
        if target is None:
            raise DocumentNotFoundError(revision_id)
        self._require_admin_access(
            context,
            target,
            action="activate revision",
        )
        now = at or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("activation time must include a timezone")
        if target.effective_from is not None and now < _as_utc(target.effective_from):
            raise DocumentLifecycleError("target revision is not effective yet")
        if target.effective_to is not None and now >= _as_utc(target.effective_to):
            raise DocumentLifecycleError("target revision has expired")

        previous_current = next(
            (revision for revision in revisions if revision.is_current),
            None,
        )
        if previous_current is not None and previous_current.revision_id == revision_id:
            indexed = self.dense_index.index_revision(
                context.tenant_id,
                revision_id,
            )
            return ActivateRevisionResult(
                tenant_id=context.tenant_id,
                logical_document_id=logical_document_id,
                revision_id=revision_id,
                previous_revision_id=previous_current.revision_id,
                indexed_chunks=indexed.indexed_chunks,
            )

        for revision in revisions:
            revision.is_current = False
        self.session.flush()
        target.is_current = True
        self.session.flush()
        try:
            indexed = self.dense_index.index_revision(
                context.tenant_id,
                revision_id,
            )
            self.session.commit()
        except Exception:
            self.session.rollback()
            self._restore_current(
                context.tenant_id,
                logical_document_id,
                previous_current.revision_id if previous_current else None,
            )
            raise
        invalidate_sparse_cache()
        return ActivateRevisionResult(
            tenant_id=context.tenant_id,
            logical_document_id=logical_document_id,
            revision_id=revision_id,
            previous_revision_id=(
                previous_current.revision_id
                if previous_current is not None
                else None
            ),
            indexed_chunks=indexed.indexed_chunks,
        )

    def _revisions(
        self,
        tenant_id: str,
        logical_document_id: str,
    ) -> list[DocumentRevision]:
        return list(
            self.session.scalars(
                select(DocumentRevision).where(
                    DocumentRevision.tenant_id == tenant_id,
                    DocumentRevision.logical_document_id
                    == logical_document_id,
                )
            ).all()
        )

    def _require_admin_access(
        self,
        context: UserContext,
        revision: DocumentRevision,
        *,
        action: str,
    ) -> None:
        acl_groups = set(
            self.session.scalars(
                select(RevisionAclGroup.group_name).where(
                    RevisionAclGroup.tenant_id == context.tenant_id,
                    RevisionAclGroup.revision_id == revision.revision_id,
                )
            ).all()
        )
        if (
            context.role is not UserRole.TENANT_ADMIN
            or not context.groups.intersection(acl_groups)
        ):
            raise DocumentAuthorizationError(
                f"caller cannot {action}: tenant_admin and matching ACL required"
            )

    def _restore_current(
        self,
        tenant_id: str,
        logical_document_id: str,
        revision_id: str | None,
    ) -> None:
        if revision_id is None:
            return
        revisions = self._revisions(tenant_id, logical_document_id)
        for revision in revisions:
            revision.is_current = revision.revision_id == revision_id
        self.session.commit()
        try:
            self.dense_index.index_revision(tenant_id, revision_id)
        except Exception:
            pass


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
