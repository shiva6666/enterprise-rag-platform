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
        with self._connection.transaction():
            self._set_tenant(context)
            rows = self._connection.execute(
                """
                SELECT doc_id, tenant_id, title, status, active_version
                FROM documents
                ORDER BY updated_at DESC
                LIMIT %s OFFSET %s
                """,
                (limit, offset),
            ).fetchall()
            return [
                {
                    "doc_id": row[0],
                    "tenant_id": row[1],
                    "title": row[2],
                    "status": row[3],
                    "active_version": row[4],
                }
                for row in rows
            ]

    def get(self, context: TenantContext, *, resource_id: str) -> dict[str, Any] | None:
        with self._connection.transaction():
            self._set_tenant(context)
            row = self._connection.execute(
                """
                SELECT doc_id, tenant_id, title, status, active_version
                FROM documents
                WHERE doc_id = %s
                """,
                (resource_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "doc_id": row[0],
                "tenant_id": row[1],
                "title": row[2],
                "status": row[3],
                "active_version": row[4],
            }

    def execute(
        self,
        context: TenantContext,
        sql: str,
        params: tuple[object, ...] = (),
    ) -> Any:
        with self._connection.transaction():
            self._set_tenant(context)
            return self._connection.execute(sql, params)

    def _set_tenant(self, context: TenantContext) -> None:
        self._connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (context.tenant_id,),
        )


__all__ = ["TenantContext", "TenantScopedRepository"]
