"""Plane 2: Online serving API (latency-optimized).

Boundary rule: never import from `rag_ingest` or `rag_evals`.
"""

from collections.abc import Sequence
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
                (context.max_classification_rank, list(context.groups), limit, offset),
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
                (resource_id, context.max_classification_rank, list(context.groups)),
            ).fetchone()
            if row is None:
                return None
            return self._document_row(row)

    @staticmethod
    def _document_row(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "doc_id": row[0],
            "tenant_id": row[1],
            "title": row[2],
            "status": row[3],
            "active_version": row[4],
        }

    def _tenant_transaction(self, context: TenantContext) -> "_TenantTransaction":
        return _TenantTransaction(self._connection, context)


class _TenantTransaction:
    def __init__(self, connection: psycopg.Connection[Any], context: TenantContext) -> None:
        self._connection = connection
        self._context = context
        self._transaction = connection.transaction()
        self._previous_tenant = ""

    def __enter__(self) -> "_TenantTransaction":
        self._transaction.__enter__()
        self._previous_tenant = self._connection.execute(
            "SELECT current_setting('app.current_tenant_id', true)"
        ).fetchone()[0] or ""
        self._connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (self._context.tenant_id,),
        )
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> bool:
        try:
            self._connection.execute(
                "SELECT set_config('app.current_tenant_id', %s, true)",
                (self._previous_tenant,),
            )
        finally:
            return self._transaction.__exit__(exc_type, exc_value, traceback)


__all__ = ["TenantContext", "TenantScopedRepository"]
