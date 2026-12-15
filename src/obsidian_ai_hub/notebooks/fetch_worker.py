"""Resident worker for Notebook full-text fetch jobs.

``fetch.run_fetch`` owns one job's claim/validation/content-store/state-machine
contract. This module supplies the missing resident loop that:

1. recovers stale ``running`` jobs,
2. claims queued jobs and selects a Provider-specific fetch loader,
3. runs ``fetch.run_fetch``, and
4. indexes the newly ready ``full_text`` Representation into passages/FTS/
   retrieval catalog after a successful fetch.

The worker is not started in test mode; tests call
:func:`process_queued_fetch_jobs` directly with injected fake loaders.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

import anyio

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import fetch, passages, representations
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.notebooks.providers.registry import WEB_EXTRACT_PROVIDER_KIND

logger = logging.getLogger(__name__)

FetchLoader = Callable[[SourceCandidate], Any]

_injected_loaders: dict[str, FetchLoader] = {}


def configure_fetch_loader(provider_kind: str, loader: FetchLoader | None) -> None:
    """Register an explicit loader for tests or external Provider wiring."""
    if loader is None:
        _injected_loaders.pop(provider_kind, None)
        return
    if not callable(loader):
        raise TypeError("fetch loader must be callable")
    _injected_loaders[provider_kind] = loader


def reset_fetch_loaders() -> None:
    _injected_loaders.clear()


def _default_loader(provider_kind: str) -> FetchLoader | None:
    if provider_kind == WEB_EXTRACT_PROVIDER_KIND:
        from .web_extract_source import WebExtractProvider

        return WebExtractProvider().fetch_full_text
    return None


def _loader_for(provider_kind: str) -> FetchLoader | None:
    return _injected_loaders.get(provider_kind) or _default_loader(provider_kind)


def _missing_loader(source: SourceCandidate):
    raise fetch.FetchValidationError(
        "provider_fetch_unavailable",
        f"no fetch loader is configured for provider {source.provider_kind!r}",
    )


def _index_ready_representation(source_id: str) -> None:
    conn = get_db_connection()
    try:
        progress = representations.build_progress(conn, source_id)
    finally:
        conn.close()
    representation_id = progress.get("ready_representation_id")
    if not representation_id:
        logger.warning("Fetch completed without a ready representation: %s", source_id)
        return
    try:
        if passages.count_passages(representation_id) == 0:
            passages.index_representation(representation_id)
    except Exception:
        # The ready representation and content cache are already published;
        # leave them for inspection and let a later re-fetch retry indexing.
        logger.exception(
            "Failed to index fetched Notebook representation %s",
            representation_id,
        )


def process_queued_fetch_jobs(*, max_jobs: int = 10) -> int:
    """Process up to *max_jobs* queued fetch jobs and return the count handled."""
    if isinstance(max_jobs, bool) or not isinstance(max_jobs, int) or max_jobs <= 0:
        raise ValueError("max_jobs must be a positive integer")
    jobs = fetch.list_queued_fetch_jobs(limit=max_jobs)
    processed = 0
    for job in jobs:
        loader = _loader_for(job["provider_kind"]) or _missing_loader
        result = fetch.run_fetch(job["job_id"], loader=loader)
        processed += 1
        if result.get("status") == fetch.JOB_STATUS_DONE:
            _index_ready_representation(job["source_id"])
    return processed


@asynccontextmanager
async def notebook_fetch_worker_lifespan(
    *, interval_seconds: float = 2.0, max_jobs_per_tick: int = 10
) -> AsyncIterator[None]:
    """Run the Notebook fetch worker in the production Web app lifespan."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")

    async def _loop() -> None:
        while True:
            try:
                await anyio.to_thread.run_sync(fetch.recover_stale_fetches)
                while True:
                    processed = await anyio.to_thread.run_sync(
                        lambda: process_queued_fetch_jobs(
                            max_jobs=max_jobs_per_tick
                        )
                    )
                    if processed == 0:
                        break
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Notebook fetch worker tick failed")
            await asyncio.sleep(interval_seconds)

    task = asyncio.create_task(_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
