"""Plane 1: Async ingestion and reconciliation worker (throughput-optimized).

Boundary rule: never import from `rag_api` or `rag_evals`.
"""

from typing import TYPE_CHECKING

from rag_ingest.chunking import MarkdownChunk, chunk_markdown, chunk_markdown_file
from rag_ingest.embeddings import OpenAICompatibleEmbeddingProvider, batch_embed
from rag_ingest.parsing import ParsedDocument, ParsedPage, normalize_text, parse_document
from rag_ingest.pipeline import IngestResult, build_chunks, ingest_document
from rag_ingest.storage import InMemoryObjectStore, ObjectStore, S3ObjectStore

if TYPE_CHECKING:
    from rag_ingest.worker import process_next_job


def __getattr__(name: str) -> object:
    if name == "process_next_job":
        from rag_ingest.worker import process_next_job

        return process_next_job
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "InMemoryObjectStore",
    "IngestResult",
    "MarkdownChunk",
    "ObjectStore",
    "OpenAICompatibleEmbeddingProvider",
    "ParsedDocument",
    "ParsedPage",
    "S3ObjectStore",
    "batch_embed",
    "build_chunks",
    "chunk_markdown",
    "chunk_markdown_file",
    "ingest_document",
    "normalize_text",
    "parse_document",
    "process_next_job",
]
