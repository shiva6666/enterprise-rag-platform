"""Plane 1: Async ingestion and reconciliation worker (throughput-optimized).

Boundary rule: never import from `rag_api` or `rag_evals`.
"""

from rag_ingest.chunking import MarkdownChunk, chunk_markdown, chunk_markdown_file

__all__ = ["MarkdownChunk", "chunk_markdown", "chunk_markdown_file"]
