"""Local HTTP embedding service.

Runs the shared embedding model (``config.EMBEDDING_MODEL``) in its own
process on loopback, so the Web server and the CLI keep no model weights while
still using the same vectors. Clients call ``POST /embed`` with
``{"model": ..., "input": [text, ...]}`` and receive
``{"embeddings": [[...], ...]}``.

The model is loaded on first use and released again after
``config.EMBEDDING_IDLE_UNLOAD_SECONDS`` without a request, mirroring the STT
engine. Reloading a small ruri model takes a second or two, so an hour
without searches or syncs costs no resident memory.

The service binds the host and port of ``config.EMBEDDING_BASE_URL``; a
non-loopback bind is refused so the endpoint can never be exposed by accident.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from obsidian_ai_hub.embedding.local_model import LocalEmbeddingModel
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.http_embedding import is_loopback_host, validated_base_url

logger = logging.getLogger(__name__)

REAPER_INTERVAL_SECONDS = 60


class EmbedRequest(BaseModel):
    model: str
    input: list[str] | str


class EmbedResponse(BaseModel):
    embeddings: list[list[float]]


def build_model() -> LocalEmbeddingModel:
    model = LocalEmbeddingModel(
        config.EMBEDDING_MODEL,
        device=config.EMBEDDING_SERVER_DEVICE,
        local_files_only=config.EMBEDDING_LOCAL_FILES_ONLY,
        batch_size=config.EMBEDDING_SERVER_BATCH_SIZE,
    )
    if model.dimension != config.EMBEDDING_DIMENSION:
        raise RuntimeError(
            "embedding dimension mismatch: "
            f"config says {config.EMBEDDING_DIMENSION}, "
            f"model {config.EMBEDDING_MODEL} returns {model.dimension}"
        )
    return model


def _release_device_cache() -> None:
    """Return MPS memory to the system after unloading, when available."""
    try:
        import torch
    except ImportError:  # pragma: no cover - torch ships with the service deps
        return
    try:
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:  # noqa: BLE001 - cache release is best effort
        logger.debug("Failed to release MPS cache", exc_info=True)


class EmbeddingModelHolder:
    """Lazily loaded model with idle unload.

    One lock guards load, inference, and unload, so the reaper never frees the
    model while a request is using it and two requests never load two copies.
    """

    def __init__(self, model: Optional[LocalEmbeddingModel] = None) -> None:
        self._lock = threading.Lock()
        self._model = model
        self._last_used = time.monotonic() if model is not None else 0.0

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def _load(self) -> LocalEmbeddingModel:
        if self._model is None:
            logger.info(
                "Loading embedding model %s (first use)", config.EMBEDDING_MODEL
            )
            self._model = build_model()
            logger.info(
                "embedding model loaded: %s (%s, %s dims)",
                config.EMBEDDING_MODEL,
                config.EMBEDDING_SERVER_DEVICE,
                config.EMBEDDING_DIMENSION,
            )
        self._last_used = time.monotonic()
        return self._model

    def encode(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            model = self._load()
            try:
                return model.encode(texts)
            finally:
                self._last_used = time.monotonic()

    def unload_if_idle(self, idle_seconds: int) -> bool:
        """Release the model when no request used it for *idle_seconds*.

        The lock is tried non-blocking: while an inference runs the reaper
        must not wait, and the next tick will retry.
        """
        if idle_seconds <= 0:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self._model is None:
                return False
            if time.monotonic() - self._last_used < idle_seconds:
                return False
            self._model = None
            _release_device_cache()
            logger.info("Unloaded idle embedding model %s", config.EMBEDDING_MODEL)
            return True
        finally:
            self._lock.release()

    def release(self) -> None:
        """Drop the model immediately (used by tests and shutdown)."""
        with self._lock:
            self._model = None
            _release_device_cache()


async def _reaper_loop(holder: EmbeddingModelHolder) -> None:
    while True:
        await asyncio.sleep(REAPER_INTERVAL_SECONDS)
        try:
            holder.unload_if_idle(int(config.EMBEDDING_IDLE_UNLOAD_SECONDS))
        except Exception:  # noqa: BLE001 - the reaper must outlive one failure
            logger.warning("Embedding idle unload failed", exc_info=True)


def create_app(model: Optional[LocalEmbeddingModel] = None) -> FastAPI:
    """Build the ASGI app. ``model`` is injectable for tests."""
    holder = EmbeddingModelHolder(model)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        reaper = asyncio.create_task(_reaper_loop(holder))
        try:
            yield
        finally:
            reaper.cancel()
            try:
                await reaper
            except asyncio.CancelledError:
                pass
            holder.release()

    app = FastAPI(title="obsidian-ai-hub embeddings", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "model": config.EMBEDDING_MODEL,
            "loaded": holder.loaded,
        }

    @app.post("/embed", response_model=EmbedResponse)
    def embed(request: EmbedRequest) -> EmbedResponse:
        if request.model != config.EMBEDDING_MODEL:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"unknown model; the service only serves {config.EMBEDDING_MODEL}"
                ),
            )
        texts = [request.input] if isinstance(request.input, str) else request.input
        return EmbedResponse(embeddings=holder.encode(texts))

    return app


def bind_address() -> tuple[str, int]:
    """Return the loopback ``(host, port)`` the service should listen on."""
    parts = urlsplit(validated_base_url(config.EMBEDDING_BASE_URL))
    host = parts.hostname or "127.0.0.1"
    if not is_loopback_host(host):
        raise RuntimeError(
            "embedding server only binds loopback; "
            f"config.EMBEDDING_BASE_URL points at {host}"
        )
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return host, port


def main() -> None:
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    host, port = bind_address()
    uvicorn.run(create_app(), host=host, port=port, log_level="info")
