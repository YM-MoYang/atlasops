"""Document upload endpoint."""

from __future__ import annotations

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
from atlasops.db.session import get_session
from atlasops.dense_index import DenseIndexService
from atlasops.ingestion import JobDispatcher
from atlasops.lifecycle import (
    DocumentAuthorizationError,
    DocumentLifecycleError,
    DocumentLifecycleService,
    DocumentNotFoundError,
)
from atlasops.parsing import ParseError, UnsupportedFileType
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
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DocumentLifecycleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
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
        raise HTTPException(status_code=403, detail=str(error)) from error
    except DocumentLifecycleError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return ActivateRevisionResponse(**result.__dict__)
