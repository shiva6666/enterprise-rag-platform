"""Deterministic identifiers and canonical hashes preserved end-to-end."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def make_doc_id(tenant_id: str, source_id: str, external_source_id: str) -> str:
    """Return a deterministic document ID scoped to tenant and source identity."""
    for name, value in (
        ("tenant_id", tenant_id),
        ("source_id", source_id),
        ("external_source_id", external_source_id),
    ):
        if not value or not value.strip():
            raise ValueError(f"{name} must be non-empty")

    payload = f"{tenant_id}\x1f{source_id}\x1f{external_source_id}".encode()
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return f"doc_{digest}"


def make_chunk_id(doc_id: str, version: str, chunk_index: int) -> str:
    """Return a deterministic version-namespaced chunk ID."""
    if not doc_id or "#" in doc_id:
        raise ValueError(f"Invalid doc_id: {doc_id!r}")
    if not version or not _VERSION_RE.fullmatch(version):
        raise ValueError(f"Invalid version token: {version!r}")
    if chunk_index < 0:
        raise ValueError("chunk_index must be >= 0")
    return f"{doc_id}#{version}#c{chunk_index:04d}"


def compute_content_hash(data: bytes | str) -> str:
    """Return a canonical SHA-256 content digest."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def canonicalize_acl(acl: Iterable[str]) -> tuple[str, ...]:
    """Deduplicate, strip, validate, and sort ACL principals."""
    cleaned = {entry.strip() for entry in acl if entry and entry.strip()}
    if "*" in cleaned:
        raise ValueError("Wildcard '*' ACL is forbidden")
    return tuple(sorted(cleaned))


def compute_acl_hash(acl: Iterable[str]) -> str:
    """Return an order- and duplicate-insensitive ACL hash."""
    canonical = canonicalize_acl(acl)
    payload = "\x1f".join(canonical).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"
