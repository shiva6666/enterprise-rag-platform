"""Dev HS256 JWT mint/verify stub producing immutable `TenantContext` from verified claims.

Never accept `tenant_id`, `user_id`, `groups`, or `max_classification` from a request body.
In Phase 4, swap `verify_jwt_to_context` for OIDC/JWKS verification (Entra ID / Okta / Auth0).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any

from rag_contracts import Classification, TenantContext


class AuthError(ValueError):
    """Raised when a bearer token is missing, malformed, unsigned, or expired."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def mint_dev_jwt(
    *,
    secret: str,
    tenant_id: str,
    user_id: str,
    groups: list[str] | tuple[str, ...] = (),
    roles: list[str] | tuple[str, ...] = ("reader",),
    max_classification: Classification = Classification.INTERNAL,
    ttl_seconds: int = 3600,
) -> str:
    """Create an HMAC-SHA256 signed dev JWT matching the real enterprise claims shape."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "groups": list(groups),
        "roles": list(roles),
        "max_classification": max_classification.value,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_bearer_token(authorization: str | None, *, secret: str) -> TenantContext:
    """Verify Authorization header and return a validated `TenantContext` (fail-closed)."""
    if not authorization:
        raise AuthError("Missing Authorization header")
    scheme, sep, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not sep or not token.strip():
        raise AuthError("Authorization header must be 'Bearer <token>'")
    return verify_jwt_to_context(token.strip(), secret=secret)


def verify_jwt_to_context(token: str, *, secret: str) -> TenantContext:
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthError("Malformed JWT")
    header_b64, payload_b64, sig_b64 = parts

    try:
        header = json.loads(_b64url_decode(header_b64))
    except Exception as exc:
        raise AuthError("Invalid JWT header") from exc
    if header.get("alg") != "HS256":
        raise AuthError("Unsupported JWT algorithm")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise AuthError("Invalid JWT signature encoding") from exc
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise AuthError("Invalid JWT signature")

    try:
        claims: dict[str, Any] = json.loads(_b64url_decode(payload_b64))
    except Exception as exc:
        raise AuthError("Invalid JWT payload") from exc

    exp = claims.get("exp")
    if not isinstance(exp, int) or exp <= int(time.time()):
        raise AuthError("JWT expired or missing exp claim")

    try:
        raw_cls = claims.get("max_classification", Classification.INTERNAL.value)
        return TenantContext(
            tenant_id=str(claims.get("tenant_id", "")),
            user_id=str(claims.get("sub", "")),
            groups=tuple(str(g) for g in claims.get("groups", [])),
            roles=frozenset(str(r) for r in claims.get("roles", [])),
            max_classification=Classification(str(raw_cls)),
            trace_id=f"tr_{uuid.uuid4().hex[:16]}",
        )
    except (ValueError, TypeError) as exc:
        raise AuthError(f"Invalid JWT identity claims: {exc}") from exc
