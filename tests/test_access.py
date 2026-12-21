from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from atlasops.access import (
    AccessDeniedReason,
    DocumentAccessScope,
    UserContext,
    UserRole,
    build_retrieval_scope,
    evaluate_document_access,
)

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def make_context(
    *,
    tenant_id: str = "tenant-a",
    groups: frozenset[str] = frozenset({"ops"}),
    role: UserRole = UserRole.EMPLOYEE,
) -> UserContext:
    return UserContext(
        tenant_id=tenant_id,
        user_id="user-1",
        groups=groups,
        role=role,
    )


def make_document(
    *,
    tenant_id: str = "tenant-a",
    groups: frozenset[str] = frozenset({"ops"}),
    is_current: bool = True,
    effective_from: datetime | None = NOW - timedelta(days=1),
    effective_to: datetime | None = NOW + timedelta(days=1),
) -> DocumentAccessScope:
    return DocumentAccessScope(
        tenant_id=tenant_id,
        acl_groups=groups,
        is_current=is_current,
        effective_from=effective_from,
        effective_to=effective_to,
    )


def test_matching_tenant_group_and_time_allows_access() -> None:
    decision = evaluate_document_access(make_context(), make_document(), at=NOW)

    assert decision.allowed is True
    assert decision.reason is None


@pytest.mark.parametrize(
    ("context", "document", "reason"),
    [
        (
            make_context(tenant_id="tenant-b"),
            make_document(),
            AccessDeniedReason.TENANT_MISMATCH,
        ),
        (
            make_context(),
            make_document(is_current=False),
            AccessDeniedReason.INACTIVE_VERSION,
        ),
        (
            make_context(),
            make_document(
                effective_from=NOW + timedelta(days=1),
                effective_to=None,
            ),
            AccessDeniedReason.OUTSIDE_EFFECTIVE_RANGE,
        ),
        (
            make_context(),
            make_document(effective_to=NOW),
            AccessDeniedReason.OUTSIDE_EFFECTIVE_RANGE,
        ),
        (
            make_context(groups=frozenset({"finance"})),
            make_document(),
            AccessDeniedReason.NO_MATCHING_GROUP,
        ),
    ],
)
def test_access_denials(
    context: UserContext,
    document: DocumentAccessScope,
    reason: AccessDeniedReason,
) -> None:
    decision = evaluate_document_access(context, document, at=NOW)

    assert decision.allowed is False
    assert decision.reason is reason


def test_tenant_admin_does_not_bypass_document_acl() -> None:
    context = make_context(groups=frozenset({"finance"}), role=UserRole.TENANT_ADMIN)

    decision = evaluate_document_access(context, make_document(), at=NOW)

    assert decision.allowed is False
    assert decision.reason is AccessDeniedReason.NO_MATCHING_GROUP


def test_retrieval_scope_contains_server_context() -> None:
    scope = build_retrieval_scope(make_context(), at=NOW)

    assert scope.tenant_id == "tenant-a"
    assert scope.allowed_groups == frozenset({"ops"})
    assert scope.as_of == NOW


def test_naive_effective_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        make_document(effective_from=datetime(2026, 12, 7, 12, 0))


def test_invalid_effective_range_is_rejected() -> None:
    with pytest.raises(ValidationError, match="effective_to"):
        make_document(effective_from=NOW, effective_to=NOW)
