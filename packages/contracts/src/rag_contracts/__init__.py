"""Shared domain contracts for the Enterprise RAG Platform.

Boundary rule: this package must stay dependency-light and never import
web frameworks, database drivers, vector SDKs, or ML/OCR libraries.
"""

from rag_contracts.envelope import (
    ChunkRecord,
    CitationRecord,
    DocumentStatus,
    MetadataEnvelope,
)
from rag_contracts.ids import (
    canonicalize_acl,
    compute_acl_hash,
    compute_content_hash,
    make_chunk_id,
    make_doc_id,
)
from rag_contracts.tenant import (
    CLASSIFICATION_RANK,
    Classification,
    TenantContext,
    classification_to_rank,
)

__all__ = [
    "CLASSIFICATION_RANK",
    "ChunkRecord",
    "CitationRecord",
    "Classification",
    "DocumentStatus",
    "MetadataEnvelope",
    "TenantContext",
    "canonicalize_acl",
    "classification_to_rank",
    "compute_acl_hash",
    "compute_content_hash",
    "make_chunk_id",
    "make_doc_id",
]
