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


def register_vectorsearch_result(
    notebook_id: str,
    candidate: SourceCandidate,
    *,
    context_policy: str = "manual",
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
