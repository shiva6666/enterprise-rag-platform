"""Plane 2: Online serving API (latency-optimized).

Boundary rule: never import from `rag_ingest` or `rag_evals`.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg

from rag_contracts import TenantContext


class TenantScopedRepository:
    """Database access wrapper that always establishes transaction-local tenant scope."""

    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self._connection = connection

    def list(
        self,
        context: TenantContext,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[dict[str, Any]]:
        with self._tenant_transaction(context):
            rows = self._connection.execute(
                """
                SELECT doc_id, tenant_id, title, status, active_version
                FROM documents
                WHERE classification_rank <= %s
                  AND (cardinality(acl) = 0 OR acl && %s::text[])
                ORDER BY updated_at DESC
                LIMIT %s OFFSET %s
                """,
                (
                    context.max_classification_rank,
                    list(context.effective_principals),
                    limit,
                    offset,
                ),
            ).fetchall()
            return [self._document_row(row) for row in rows]

    def get(self, context: TenantContext, *, resource_id: str) -> dict[str, Any] | None:
        with self._tenant_transaction(context):
            row = self._connection.execute(
                """
                SELECT doc_id, tenant_id, title, status, active_version
                FROM documents
                WHERE doc_id = %s
                  AND classification_rank <= %s
                  AND (cardinality(acl) = 0 OR acl && %s::text[])
                """,
                (resource_id, context.max_classification_rank, list(context.effective_principals)),
            ).fetchone()
            if row is None:
                return None
            return self._document_row(row)

    def execute(
        self,
        context: TenantContext,
        statement: str,
        params: Sequence[Any] = (),
    ) -> int:
        """Execute a tenant-scoped write and return the affected-row count."""
        with self._tenant_transaction(context):
            return self._connection.execute(statement, params).rowcount

    @staticmethod
    def _document_row(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "doc_id": row[0],
            "tenant_id": row[1],
            "title": row[2],
            "status": row[3],
            "active_version": row[4],
        }

    @contextmanager
    def _tenant_transaction(self, context: TenantContext) -> Iterator[None]:
        if not isinstance(context, TenantContext):
            raise TypeError(
                f"TenantScopedRepository requires a TenantContext, got {type(context).__name__}"
            )
        with self._connection.transaction():
            prev_row = self._connection.execute(
                "SELECT current_setting('app.current_tenant_id', true)"
            ).fetchone()
            previous_tenant = prev_row[0] if prev_row and prev_row[0] else ""
            self._connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (context.tenant_id,),
            )
            yield
            # On normal exit, restore prior scope for nested transactions; on exception,
            # transaction/savepoint rollback automatically reverts SET LOCAL without running
            # SQL on an aborted transaction.
            self._connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (previous_tenant,),
            )


__all__ = ["TenantContext", "TenantScopedRepository"]
