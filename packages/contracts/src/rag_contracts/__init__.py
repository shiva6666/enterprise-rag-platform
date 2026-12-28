"""Shared domain contracts for the Enterprise RAG Platform.

Boundary rule: this package must stay dependency-light and never import
web frameworks, database drivers, vector SDKs, or ML/OCR libraries.
"""

from rag_contracts.embeddings import (
    EMBEDDING_DIM,
    DeterministicHashEmbeddingProvider,
    EmbeddingProvider,
    l2_normalize,
)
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
from rag_contracts.upload_validation import (
    DEFAULT_MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    FileValidationError,
    ValidatedFile,
    validate_upload,
)

__all__ = [
    "CLASSIFICATION_RANK",
    "DEFAULT_MAX_FILE_BYTES",
    "EMBEDDING_DIM",
    "SUPPORTED_EXTENSIONS",
    "ChunkRecord",
    "CitationRecord",
    "Classification",
    "DeterministicHashEmbeddingProvider",
    "DocumentStatus",
    "EmbeddingProvider",
    "FileValidationError",
    "MetadataEnvelope",
    "TenantContext",
    "ValidatedFile",
    "canonicalize_acl",
    "classification_to_rank",
    "compute_acl_hash",
    "compute_content_hash",
    "l2_normalize",
    "make_chunk_id",
    "make_doc_id",
    "validate_upload",
]
