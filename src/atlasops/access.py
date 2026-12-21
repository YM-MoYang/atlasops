"""Tenant-scoped document access control used by retrieval and tools."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class UserRole(StrEnum):
    EMPLOYEE = "employee"
    TENANT_ADMIN = "tenant_admin"


class AccessDeniedReason(StrEnum):
    TENANT_MISMATCH = "tenant_mismatch"
    INACTIVE_VERSION = "inactive_version"
    OUTSIDE_EFFECTIVE_RANGE = "outside_effective_range"
    NO_MATCHING_GROUP = "no_matching_group"


class UserContext(BaseModel):
    """Authenticated caller context supplied by the server, never by the model."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    user_id: str = Field(min_length=1)
    groups: frozenset[str] = Field(default_factory=frozenset)
    role: UserRole = UserRole.EMPLOYEE

    @field_validator("tenant_id", "user_id")
    @classmethod
    def identifiers_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("identifier must not be blank")
        return value

    @field_validator("groups")
    @classmethod
    def groups_must_not_contain_blank_values(cls, value: frozenset[str]) -> frozenset[str]:
        if any(not group.strip() for group in value):
            raise ValueError("groups must not contain blank values")
        return value


class DocumentAccessScope(BaseModel):
    """Security metadata attached to one indexed document revision."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    acl_groups: frozenset[str] = Field(min_length=1)
    is_current: bool = True
    effective_from: datetime | None = None
    effective_to: datetime | None = None

    @field_validator("effective_from", "effective_to")
    @classmethod
    def datetimes_must_be_timezone_aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("effective datetimes must include a timezone")
        return value

    @model_validator(mode="after")
    def effective_range_must_be_valid(self) -> DocumentAccessScope:
        if (
            self.effective_from is not None
            and self.effective_to is not None
            and self.effective_to <= self.effective_from
        ):
            raise ValueError("effective_to must be later than effective_from")
        return self


class RetrievalScope(BaseModel):
    """Tenant and ACL predicates that every retrieval backend must apply."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    allowed_groups: frozenset[str]
    as_of: datetime


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    reason: AccessDeniedReason | None = None


def evaluate_document_access(
    context: UserContext,
    document: DocumentAccessScope,
    *,
    at: datetime | None = None,
) -> AccessDecision:
    """Evaluate document access without allowing role-based ACL bypasses."""

    now = at or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("evaluation time must include a timezone")

    if context.tenant_id != document.tenant_id:
        return AccessDecision(False, AccessDeniedReason.TENANT_MISMATCH)
    if not document.is_current:
        return AccessDecision(False, AccessDeniedReason.INACTIVE_VERSION)
    if document.effective_from is not None and now < document.effective_from:
        return AccessDecision(False, AccessDeniedReason.OUTSIDE_EFFECTIVE_RANGE)
    if document.effective_to is not None and now >= document.effective_to:
        return AccessDecision(False, AccessDeniedReason.OUTSIDE_EFFECTIVE_RANGE)
    if context.groups.isdisjoint(document.acl_groups):
        return AccessDecision(False, AccessDeniedReason.NO_MATCHING_GROUP)
    return AccessDecision(True)


def build_retrieval_scope(
    context: UserContext,
    *,
    at: datetime | None = None,
) -> RetrievalScope:
    """Build a mandatory pre-filter for retrieval and tool-backed searches."""

    return RetrievalScope(
        tenant_id=context.tenant_id,
        allowed_groups=context.groups,
        as_of=at or datetime.now(UTC),
    )
