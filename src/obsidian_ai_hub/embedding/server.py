"""Local HTTP embedding service.

Runs the shared embedding model (``config.EMBEDDING_MODEL``) in its own
process on loopback, so the Web server and the CLI keep no model weights while
still using the same vectors. Clients call ``POST /embed`` with
``{"model": ..., "input": [text, ...]}`` and receive
``{"embeddings": [[...], ...]}``.

The service binds the host and port of ``config.EMBEDDING_BASE_URL``; a
non-loopback bind is refused so the endpoint can never be exposed by accident.
"""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from typing import Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from obsidian_ai_hub.embedding.local_model import LocalEmbeddingModel
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.http_embedding import is_loopback_host, validated_base_url

logger = logging.getLogger(__name__)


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


def create_app(model: Optional[LocalEmbeddingModel] = None) -> FastAPI:
    """Build the ASGI app. ``model`` is injectable for tests."""
    state: dict[str, object] = {"model": model, "lock": threading.Lock()}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state["model"] is None:
            state["model"] = build_model()
            logger.info(
                "embedding model loaded: %s (%s, %s dims)",
                config.EMBEDDING_MODEL,
                config.EMBEDDING_SERVER_DEVICE,
                config.EMBEDDING_DIMENSION,
            )
        yield

    app = FastAPI(title="obsidian-ai-hub embeddings", lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "model": config.EMBEDDING_MODEL,
            "loaded": state["model"] is not None,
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
        loaded = state["model"]
        if loaded is None:
            raise HTTPException(status_code=503, detail="embedding model not loaded")
        with state["lock"]:
            vectors = loaded.encode(texts)  # type: ignore[union-attr]
        return EmbedResponse(embeddings=vectors)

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
