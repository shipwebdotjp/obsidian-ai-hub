"""Notebook source registration service (plan Phase 1 items 3-4).

This is the seam Phase 2 UI calls after a provider search: it records the
source identity, stores the excerpt in the application-owned content store,
and links both to the Notebook. Search results are only registered here when
the provider supplied a canonical key; a candidate without one is rejected
before anything is written.

The store module is imported at call time so this service stays a thin seam
and can be loaded while the Notebook store is being wired up.
"""

from __future__ import annotations

from importlib import import_module

from . import content_store
from .providers import SourceCandidate
from .vectorsearch_source import (
    VECTORSEARCH_PROVIDER_KIND,
    normalize_canonical_key,
)

_CONTEXT_POLICIES = frozenset({"manual", "retrievable"})


def register_web_extract_source(
    notebook_id: str,
    url: str,
    *,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Register a ``web_extract`` Source and its first full-text fetch job.

    The Source, Notebook membership, pending full-text Representation, and
    queued fetch job are created in one transaction so a user action cannot
    leave a registered URL without its automatic fetch job. If the same URL
    already has a ready full-text Representation, that content is reused and
    no new job is queued.
    """
    from obsidian_ai_hub.database import get_db_connection
    from obsidian_ai_hub.web_extract import normalize_web_url

    from . import fetch as notebook_fetch
    from . import representations

    from .providers.registry import WEB_EXTRACT_PROVIDER_KIND

    if not isinstance(notebook_id, str) or not notebook_id.strip():
        raise ValueError("notebook_id must be a non-empty string")
    notebook_id = notebook_id.strip()
    if context_policy not in _CONTEXT_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(_CONTEXT_POLICIES)}"
        )
    if title is not None and not isinstance(title, str):
        raise ValueError("title must be a string")
    display_title = (title or "").strip()
    if len(display_title) > 500:
        raise ValueError("title is too long (limit 500 characters)")
    canonical_url = normalize_web_url(url)

    store = import_module(".store", __package__)
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        source = store.add_source(
            WEB_EXTRACT_PROVIDER_KIND,
            canonical_url,
            normalized_url=canonical_url,
            title=display_title or None,
            language=None,
            metadata={"origin": WEB_EXTRACT_PROVIDER_KIND},
            conn=conn,
        )
        membership = store.add_notebook_source(
            notebook_id,
            source["source_id"],
            context_policy=context_policy,
            conn=conn,
        )
        rows = representations.list_representations(conn, source["source_id"])
        active = next(
            (
                row
                for row in rows
                if row["fetch_status"] in representations.ACTIVE_FETCH_STATUSES
            ),
            None,
        )
        ready = representations.ready_representation(
            conn, source["source_id"], kind="full_text"
        )
        job = None
        if active is not None or ready is None:
            job = notebook_fetch.enqueue_fetch(
                source["source_id"], actor="human", conn=conn
            )
            rows = representations.list_representations(conn, source["source_id"])
            representation = rows[0] if rows else None
        else:
            representation = ready
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {
        "source": source,
        "notebook_source": membership,
        "representation": representation,
        "fetch_job": job,
    }


def register_vectorsearch_result(
    notebook_id: str,
    candidate: SourceCandidate,
    *,
    context_policy: str = "retrievable",
) -> dict:
    """Register one vectorsearch result as an excerpt source in a Notebook.

    Validates the candidate first, stores the excerpt bytes, then performs
    ``store.add_source`` (idempotent on provider kind and canonical key),
    ``store.add_representation(kind='excerpt')``, and
    ``store.add_notebook_source``. Returns the three stored records.

    Writing content before the database rows means a store failure can only
    leave an unreferenced content-addressed file, which identical bytes reuse.
    The store calls themselves are sequential, not transactional:
    ``add_source`` is idempotent on ``(provider_kind, canonical_key)``, but a
    failure between ``add_representation`` and ``add_notebook_source`` leaves
    an excerpt row that a retry can duplicate unless the store deduplicates
    ``(source_id, kind, content_hash)``.
    """
    if not isinstance(notebook_id, str) or not notebook_id.strip():
        raise ValueError("notebook_id must be a non-empty string")
    notebook_id = notebook_id.strip()
    if context_policy not in _CONTEXT_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(_CONTEXT_POLICIES)}"
        )
    if not isinstance(candidate, SourceCandidate):
        raise ValueError("candidate must be a SourceCandidate")
    if candidate.provider_kind != VECTORSEARCH_PROVIDER_KIND:
        raise ValueError(
            f"expected a {VECTORSEARCH_PROVIDER_KIND} candidate, "
            f"got {candidate.provider_kind!r}"
        )
    if not candidate.canonical_key:
        raise ValueError("candidate has no canonical_key")
    try:
        normalized_key = normalize_canonical_key(candidate.canonical_key)
    except ValueError as exc:
        raise ValueError("candidate canonical_key is not normalized") from exc
    if normalized_key != candidate.canonical_key:
        raise ValueError("candidate canonical_key is not normalized")
    if not candidate.normalized_url:
        raise ValueError("candidate has no normalized_url")
    if not candidate.excerpt.strip():
        raise ValueError("candidate has no excerpt")

    store = import_module(".store", __package__)

    stored = content_store.put_bytes(
        candidate.excerpt.encode("utf-8"),
        suggest_name=f"{candidate.canonical_key}.txt",
    )

    source = store.add_source(
        candidate.provider_kind,
        candidate.canonical_key,
        normalized_url=candidate.normalized_url,
        title=candidate.title or None,
        language=candidate.language,
        metadata=dict(candidate.raw_metadata),
    )

    provider_metadata = dict(candidate.raw_metadata)
    if candidate.position_label:
        provider_metadata["position_label"] = candidate.position_label
    representation = store.add_representation(
        source["source_id"],
        "excerpt",
        content_hash=stored["content_hash"],
        content_path=stored["content_path"],
        provider_metadata=provider_metadata,
        status="ready",
    )

    notebook_source = store.add_notebook_source(
        notebook_id,
        source["source_id"],
        context_policy=context_policy,
    )
    return {
        "source": source,
        "representation": representation,
        "notebook_source": notebook_source,
    }
