from __future__ import annotations

import logging

from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.http_embedding import EmbeddingError, HttpEmbedder

logger = logging.getLogger(__name__)

_embedder = None


def get_embedder():
    """Return a cached embedder or ``None`` when it is not configured.

    The embedder is created lazily on first call so that importing this module
    never triggers network access. Construction only validates configuration;
    provider failures (service down, model missing) surface when text is
    embedded, so callers can decide between degrading and failing.
    """
    global _embedder
    if _embedder is not None:
        return _embedder
    try:
        _embedder = HttpEmbedder(
            base_url=config.EMBEDDING_BASE_URL,
            model_name=config.EMBEDDING_MODEL,
            embedding_dim=config.EMBEDDING_DIMENSION,
            query_prefix=config.EMBEDDING_QUERY_PREFIX,
            document_prefix=config.EMBEDDING_DOCUMENT_PREFIX,
            batch_size=config.EMBEDDING_BATCH_SIZE,
            timeout=config.EMBEDDING_TIMEOUT_SECONDS,
        )
        return _embedder
    except EmbeddingError as e:
        logger.warning(f"Embeddings are not available: {e}. Vector search is disabled.")
        return None


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    dot_product = sum(a * b for a, b in zip(v1, v2))
    norm_a = sum(a * a for a in v1) ** 0.5
    norm_b = sum(b * b for b in v2) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot_product / (norm_a * norm_b)
