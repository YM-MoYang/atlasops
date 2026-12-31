"""Tenant-admin audit log and index reconciliation endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from atlasops.access import UserContext, UserRole
from atlasops.api.auth import get_user_context
from atlasops.api.dependencies import get_dense_index_service
from atlasops.audit import (
    AuditAuthorizationError,
    list_audit_events,
    record_audit_event,
)
from atlasops.db.session import get_session
from atlasops.dense_index import DenseIndexService
from atlasops.metrics import METRICS
from atlasops.reconciliation import reconcile_tenant_index

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


class AuditEventResponse(BaseModel):
    audit_id: str
    tenant_id: str
    user_id: str
    role: str
    action: str
    resource_type: str
    resource_id: str
    outcome: str
    details: dict[str, object]
    created_at: datetime


class ReconcileRequest(BaseModel):
    repair: bool = True


class ReconcileResponse(BaseModel):
    tenant_id: str
    db_current_revisions: int
    db_child_chunks: int
    qdrant_points_before: int
    missing_revisions: list[str]
    stale_revisions: list[str]
    reindexed_revisions: int
    deleted_stale_revisions: int
    repaired: bool
    drift_detected: bool


@router.get("/audit-events", response_model=list[AuditEventResponse])
def read_audit_events(
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    action: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[AuditEventResponse]:
    try:
        rows = list_audit_events(session, context, action=action, limit=limit)
    except AuditAuthorizationError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return [
        AuditEventResponse(
            audit_id=row.audit_id,
            tenant_id=row.tenant_id,
            user_id=row.user_id,
            role=row.role.value,
            action=row.action,
            resource_type=row.resource_type,
            resource_id=row.resource_id,
            outcome=row.outcome,
            details=dict(row.details),
            created_at=row.created_at,
        )
        for row in rows
    ]


@router.post("/reconcile", response_model=ReconcileResponse)
def reconcile_index(
    request: ReconcileRequest,
    context: Annotated[UserContext, Depends(get_user_context)],
    session: Annotated[Session, Depends(get_session)],
    dense_index: Annotated[DenseIndexService, Depends(get_dense_index_service)],
) -> ReconcileResponse:
    if context.role is not UserRole.TENANT_ADMIN:
        raise HTTPException(
            status_code=403,
            detail="tenant_admin role is required to reconcile indexes",
        )
    summary = reconcile_tenant_index(
        session,
        dense_index,
        tenant_id=context.tenant_id,
        repair=request.repair,
    )
    record_audit_event(
        session,
        context,
        action="reconcile_index",
        resource_type="tenant_index",
        resource_id=context.tenant_id,
        outcome="allowed",
        details={
            "repair": summary.repaired,
            "drift_detected": summary.drift_detected,
            "reindexed_revisions": summary.reindexed_revisions,
            "deleted_stale_revisions": summary.deleted_stale_revisions,
        },
    )
    METRICS.inc("atlasops_audit_events_total", action="reconcile_index", outcome="allowed")
    return ReconcileResponse(
        tenant_id=summary.tenant_id,
        db_current_revisions=summary.db_current_revisions,
        db_child_chunks=summary.db_child_chunks,
        qdrant_points_before=summary.qdrant_points_before,
        missing_revisions=list(summary.missing_revisions),
        stale_revisions=list(summary.stale_revisions),
        reindexed_revisions=summary.reindexed_revisions,
        deleted_stale_revisions=summary.deleted_stale_revisions,
        repaired=summary.repaired,
        drift_detected=summary.drift_detected,
    )
