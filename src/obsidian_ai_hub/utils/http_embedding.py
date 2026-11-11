"""HTTP client for the local embedding service.

Both the Vault index and the generic retrieval index share one embedding
model. It runs in a separate local service (``obsidian_ai_hub.embedding_server``)
so the Web process never imports torch/transformers or holds model weights.

Vectors are L2-normalized here. The Vault index ranks by L2 distance, so unit
vectors rank exactly like cosine similarity; the retrieval collection uses
cosine space and compares ``1 - distance`` against a similarity threshold, so
the normalization keeps both indexes on the same scale regardless of where the
vectors were produced.
"""

from __future__ import annotations

import ipaddress
import logging
import math
from typing import Optional
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

EMBED_PATH = "/embed"
DEFAULT_BATCH_SIZE = 16


class EmbeddingError(RuntimeError):
    """The embedding provider failed or returned an unusable response."""


def is_loopback_host(host: str) -> bool:
    """Return True for ``localhost`` and loopback IP literals."""
    normalized = host.strip().lower().rstrip(".")
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def validated_base_url(raw: str) -> str:
    """Return the endpoint to call, rejecting unsafe configuration early.

    Plain HTTP is only accepted for loopback: sending notes to a remote
    endpoint over an unencrypted connection is never implicit.
    """
    value = str(raw or "").strip()
    if not value:
        raise EmbeddingError("embedding base_url is not configured")
    try:
        parts = urlsplit(value)
    except ValueError:
        raise EmbeddingError("embedding base_url is not a valid URL") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise EmbeddingError("embedding base_url must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None:
        raise EmbeddingError("embedding base_url must not contain credentials")
    if parts.query or parts.fragment:
        raise EmbeddingError("embedding base_url must not contain a query or fragment")
    try:
        parts.port
    except ValueError:
        raise EmbeddingError("embedding base_url has an invalid port") from None
    if parts.scheme == "http" and not is_loopback_host(parts.hostname):
        raise EmbeddingError(
            "embedding base_url must use HTTPS unless it points to loopback"
        )
    return value.rstrip("/")


def unit_vector(values: list[float]) -> list[float]:
    """Return *values* scaled to unit length.

    Shared with the embedding service, whose OpenAI-compatible surface returns
    normalized vectors.
    """
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0:
        raise EmbeddingError("embedding provider returned a zero vector")
    return [value / norm for value in values]


class HttpEmbedder:
    """Sync embedder compatible with ``md-hybrid-search``'s Embedder protocol."""

    def __init__(
        self,
        *,
        base_url: str,
        model_name: str,
        embedding_dim: int,
        query_prefix: str = "",
        document_prefix: str = "",
        batch_size: int = DEFAULT_BATCH_SIZE,
        timeout: float = 60.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        if not str(model_name or "").strip():
            raise EmbeddingError("embedding model is not configured")
        if int(embedding_dim) <= 0:
            raise EmbeddingError("embedding dimension must be positive")
        self.base_url = validated_base_url(base_url)
        self.model_name = str(model_name)
        self.embedding_dim = int(embedding_dim)
        self.query_prefix = query_prefix or ""
        self.document_prefix = document_prefix or ""
        self.batch_size = max(1, int(batch_size))
        self.timeout = float(timeout)
        self._transport = transport

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed(list(texts), self.document_prefix)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], self.query_prefix)[0]

    def _embed(self, texts: list[str], prefix: str) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = [
                f"{prefix}{text}" for text in texts[start : start + self.batch_size]
            ]
            vectors.extend(self._request(batch))
        return vectors

    def _request(self, batch: list[str]) -> list[list[float]]:
        payload: dict[str, object] = {"model": self.model_name, "input": batch}
        timeout = httpx.Timeout(self.timeout, connect=min(10.0, self.timeout))
        try:
            with httpx.Client(
                timeout=timeout,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                response = client.post(f"{self.base_url}{EMBED_PATH}", json=payload)
        except httpx.TimeoutException as exc:
            raise EmbeddingError(f"embedding endpoint timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise EmbeddingError(f"embedding endpoint unavailable: {exc}") from exc

        if response.status_code >= 300:
            # Provider bodies are not logged: a remote service could echo text
            # fragments back into the log.
            raise EmbeddingError(f"embedding provider returned {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise EmbeddingError("embedding provider returned invalid JSON") from exc
        embeddings = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(embeddings, list) or len(embeddings) != len(batch):
            raise EmbeddingError("embedding provider returned an unexpected payload")

        vectors: list[list[float]] = []
        for vector in embeddings:
            if not isinstance(vector, list):
                raise EmbeddingError(
                    "embedding provider returned an unexpected payload"
                )
            try:
                values = [float(value) for value in vector]
            except (TypeError, ValueError) as exc:
                raise EmbeddingError(
                    "embedding provider returned an unexpected payload"
                ) from exc
            if len(values) != self.embedding_dim:
                raise EmbeddingError(
                    "embedding dimension mismatch: "
                    f"expected {self.embedding_dim}, got {len(values)}"
                )
            vectors.append(unit_vector(values))
        return vectors
