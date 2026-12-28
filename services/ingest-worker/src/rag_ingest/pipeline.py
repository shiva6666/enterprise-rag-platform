"""End-to-end Phase 1 ingestion pipeline (validate -> parse -> chunk -> embed -> index)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

import psycopg

from rag_contracts import (
    ChunkRecord,
    Classification,
    DocumentStatus,
    EmbeddingProvider,
    MetadataEnvelope,
    TenantContext,
    canonicalize_acl,
    classification_to_rank,
    compute_acl_hash,
    compute_content_hash,
    make_chunk_id,
    make_doc_id,
    validate_upload,
)
from rag_ingest.chunking import chunk_markdown
from rag_ingest.embeddings import batch_embed
from rag_ingest.parsing import ParsedDocument, parse_document
from rag_ingest.storage import ObjectStore


@dataclass(frozen=True, slots=True)
class IngestResult:
    doc_id: str
    version: str
    raw_object_uri: str
    parsed_object_uri: str
    chunk_count: int
    embedding_model: str
    embedding_version: str
    status: DocumentStatus


def estimate_tokens(text: str) -> int:
    """Fast heuristic token estimate (~4 chars/token) until model tokenizer is wired in Phase 2."""
    return max(1, math.ceil(len(text) / 4))


def format_pgvector(values: list[float]) -> str:
    """Format float vector as pgvector literal string `[0.1,0.2,...]`."""
    return "[" + ",".join(f"{v:.7f}" for v in values) + "]"


def build_chunks(
    parsed: ParsedDocument,
    envelope: MetadataEnvelope,
    *,
    title: str,
    max_chars: int = 1800,
    overlap_chars: int = 180,
) -> tuple[ChunkRecord, ...]:
    """Chunk each parsed page using structure-aware Markdown chunking + title context prefix."""
    records: list[ChunkRecord] = []
    cls_rank = classification_to_rank(envelope.classification)
    title_prefix = f"Document: {title}"

    for page in parsed.pages:
        page_chunks = chunk_markdown(
            page.text,
            max_chars=max(200, max_chars - len(title_prefix) - 2),
            overlap_chars=overlap_chars,
        )
        for chunk in page_chunks:
            enriched_text = f"{title_prefix}\n\n{chunk.text}"
            idx = len(records)
            records.append(
                ChunkRecord(
                    chunk_id=make_chunk_id(envelope.doc_id, envelope.version, idx),
                    doc_id=envelope.doc_id,
                    doc_version=envelope.version,
                    chunk_index=idx,
                    text=enriched_text,
                    token_count=estimate_tokens(enriched_text),
                    content_hash=compute_content_hash(enriched_text),
                    tenant_id=envelope.tenant_id,
                    acl=envelope.acl,
                    classification_rank=cls_rank,
                    section_heading=" > ".join(chunk.heading_path) or None,
                    page_number=page.page_number,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                )
            )
    return tuple(records)


def ingest_document(
    connection: psycopg.Connection[Any],
    object_store: ObjectStore,
    embedder: EmbeddingProvider,
    context: TenantContext,
    *,
    source_id: str,
    external_source_id: str,
    filename: str,
    raw_bytes: bytes,
    title: str | None = None,
    version: str = "v1",
    acl: tuple[str, ...] | list[str] = (),
    classification: Classification = Classification.INTERNAL,
    source_url: str | None = None,
    max_chars: int = 1800,
    overlap_chars: int = 180,
) -> IngestResult:
    """Validate, persist raw & parsed artifacts, chunk, embed, and atomically activate."""
    if not isinstance(context, TenantContext):
        raise TypeError(f"Expected TenantContext, got {type(context).__name__}")

    validated = validate_upload(filename, raw_bytes)
    canon_acl = canonicalize_acl(acl)
    acl_hash = compute_acl_hash(canon_acl)
    doc_id = make_doc_id(context.tenant_id, source_id, external_source_id)

    # 1. Persist raw source bytes to object store BEFORE touching DB (write order invariant).
    raw_key = f"{context.tenant_id}/{doc_id}/{version}/raw{validated.extension}"
    raw_uri = object_store.put_bytes(raw_key, raw_bytes, content_type=validated.mime_type)

    # 2. Parse & normalize Unicode NFC; persist parsed artifact.
    parsed = parse_document(raw_bytes, mime_type=validated.mime_type, filename=validated.filename)
    resolved_title = (title or parsed.title or validated.filename).strip()
    parsed_key = f"{context.tenant_id}/{doc_id}/{version}/parsed.json"
    parsed_bytes = json.dumps(parsed.to_dict(), ensure_ascii=False).encode("utf-8")
    parsed_uri = object_store.put_bytes(parsed_key, parsed_bytes, content_type="application/json")

    envelope = MetadataEnvelope(
        doc_id=doc_id,
        version=version,
        version_seq=1,
        source_id=source_id,
        external_source_id=external_source_id,
        source_url=source_url,
        content_hash=validated.content_hash,
        tenant_id=context.tenant_id,
        acl=canon_acl,
        acl_hash=acl_hash,
        classification=classification,
    )

    # 3. Structure-aware chunking with page numbers & deterministic IDs.
    chunks = build_chunks(
        parsed,
        envelope,
        title=resolved_title,
        max_chars=max_chars,
        overlap_chars=overlap_chars,
    )
    if not chunks:
        raise ValueError(f"No extractable text found in {validated.filename!r}")

    # 4. Batch embed with backoff & dimension verification.
    vectors = batch_embed(embedder, [chunk.text for chunk in chunks])

    # 5. Persist metadata, chunks + vectors, and flip active version atomically under RLS.
    _persist_and_activate(
        connection,
        context,
        envelope=envelope,
        title=resolved_title,
        mime_type=validated.mime_type,
        byte_size=validated.byte_size,
        raw_uri=raw_uri,
        parsed_uri=parsed_uri,
        chunks=chunks,
        vectors=vectors,
        embedding_model=embedder.model_name,
        embedding_version=embedder.model_version,
        embedding_dim=embedder.dimensions,
    )

    return IngestResult(
        doc_id=doc_id,
        version=version,
        raw_object_uri=raw_uri,
        parsed_object_uri=parsed_uri,
        chunk_count=len(chunks),
        embedding_model=embedder.model_name,
        embedding_version=embedder.model_version,
        status=DocumentStatus.INDEXED,
    )


def _persist_and_activate(
    connection: psycopg.Connection[Any],
    context: TenantContext,
    *,
    envelope: MetadataEnvelope,
    title: str,
    mime_type: str,
    byte_size: int,
    raw_uri: str,
    parsed_uri: str,
    chunks: tuple[ChunkRecord, ...],
    vectors: list[list[float]],
    embedding_model: str,
    embedding_version: str,
    embedding_dim: int,
) -> None:
    with connection.transaction():
        connection.execute(
            "SELECT set_config('app.current_tenant_id', %s, true)",
            (context.tenant_id,),
        )
        connection.execute(
            """
            INSERT INTO sources (source_id, tenant_id, source_system, display_name, secret_ref)
            VALUES (%s, %s, 'upload', %s, 'local/upload')
            ON CONFLICT (tenant_id, source_id) DO NOTHING
            """,
            (envelope.source_id, context.tenant_id, envelope.source_id),
        )
        connection.execute(
            """
            INSERT INTO documents (
                doc_id, tenant_id, source_id, external_source_id, source_url,
                title, active_version, status, classification, acl, acl_hash, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (tenant_id, doc_id) DO UPDATE SET
                title = EXCLUDED.title,
                source_url = COALESCE(EXCLUDED.source_url, documents.source_url),
                classification = EXCLUDED.classification,
                acl = EXCLUDED.acl,
                acl_hash = EXCLUDED.acl_hash,
                updated_at = now()
            """,
            (
                envelope.doc_id,
                context.tenant_id,
                envelope.source_id,
                envelope.external_source_id,
                envelope.source_url,
                title,
                envelope.version,
                DocumentStatus.EMBEDDING.value,
                envelope.classification.value,
                list(envelope.acl),
                envelope.acl_hash,
            ),
        )
        connection.execute(
            """
            INSERT INTO document_versions (
                doc_id, version, tenant_id, content_hash, mime_type,
                byte_size, raw_object_uri, parsed_object_uri, status, chunk_count
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (tenant_id, doc_id, version) DO UPDATE SET
                content_hash = EXCLUDED.content_hash,
                mime_type = EXCLUDED.mime_type,
                byte_size = EXCLUDED.byte_size,
                raw_object_uri = EXCLUDED.raw_object_uri,
                parsed_object_uri = EXCLUDED.parsed_object_uri,
                status = EXCLUDED.status,
                chunk_count = EXCLUDED.chunk_count,
                failed_stage = NULL,
                last_error_code = NULL
            """,
            (
                envelope.doc_id,
                envelope.version,
                context.tenant_id,
                envelope.content_hash,
                mime_type,
                byte_size,
                raw_uri,
                parsed_uri,
                DocumentStatus.EMBEDDING.value,
                len(chunks),
            ),
        )

        # Upsert chunks idempotently; DB BEFORE trigger derives authoritative ACL/classification.
        for chunk, vector in zip(chunks, vectors, strict=True):
            connection.execute(
                """
                INSERT INTO chunks (
                    chunk_id, tenant_id, doc_id, doc_version, parent_chunk_id,
                    chunk_index, is_active, section_heading, page_number,
                    char_start, char_end, token_count, text,
                    acl, classification_rank,
                    embedding_model, embedding_version, embedding_dim, embedding
                )
                VALUES (
                    %s, %s, %s, %s, %s,
                    %s, false, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s,
                    %s, %s, %s, %s::vector
                )
                ON CONFLICT (tenant_id, chunk_id) DO UPDATE SET
                    section_heading = EXCLUDED.section_heading,
                    page_number = EXCLUDED.page_number,
                    char_start = EXCLUDED.char_start,
                    char_end = EXCLUDED.char_end,
                    token_count = EXCLUDED.token_count,
                    text = EXCLUDED.text,
                    embedding_model = EXCLUDED.embedding_model,
                    embedding_version = EXCLUDED.embedding_version,
                    embedding_dim = EXCLUDED.embedding_dim,
                    embedding = EXCLUDED.embedding
                """,
                (
                    chunk.chunk_id,
                    context.tenant_id,
                    chunk.doc_id,
                    chunk.doc_version,
                    chunk.parent_chunk_id,
                    chunk.chunk_index,
                    chunk.section_heading,
                    chunk.page_number,
                    chunk.char_start,
                    chunk.char_end,
                    chunk.token_count,
                    chunk.text,
                    list(chunk.acl),
                    chunk.classification_rank,
                    embedding_model,
                    embedding_version,
                    embedding_dim,
                    format_pgvector(vector),
                ),
            )

        # Atomic version activation: new version becomes visible; older versions deactivated.
        connection.execute(
            """
            UPDATE chunks
               SET is_active = (doc_version = %s)
             WHERE tenant_id = %s AND doc_id = %s
            """,
            (envelope.version, context.tenant_id, envelope.doc_id),
        )
        connection.execute(
            """
            UPDATE document_versions
               SET status = CASE WHEN version = %s THEN 'INDEXED' ELSE 'SUPERSEDED' END,
                   indexed_at = CASE WHEN version = %s THEN now() ELSE indexed_at END
             WHERE tenant_id = %s AND doc_id = %s
               AND (version = %s OR status = 'INDEXED')
            """,
            (
                envelope.version,
                envelope.version,
                context.tenant_id,
                envelope.doc_id,
                envelope.version,
            ),
        )
        connection.execute(
            """
            UPDATE documents
               SET active_version = %s,
                   status = 'INDEXED',
                   updated_at = now()
             WHERE tenant_id = %s AND doc_id = %s
            """,
            (envelope.version, context.tenant_id, envelope.doc_id),
        )
