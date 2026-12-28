"""Query-side embedding provider client matching the live index model/version/dimension."""

from __future__ import annotations

from collections.abc import Sequence

import httpx

from rag_contracts import (
    EMBEDDING_DIM,
    DeterministicHashEmbeddingProvider,
    EmbeddingProvider,
    l2_normalize,
)


class OpenAICompatibleQueryEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_name: str,
        model_version: str = "v1",
        dimensions: int = EMBEDDING_DIM,
        timeout_seconds: float = 15.0,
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


def build_query_embedder(
    *,
    base_url: str,
    api_key: str,
    model_name: str,
    model_version: str,
) -> EmbeddingProvider:
    if base_url:
        return OpenAICompatibleQueryEmbedder(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            model_version=model_version,
        )
    return DeterministicHashEmbeddingProvider()
