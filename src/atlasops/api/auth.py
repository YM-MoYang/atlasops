"""Authentication context resolver supporting HS256 JWT and dev headers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Annotated

from fastapi import Header, HTTPException

from atlasops.access import UserContext, UserRole


class AuthError(ValueError):
    """Raised when bearer authentication fails validation."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def issue_bearer_token(
    context: UserContext,
    *,
    secret: str,
    expires_in_seconds: int = 3600,
    issuer: str | None = None,
    now: int | None = None,
) -> str:
    """Issue a signed HS256 JWT for service accounts, OIDC bridges, or tests."""

    if not secret:
        raise ValueError("JWT secret must not be blank")
    issued_at = int(time.time()) if now is None else now
    header = {"alg": "HS256", "typ": "JWT"}
    payload: dict[str, object] = {
        "sub": context.user_id,
        "tenant_id": context.tenant_id,
        "groups": sorted(context.groups),
        "role": context.role.value,
        "iat": issued_at,
        "exp": issued_at + expires_in_seconds,
    }
    if issuer:
        payload["iss"] = issuer
    header_b64 = _b64url_encode(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def verify_bearer_token(
    token: str,
    *,
    secret: str,
    expected_issuer: str | None = None,
    now: int | None = None,
) -> UserContext:
    """Validate an HS256 JWT and construct an immutable UserContext."""

    if not secret:
        raise AuthError("server JWT secret is not configured")
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise AuthError("malformed bearer token")
    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        provided_sig = _b64url_decode(sig_b64)
    except Exception as error:
        raise AuthError("invalid token encoding") from error

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise AuthError("unsupported JWT algorithm")
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise AuthError("invalid token signature")

    if not isinstance(payload, dict):
        raise AuthError("invalid token payload")
    current_ts = int(time.time()) if now is None else now
    exp = payload.get("exp")
    if not isinstance(exp, int | float) or current_ts >= int(exp):
        raise AuthError("token has expired")
    if expected_issuer and payload.get("iss") != expected_issuer:
        raise AuthError("unexpected token issuer")

    tenant_id = str(payload.get("tenant_id", "")).strip()
    user_id = str(payload.get("sub") or payload.get("user_id") or "").strip()
    raw_groups = payload.get("groups", [])
    if not isinstance(raw_groups, list):
        raise AuthError("groups claim must be a list")
    groups = frozenset(str(g).strip() for g in raw_groups if str(g).strip())
    raw_role = str(payload.get("role", UserRole.EMPLOYEE.value)).strip()
    try:
        role = UserRole(raw_role)
        return UserContext(
            tenant_id=tenant_id,
            user_id=user_id,
            groups=groups,
            role=role,
        )
    except ValueError as error:
        raise AuthError(f"invalid token claims: {error}") from error


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise AuthError("Authorization header must use Bearer <token>")
    return parts[1].strip()


def get_user_context(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    tenant_id: Annotated[str | None, Header(alias="X-Atlas-Tenant-Id")] = None,
    user_id: Annotated[str | None, Header(alias="X-Atlas-User-Id")] = None,
    groups: Annotated[str, Header(alias="X-Atlas-Groups")] = "",
    role: Annotated[UserRole, Header(alias="X-Atlas-Role")] = UserRole.EMPLOYEE,
) -> UserContext:
    """Resolve authenticated caller context according to ATLASOPS_AUTH_MODE."""

    mode = os.getenv("ATLASOPS_AUTH_MODE", "dev_headers").strip().lower()
    env = os.getenv("ATLASOPS_ENV", "development").strip().lower()
    secret = os.getenv("ATLASOPS_JWT_SECRET", "")
    issuer = os.getenv("ATLASOPS_JWT_ISSUER") or None

    if mode == "jwt":
        try:
            token = _extract_bearer(authorization)
            if not token:
                raise AuthError("Bearer token is required")
            return verify_bearer_token(token, secret=secret, expected_issuer=issuer)
        except AuthError as error:
            raise HTTPException(status_code=401, detail=str(error)) from error

    if mode == "hybrid" and authorization:
        try:
            token = _extract_bearer(authorization)
            assert token is not None
            return verify_bearer_token(token, secret=secret, expected_issuer=issuer)
        except AuthError as error:
            raise HTTPException(status_code=401, detail=str(error)) from error

    if mode == "hybrid" and env == "production":
        raise HTTPException(
            status_code=401,
            detail="dev header fallback is disabled in production",
        )

    if mode not in {"dev_headers", "hybrid"}:
        raise HTTPException(
            status_code=500,
            detail=f"unsupported ATLASOPS_AUTH_MODE: {mode}",
        )

    if not tenant_id or not user_id:
        raise HTTPException(
            status_code=422,
            detail="X-Atlas-Tenant-Id and X-Atlas-User-Id headers are required",
        )
    return UserContext(
        tenant_id=tenant_id,
        user_id=user_id,
        groups=frozenset(group.strip() for group in groups.split(",") if group.strip()),
        role=role,
    )
