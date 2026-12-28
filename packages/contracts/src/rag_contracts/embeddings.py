"""Pure-stdlib embedding contract and deterministic local embedding provider.

Zero ML/SDK dependencies live here so both `rag-ingest` and `rag-api` can share
the exact same vector dimension invariant and local dev/CI vector space without
crossing plane boundaries.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

EMBEDDING_DIM = 1024
_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Interface implemented by local and hosted embedding providers (ADR-0005)."""

    @property
    def model_name(self) -> str: ...

    @property
    def model_version(self) -> str: ...

    @property
    def dimensions(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def l2_normalize(vector: Sequence[float]) -> list[float]:
    """Return unit-length vector (makes cosine similarity equal to dot product)."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return [0.0 for _ in vector]
    return [v / norm for v in vector]


def _feature_hash_embed(text: str, *, prefix: str, dimensions: int) -> list[float]:
    """Signed feature-hashing vector over word unigrams, bigrams, and char n-grams."""
    if dimensions <= 0:
        raise ValueError("dimensions must be positive")
    vec = [0.0] * dimensions
    normalized = text.lower()
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return vec

    def add_feature(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(f"{prefix}:{feature}".encode(), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * weight

    for token in tokens:
        add_feature(f"w:{token}", 2.0)
        # Character 4-grams provide mild robustness to morphology / typos.
        if len(token) >= 4:
            for i in range(len(token) - 3):
                add_feature(f"c4:{token[i : i + 4]}", 0.35)
    for i in range(len(tokens) - 1):
        add_feature(f"b:{tokens[i]}_{tokens[i + 1]}", 1.25)

    return l2_normalize(vec)


class DeterministicHashEmbeddingProvider:
    """Zero-network, deterministic 1024-d L2-normalized embedder for local dev and CI.

    Note: this is a lexical/subword feature-hash baseline so Phase 1 runs end-to-end
    without external API keys. Swap via config to `OpenAICompatibleEmbeddingProvider`
    (or self-hosted BGE-M3) for true semantic retrieval.
    """

    def __init__(
        self,
        *,
        dimensions: int = EMBEDDING_DIM,
        model_name: str = "deterministic-hash",
        model_version: str = "v1",
    ) -> None:
        if dimensions != EMBEDDING_DIM:
            raise ValueError(f"Expected EMBEDDING_DIM={EMBEDDING_DIM}, got {dimensions}")
        self._dimensions = dimensions
        self._model_name = model_name
        self._model_version = model_version

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def model_version(self) -> str:
        return self._model_version

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        # Use shared feature space so lexical overlap aligns between queries & docs.
        return [
            _feature_hash_embed(text, prefix="rag", dimensions=self._dimensions)
            for text in texts
        ]

    def embed_query(self, text: str) -> list[float]:
        return _feature_hash_embed(text, prefix="rag", dimensions=self._dimensions)
