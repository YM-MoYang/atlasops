"""Temporary development identity headers; replace with OIDC before deployment."""

from __future__ import annotations

from typing import Annotated

from fastapi import Header

from atlasops.access import UserContext, UserRole


def get_user_context(
    tenant_id: Annotated[str, Header(alias="X-Atlas-Tenant-Id")],
    user_id: Annotated[str, Header(alias="X-Atlas-User-Id")],
    groups: Annotated[str, Header(alias="X-Atlas-Groups")] = "",
    role: Annotated[UserRole, Header(alias="X-Atlas-Role")] = UserRole.EMPLOYEE,
) -> UserContext:
    """Build a development-only context from signed headers in production."""

    return UserContext(
        tenant_id=tenant_id,
        user_id=user_id,
        groups=frozenset(group.strip() for group in groups.split(",") if group.strip()),
        role=role,
    )
