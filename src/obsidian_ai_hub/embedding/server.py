"""Local HTTP embedding service.

Runs the shared embedding model (``config.EMBEDDING_MODEL``) in its own
process on loopback, so the Web server and the CLI keep no model weights while
still using the same vectors.

Two request shapes are served from the same model holder:

- ``POST /embed`` is the internal contract. Clients send
  ``{"model": ..., "input": [text, ...]}`` and receive raw, unnormalized
  ``{"embeddings": [[...], ...]}``; ``utils.http_embedding.HttpEmbedder``
  applies the task prefixes and the L2 normalization.
- ``POST /v1/embeddings`` / ``GET /v1/models`` are the OpenAI-compatible
  surface for other tools on this Mac. They return L2-normalized vectors in
  OpenAI's response shape. Task prefixes are deliberately *not* applied: a
  caller with its own vector store owns that choice and must keep it
  consistent within its own store. The requested model name is ignored and
  the configured model is echoed so a caller can record the fingerprint it
  actually got.

The model is loaded on first use and released again after
``config.EMBEDDING_IDLE_UNLOAD_SECONDS`` without a request, mirroring the STT
engine. Reloading a small ruri model takes a second or two, so an hour
without searches or syncs costs no resident memory.

The service binds the host and port of ``config.EMBEDDING_BASE_URL``; a
non-loopback bind is refused so the endpoint can never be exposed by accident.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import struct
import threading
import time
from contextlib import asynccontextmanager
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from obsidian_ai_hub.embedding.local_model import LocalEmbeddingModel
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.http_embedding import (
    is_loopback_host,
    unit_vector,
    validated_base_url,
)

logger = logging.getLogger(__name__)

REAPER_INTERVAL_SECONDS = 60
MODEL_OWNER = "obsidian-ai-hub"
_ENCODING_FORMATS = (None, "float", "base64")


class EmbedRequest(BaseModel):
    model: str
    input: list[str] | str


class EmbedResponse(BaseModel):
    embeddings: list[list[float]]


class OpenAIEmbeddingRequest(BaseModel):
    """OpenAI ``/v1/embeddings`` body.

    Token-id inputs (``list[list[int]]``) and ``dimensions`` truncation are not
    supported: the configured model embeds text at its native width. Both are
    rejected rather than silently ignored so a caller never stores vectors
    under a false assumption.
    """

    model: Optional[str] = None
    input: list[str] | str
    encoding_format: Optional[str] = None
    dimensions: Optional[int] = None
    user: Optional[str] = None


class OpenAIEmbeddingData(BaseModel):
    object: Literal["embedding"] = "embedding"
    index: int
    embedding: list[float] | str


class OpenAIEmbeddingUsage(BaseModel):
    prompt_tokens: int
    total_tokens: int


class OpenAIEmbeddingResponse(BaseModel):
    object: Literal["list"] = "list"
    data: list[OpenAIEmbeddingData]
    model: str
    usage: OpenAIEmbeddingUsage


class OpenAIModel(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str


class OpenAIModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[OpenAIModel]


def _encode_embedding(
    vector: list[float], encoding_format: Optional[str]
) -> list[float] | str:
    """Return the vector as floats, or OpenAI's base64 float32 encoding."""
    if encoding_format != "base64":
        return vector
    packed = struct.pack(f"<{len(vector)}f", *vector)
    return base64.b64encode(packed).decode("ascii")


def _estimate_tokens(texts: list[str]) -> int:
    """Rough ``usage`` numbers for the OpenAI response shape.

    The tokenizer belongs to the lazily loaded model; the field is
    informational, so a character-based approximation keeps it cheap and does
    not force a model load.
    """
    return sum(max(1, len(text) // 4) for text in texts)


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
    model_created = int(time.time())
    reported_unknown_models: set[str] = set()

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

    @app.post("/v1/embeddings", response_model=OpenAIEmbeddingResponse)
    def openai_embeddings(request: OpenAIEmbeddingRequest) -> OpenAIEmbeddingResponse:
        if request.dimensions is not None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{config.EMBEDDING_MODEL} does not support truncating the "
                    "embedding dimension; omit 'dimensions'"
                ),
            )
        if request.encoding_format not in _ENCODING_FORMATS:
            raise HTTPException(
                status_code=400,
                detail="encoding_format must be 'float' or 'base64'",
            )
        texts = [request.input] if isinstance(request.input, str) else request.input
        if not texts:
            raise HTTPException(status_code=400, detail="input must not be empty")
        if request.model and request.model != config.EMBEDDING_MODEL:
            # A tool may hardcode an arbitrary model name. Serve the configured
            # model and say so once per name instead of logging every request.
            if request.model not in reported_unknown_models:
                reported_unknown_models.add(request.model)
                logger.info(
                    "OpenAI-compatible client asked for model %r; serving %s",
                    request.model,
                    config.EMBEDDING_MODEL,
                )
        vectors = [unit_vector(vector) for vector in holder.encode(texts)]
        tokens = _estimate_tokens(texts)
        return OpenAIEmbeddingResponse(
            data=[
                OpenAIEmbeddingData(
                    index=index,
                    embedding=_encode_embedding(vector, request.encoding_format),
                )
                for index, vector in enumerate(vectors)
            ],
            model=config.EMBEDDING_MODEL,
            usage=OpenAIEmbeddingUsage(prompt_tokens=tokens, total_tokens=tokens),
        )

    @app.get("/v1/models", response_model=OpenAIModelList)
    def openai_models() -> OpenAIModelList:
        return OpenAIModelList(
            data=[
                OpenAIModel(
                    id=config.EMBEDDING_MODEL,
                    created=model_created,
                    owned_by=MODEL_OWNER,
                )
            ]
        )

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
