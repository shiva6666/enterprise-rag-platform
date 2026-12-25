"""Core document lifecycle, metadata envelope, chunk, and citation DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from rag_contracts.tenant import Classification


class DocumentStatus(StrEnum):
    DISCOVERED = "DISCOVERED"
    INGESTING = "INGESTING"
    PROCESSING = "PROCESSING"
    CHUNKING = "CHUNKING"
    EMBEDDING = "EMBEDDING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"
    RETRYING = "RETRYING"
    DELETED = "DELETED"
    SUPERSEDED = "SUPERSEDED"


@dataclass(frozen=True, slots=True)
class MetadataEnvelope:
    """Header carried through every ingestion stage."""

    doc_id: str
    version: str
    version_seq: int
    source_id: str
    external_source_id: str
    source_url: str | None
    content_hash: str
    tenant_id: str
    acl: tuple[str, ...]
    acl_hash: str
    classification: Classification


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    """Canonical chunk record stored in metadata and search indexes."""

    chunk_id: str
    doc_id: str
    doc_version: str
    chunk_index: int
    text: str
    token_count: int
    content_hash: str
    tenant_id: str
    acl: tuple[str, ...]
    classification_rank: int
    section_heading: str | None = None
    page_number: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    parent_chunk_id: str | None = None


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """Provenance record bound strictly to a retrieved chunk."""

    marker: str
    chunk_id: str
    doc_id: str
    source_version: str
    title: str
    excerpt: str
    section_heading: str | None = None
    page_number: int | None = None
    updated_at: str | None = None
    source_url: str | None = None
