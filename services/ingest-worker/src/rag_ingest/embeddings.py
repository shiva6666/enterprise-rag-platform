"""Batch embedding service with exponential backoff and dimension/version enforcement."""

from __future__ import annotations

import random
import time
from collections.abc import Sequence

import httpx

from rag_contracts import EMBEDDING_DIM, EmbeddingProvider, l2_normalize


class OpenAICompatibleEmbeddingProvider:
    """HTTP client compatible with OpenAI, Voyage, LiteLLM, vLLM, or Ollama `/v1/embeddings`."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_name: str,
        model_version: str = "v1",
        dimensions: int = EMBEDDING_DIM,
        timeout_seconds: float = 30.0,
    ) -> None:
        if dimensions != EMBEDDING_DIM:
            raise ValueError(f"Expected EMBEDDING_DIM={EMBEDDING_DIM}, got {dimensions}")
        self._endpoint = f"{base_url.rstrip('/')}/embeddings"
        self._api_key = api_key
        self._model_name = model_name
        self._model_version = model_version
        self._dimensions = dimensions
        self._timeout = timeout_seconds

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
        if not texts:
            return []
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload = {
            "model": self._model_name,
            "input": list(texts),
            "dimensions": self._dimensions,
        }
        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(self._endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()["data"]
        ordered = sorted(data, key=lambda item: item["index"])
        return [l2_normalize(item["embedding"]) for item in ordered]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


def batch_embed(
    provider: EmbeddingProvider,
    texts: Sequence[str],
    *,
    batch_size: int = 64,
    max_retries: int = 4,
    base_delay_seconds: float = 0.25,
) -> list[list[float]]:
    """Embed texts in batches with jittered exponential backoff and strict dimension checks."""
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        attempt = 0
        while True:
            try:
                batch_vectors = provider.embed_documents(batch)
                break
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                retryable = not isinstance(exc, httpx.HTTPStatusError) or (
                    exc.response.status_code in {429, 500, 502, 503, 504}
                )
                if not retryable or attempt >= max_retries:
                    raise
                delay = base_delay_seconds * (2**attempt) * (0.5 + random.random() * 0.5)
                time.sleep(delay)
                attempt += 1

        if len(batch_vectors) != len(batch):
            raise RuntimeError(
                f"Embedding count mismatch: sent {len(batch)}, got {len(batch_vectors)}"
            )
        for vec in batch_vectors:
            if len(vec) != provider.dimensions:
                raise RuntimeError(
                    f"Embedding dimension mismatch: expected {provider.dimensions}, got {len(vec)}"
                )
            vectors.append(l2_normalize(vec))
    return vectors
