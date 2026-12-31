"""Tenant-scoped audit logging for uploads, lifecycle, and admin actions."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlasops.access import UserContext, UserRole
from atlasops.db.models import AuditLog


class AuditAuthorizationError(PermissionError):
    """Raised when a non-admin caller requests tenant audit records."""


def record_audit_event(
    session: Session,
    context: UserContext,
    *,
    action: str,
    resource_type: str,
    resource_id: str,
    outcome: str = "allowed",
    details: dict[str, object] | None = None,
) -> AuditLog:
    entry = AuditLog(
        audit_id=f"aud_{uuid4().hex}",
        tenant_id=context.tenant_id,
        user_id=context.user_id,
        role=context.role,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        outcome=outcome,
        details=details or {},
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


def list_audit_events(
    session: Session,
    context: UserContext,
    *,
    action: str | None = None,
    limit: int = 50,
) -> list[AuditLog]:
    if context.role is not UserRole.TENANT_ADMIN:
        raise AuditAuthorizationError("tenant_admin role is required to read audit logs")
    bounded = max(1, min(limit, 500))
    statement = select(AuditLog).where(AuditLog.tenant_id == context.tenant_id)
    if action:
        statement = statement.where(AuditLog.action == action)
    statement = statement.order_by(AuditLog.created_at.desc()).limit(bounded)
    return list(session.scalars(statement).all())
