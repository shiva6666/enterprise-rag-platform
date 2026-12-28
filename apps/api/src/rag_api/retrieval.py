"""Pre-filtered dense vector retrieval over pgvector (HNSW iterative scan + RLS)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg

from rag_contracts import EmbeddingProvider, TenantContext


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    doc_version: str
    title: str
    section_heading: str | None
    page_number: int | None
    source_url: str | None
    updated_at: str | None
    text: str
    similarity: float


def _format_pgvector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in values) + "]"


def dense_retrieve(
    connection: psycopg.Connection[Any],
    embedder: EmbeddingProvider,
    context: TenantContext,
    query: str,
    *,
    top_k: int = 8,
    min_similarity: float = 0.05,
) -> list[RetrievedChunk]:
    """Run tenant- & ACL-pre-filtered cosine search inside Postgres pgvector.

    Security invariant (Diagram 2/3 §C): ALL tenancy, ACL, classification, active-version,
    and embedding-model predicates are pushed INTO SQL BEFORE `LIMIT`.
    """
    if not isinstance(context, TenantContext):
        raise TypeError(f"Expected TenantContext, got {type(context).__name__}")
    if not query.strip():
        return []

    q_vec = _format_pgvector(embedder.embed_query(query))

    with connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (context.tenant_id,),
        )
        # pgvector 0.8+: keep traversing HNSW under selective ACL filters instead of starving top-K.
        connection.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        rows = connection.execute(
            """
            SELECT c.chunk_id, c.doc_id, c.doc_version, d.title,
                   c.section_heading, c.page_number, d.source_url,
                   d.updated_at::text, c.text,
                   1 - (c.embedding <=> %s::vector) AS similarity
            FROM chunks AS c
            JOIN documents AS d
              ON d.tenant_id = c.tenant_id AND d.doc_id = c.doc_id
            WHERE c.is_active = true
              AND d.status = 'INDEXED'
              AND c.doc_version = d.active_version
              AND c.embedding IS NOT NULL
              AND c.embedding_model = %s
              AND c.embedding_version = %s
              AND c.embedding_dim = %s
              AND c.classification_rank <= %s
              AND (cardinality(c.acl) = 0 OR c.acl && %s::text[])
              AND d.classification_rank <= %s
              AND (cardinality(d.acl) = 0 OR d.acl && %s::text[])
            ORDER BY c.embedding <=> %s::vector
            LIMIT %s
            """,
            (
                q_vec,
                embedder.model_name,
                embedder.model_version,
                embedder.dimensions,
                context.max_classification_rank,
                list(context.effective_principals),
                context.max_classification_rank,
                list(context.effective_principals),
                q_vec,
                top_k,
            ),
        ).fetchall()

    results: list[RetrievedChunk] = []
    for row in rows:
        sim = float(row[9])
        if sim < min_similarity:
            continue
        results.append(
            RetrievedChunk(
                chunk_id=row[0],
                doc_id=row[1],
                doc_version=row[2],
                title=row[3],
                section_heading=row[4],
                page_number=row[5],
                source_url=row[6],
                updated_at=row[7],
                text=row[8],
                similarity=sim,
            )
        )
    return results
