"""Shared domain contracts for the Enterprise RAG Platform.

Boundary rule: this package must stay dependency-light and never import
web frameworks, database drivers, vector SDKs, or ML/OCR libraries.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Immutable tenant scope derived only from verified identity claims."""

    tenant_id: str
    user_id: str
    groups: tuple[str, ...] = ()
    max_classification_rank: int = 1

    def __post_init__(self) -> None:
        if not self.tenant_id.strip():
            raise ValueError("tenant_id must be non-empty")
        if not self.user_id.strip():
            raise ValueError("user_id must be non-empty")
        if not 0 <= self.max_classification_rank <= 3:
            raise ValueError("max_classification_rank must be between 0 and 3")
        object.__setattr__(self, "tenant_id", self.tenant_id.strip())
        object.__setattr__(self, "user_id", self.user_id.strip())
        object.__setattr__(
            self,
            "groups",
            tuple(dict.fromkeys(group.strip() for group in self.groups if group.strip())),
        )


class TenantRepository(Protocol):
    """Compile-time boundary: tenant-aware operations require TenantContext."""

    def list(
        self,
        context: TenantContext,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[object]: ...

    def get(self, context: TenantContext, *, resource_id: str) -> object | None: ...

    def execute(
        self,
        context: TenantContext,
        sql: str,
        params: tuple[object, ...] = (),
    ) -> object: ...


__all__ = ["TenantContext", "TenantRepository"]
