"""Ingestion job status and retry endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from atlasops.access import UserContext
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import get_job_dispatcher
from atlasops.db.session import get_session
from atlasops.ingestion import (
    JobDispatcher,
    JobNotFoundError,
    JobStateError,
    get_job,
    retry_job,
)

router = APIRouter(prefix="/api/v1/ingestion-jobs", tags=["ingestion"])


class JobResponse(BaseModel):
    job_id: str
    tenant_id: str
    revision_id: str
    status: str
    attempts: int
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    duration_ms: float | None


def _duration_ms(job) -> float | None:
    if job.started_at is None or job.completed_at is None:
        return None
    started = (
        job.started_at.replace(tzinfo=UTC)
        if job.started_at.tzinfo is None
        else job.started_at.astimezone(UTC)
    )
    completed = (
        job.completed_at.replace(tzinfo=UTC)
        if job.completed_at.tzinfo is None
        else job.completed_at.astimezone(UTC)
    )
    return round(max(0.0, (completed - started).total_seconds() * 1000), 3)


def _response(job_id: str, session: Session, context: UserContext) -> JobResponse:
    job = get_job(session, context, job_id)
    return JobResponse(
        job_id=job.job_id,
        tenant_id=job.tenant_id,
        revision_id=job.revision_id,
        status=job.status.value,
        attempts=job.attempts,
        error_message=job.error_message,
        started_at=job.started_at,
        completed_at=job.completed_at,
        duration_ms=_duration_ms(job),
    )


@router.get("/{job_id}", response_model=JobResponse)
def read_job(
    job_id: str,
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
) -> JobResponse:
    try:
        return _response(job_id, session, context)
    except JobNotFoundError as error:
        raise HTTPException(status_code=404, detail="ingestion job not found") from error


@router.post("/{job_id}/retry", response_model=JobResponse)
def retry_ingestion(
    job_id: str,
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    dispatcher: Annotated[JobDispatcher, Depends(get_job_dispatcher)],
) -> JobResponse:
    try:
        retry_job(session, context, job_id)
        response = _response(job_id, session, context)
        dispatcher.enqueue(job_id)
        return response
    except JobNotFoundError as error:
        raise HTTPException(status_code=404, detail="ingestion job not found") from error
    except JobStateError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

