"""Document upload endpoint."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import (
    get_dense_index_service,
    get_job_dispatcher,
    get_object_store,
)
from atlasops.audit import record_audit_event
from atlasops.db.session import get_session
from atlasops.dense_index import DenseIndexService
from atlasops.ingestion import JobDispatcher
from atlasops.lifecycle import (
    DocumentAuthorizationError,
    DocumentLifecycleError,
    DocumentLifecycleService,
    DocumentNotFoundError,
    list_accessible_documents,
)
from atlasops.metrics import METRICS
from atlasops.parsing import ParseError, UnsupportedFileType
from atlasops.rate_limit import enforce_rate_limit
from atlasops.storage import ObjectStore
from atlasops.uploads import UploadAuthorizationError, UploadError, UploadService

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class UploadResponse(BaseModel):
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


class DeleteDocumentResponse(BaseModel):
    tenant_id: str
    logical_document_id: str
    deleted_revisions: int
    deleted_chunks: int
    deleted_jobs: int
    removed_objects: int


class ActivateRevisionResponse(BaseModel):
    tenant_id: str
    logical_document_id: str
    revision_id: str
    previous_revision_id: str | None
    indexed_chunks: int


class RevisionSummaryResponse(BaseModel):
    revision_id: str
    title: str
    is_current: bool
    acl_groups: list[str]
    chunk_count: int
    effective_from: datetime | None
    effective_to: datetime | None
    created_at: datetime


class DocumentSummaryResponse(BaseModel):
    tenant_id: str
    logical_document_id: str
    title: str
    current_revision_id: str | None
    acl_groups: list[str]
    revisions: list[RevisionSummaryResponse]
    can_manage: bool


@router.get("", response_model=list[DocumentSummaryResponse])
def list_documents(
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
) -> list[DocumentSummaryResponse]:
    enforce_rate_limit(context, scope="documents")
    items = list_accessible_documents(session, context)
    return [
        DocumentSummaryResponse(
            tenant_id=doc.tenant_id,
            logical_document_id=doc.logical_document_id,
            title=doc.title,
            current_revision_id=doc.current_revision_id,
            acl_groups=list(doc.acl_groups),
            revisions=[
                RevisionSummaryResponse(
                    revision_id=rev.revision_id,
                    title=rev.title,
                    is_current=rev.is_current,
                    acl_groups=list(rev.acl_groups),
                    chunk_count=rev.chunk_count,
                    effective_from=rev.effective_from,
                    effective_to=rev.effective_to,
                    created_at=rev.created_at,
                )
                for rev in doc.revisions
            ],
            can_manage=doc.can_manage,
        )
        for doc in items
    ]


@router.post("/uploads", response_model=UploadResponse, status_code=201)
def upload_document(
    response: Response,
    file: Annotated[UploadFile, File()],
    logical_document_id: Annotated[str, Form(min_length=1)],
    title: Annotated[str, Form(min_length=1)],
    acl_groups: Annotated[str, Form(min_length=1)],
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    object_store: Annotated[ObjectStore, Depends(get_object_store)],
    dispatcher: Annotated[JobDispatcher, Depends(get_job_dispatcher)],
) -> UploadResponse:
    enforce_rate_limit(context, scope="documents")
    content = file.file.read()
    try:
        result = UploadService(session, object_store, dispatcher).upload(
            context=context,
            filename=file.filename or "",
            content=content,
            logical_document_id=logical_document_id,
            title=title,
            acl_groups=frozenset(
                group.strip()
                for group in acl_groups.split(",")
                if group.strip()
            ),
        )
    except UploadAuthorizationError as error:
        _safe_audit(
            session,
            context,
            action="document_upload",
            resource_type="document",
            resource_id=logical_document_id,
            outcome="denied",
            details={"reason": str(error)[:200]},
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except UnsupportedFileType as error:
        raise HTTPException(status_code=415, detail=str(error)) from error
    except (UploadError, ParseError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail="document revision conflict",
        ) from error

    _safe_audit(
        session,
        context,
        action="document_upload",
        resource_type="document",
        resource_id=result.revision_id,
        outcome="allowed",
        details={
            "logical_document_id": result.logical_document_id,
            "deduplicated": result.deduplicated,
        },
    )
    if result.deduplicated:
        response.status_code = 200
    return UploadResponse(**result.__dict__)


@router.delete(
    "/{logical_document_id}",
    response_model=DeleteDocumentResponse,
)
def delete_document(
    logical_document_id: str,
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    dense_index: Annotated[
        DenseIndexService,
        Depends(get_dense_index_service),
    ],
    object_store: Annotated[ObjectStore, Depends(get_object_store)],
) -> DeleteDocumentResponse:
    enforce_rate_limit(context, scope="documents")
    service = DocumentLifecycleService(
        session,
        dense_index=dense_index,
        object_store=object_store,
    )
    try:
        result = service.delete_document(context, logical_document_id)
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DocumentAuthorizationError as error:
        _safe_audit(
            session,
            context,
            action="document_delete",
            resource_type="document",
            resource_id=logical_document_id,
            outcome="denied",
            details={"reason": str(error)[:200]},
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DocumentLifecycleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _safe_audit(
        session,
        context,
        action="document_delete",
        resource_type="document",
        resource_id=logical_document_id,
        outcome="allowed",
        details={"deleted_revisions": result.deleted_revisions},
    )
    return DeleteDocumentResponse(**result.__dict__)


@router.post(
    "/{logical_document_id}/revisions/{revision_id}/activate",
    response_model=ActivateRevisionResponse,
)
def activate_revision(
    logical_document_id: str,
    revision_id: str,
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    dense_index: Annotated[
        DenseIndexService,
        Depends(get_dense_index_service),
    ],
    object_store: Annotated[ObjectStore, Depends(get_object_store)],
) -> ActivateRevisionResponse:
    enforce_rate_limit(context, scope="documents")
    service = DocumentLifecycleService(
        session,
        dense_index=dense_index,
        object_store=object_store,
    )
    try:
        result = service.activate_revision(
            context,
            logical_document_id,
            revision_id,
        )
    except DocumentNotFoundError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DocumentAuthorizationError as error:
        _safe_audit(
            session,
            context,
            action="revision_activate",
            resource_type="revision",
            resource_id=revision_id,
            outcome="denied",
            details={"logical_document_id": logical_document_id},
        )
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DocumentLifecycleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    _safe_audit(
        session,
        context,
        action="revision_activate",
        resource_type="revision",
        resource_id=revision_id,
        outcome="allowed",
        details={
            "logical_document_id": logical_document_id,
            "previous_revision_id": result.previous_revision_id,
        },
    )
    return ActivateRevisionResponse(**result.__dict__)


def _safe_audit(
    session: Session,
    context: UserContext,
    *,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome: str,
    details: dict[str, object],
) -> None:
    METRICS.inc("atlasops_audit_events_total", action=action, outcome=outcome)
    try:
        record_audit_event(
            session,
            context,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,
            details=details,
        )
    except Exception:
        session.rollback()
