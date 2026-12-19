"""Thin Web service for the Notebook workspace API (plan Phase 2 items 1, 3).

Routes call these functions. Persistence stays in
:mod:`obsidian_ai_hub.notebooks.store`, source registration in
:mod:`obsidian_ai_hub.notebooks.service`, and Vault path validation in
:mod:`obsidian_ai_hub.web.services.vault`; this module only maps those results
to the HTTP-facing shapes and applies the Notebook gates.

Gates fixed here:

- **Archived Notebooks** accept reads but refuse writes (adding or changing
  sources, note links, new chats, the brief, and fetched passages). Removing a
  source or note link and unpinning a passage stay allowed, matching the
  store's "removal is always allowed" rule.
- **Vault references** are validated before anything is written: a Notebook
  default Vault must exist in the Registry, and a note link must be a
  contained, existing ``.md`` file.
- **Provider search never touches the network.** A payload loader must be
  injected with :func:`configure_vectorsearch_search`; without one the call
  refuses with :class:`VectorsearchNotConfigured` (HTTP 503).
- **Full-text fetch is the fetcher's contract, not this module's.** The
  enqueuer is injected with :func:`configure_notebook_fetch`; without one the
  route refuses with :class:`FetchNotConfigured` (HTTP 503). Progress is the
  Phase 0 :func:`notebooks.representations.build_progress` payload, and an
  injected job reader replaces the default "job id == pending representation
  id" resolution when the fetcher keeps its own job rows.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from obsidian_ai_hub.agents import store as agents_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.notebooks import content_store
from obsidian_ai_hub.notebooks import ingest as notebook_ingest
from obsidian_ai_hub.notebooks import representations as notebook_representations
from obsidian_ai_hub.notebooks import service as notebook_service
from obsidian_ai_hub.notebooks import store as notebook_store
from obsidian_ai_hub.notebooks.providers import SourceCandidate
from obsidian_ai_hub.notebooks.providers.registry import (
    MANUAL_PROVIDER_KIND,
    VECTORSEARCH_PROVIDER_KIND,
    capabilities_payload,
    registrable_provider_kinds,
)
from obsidian_ai_hub.notebooks.vectorsearch_source import (
    SearchPayloadLoader,
    VectorSearchProvider,
)
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.web.services.vault import validate_vault_file_ref

#: Notebook statuses accepted by the list filter.
NOTEBOOK_STATUSES = frozenset({"active", "archive"})
#: Provider kinds accepted by the candidate registration endpoint. `manual`
#: is the human-entered URL/reference source; `pasted_text` is ingest-only
#: and has its own endpoint instead of arriving as a search candidate.
SOURCE_PROVIDER_KINDS = registrable_provider_kinds()
#: Context policies accepted for source memberships. ``pinned`` arrived with
#: Phase 5; the store still refuses it until a brief or pin exists.
SOURCE_CONTEXT_POLICIES = frozenset({"manual", "retrievable", "pinned"})
#: New registrations stay manual/retrievable: ``pinned`` is a later decision
#: for a source that already has passages to choose from.
SOURCE_REGISTER_POLICIES = frozenset({"manual", "retrievable"})

_provider: VectorSearchProvider | None = None

#: ``(notebook_id, source_id) -> {"job_id": ..., "state": ...}``. The full-text
#: fetcher owns queueing; it injects its bridge with
#: :func:`configure_notebook_fetch`, the same seam ``provider-search`` uses.
FetchEnqueuer = Callable[[str, str], dict]
#: ``(notebook_id, job_id) -> progress payload``. Without an injected reader
#: the job id is the pending ``representation_id`` (see
#: :func:`_default_fetch_job_reader`).
FetchJobReader = Callable[[str, str], dict]

_fetch_enqueuer: FetchEnqueuer | None = None
_fetch_job_reader: FetchJobReader | None = None

logger = logging.getLogger(__name__)


class NotebookArchived(ValueError):
    """The Notebook is archived and the requested write is refused."""


class VectorsearchNotConfigured(RuntimeError):
    """No vectorsearch payload loader is configured for this process."""


class FetchNotConfigured(RuntimeError):
    """No full-text fetch enqueuer is configured for this process."""


class WebExtractNotConfigured(RuntimeError):
    """Tavily Web Extract is not configured or externally blocked."""


# ---------------------------------------------------------------------------
# Provider seam
# ---------------------------------------------------------------------------


def configure_vectorsearch_search(
    base_url: str, search_loader: SearchPayloadLoader
) -> None:
    """Inject the payload loader used by ``provider-search``.

    Phase 2 ships no external invocation: production leaves this unconfigured
    and the endpoint answers 503. Tests (or a later phase that owns the real
    invocation) inject a loader that returns an already-fetched JSON payload.
    """
    global _provider
    _provider = VectorSearchProvider(base_url=base_url, search_loader=search_loader)


def reset_vectorsearch_search() -> None:
    """Remove the injected provider so ``provider-search`` refuses again."""
    global _provider
    _provider = None


# ---------------------------------------------------------------------------
# Full-text fetch seam
# ---------------------------------------------------------------------------


def configure_notebook_fetch(
    enqueuer: FetchEnqueuer,
    job_reader: FetchJobReader | None = None,
) -> None:
    """Inject the full-text fetch enqueuer (and optional job reader).

    The fetch module owns the queue, provider call, and worker claim; this Web
    layer only checks the Notebook gates and forwards. Nothing here guesses the
    fetcher's internals: production leaves this unconfigured and the fetch
    route answers 503 until the fetcher registers itself, exactly like the
    Phase 2 provider-search seam.
    """
    global _fetch_enqueuer, _fetch_job_reader
    _fetch_enqueuer = enqueuer
    _fetch_job_reader = job_reader


def reset_notebook_fetch() -> None:
    """Remove the fetch bridge so the fetch routes refuse again."""
    global _fetch_enqueuer, _fetch_job_reader
    _fetch_enqueuer = None
    _fetch_job_reader = None


# ---------------------------------------------------------------------------
# Shape helpers
# ---------------------------------------------------------------------------


def _representation_summary(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {
        "representation_id": row["representation_id"],
        "kind": row["representation_kind"],
        "status": row["fetch_status"],
    }


def _source_item(row: dict) -> dict:
    representations = row.get("representations") or []
    # ``list_representations`` returns newest first; the detail item shows the
    # current one and its status. Phase 5 adds versions to a separate reader.
    return {
        "notebook_source_id": row["notebook_source_id"],
        "source": row["source"],
        "representation": _representation_summary(representations[0])
        if representations
        else None,
        "capabilities": capabilities_payload(row["source"]["provider_kind"]),
        "context_policy": row["context_policy"],
        "added_at": row["added_at"],
    }


def _note_item(row: dict) -> dict:
    return {
        "notebook_note_id": row["notebook_note_id"],
        "vault_id": row["vault_id"],
        "relative_path": row["relative_path"],
        "display_name": row["display_name"],
        "context_policy": row["context_policy"],
        "added_at": row["added_at"],
    }


def _candidate_payload(candidate: SourceCandidate) -> dict:
    return {
        "provider_kind": candidate.provider_kind,
        "canonical_key": candidate.canonical_key,
        "normalized_url": candidate.normalized_url or None,
        "title": candidate.title or None,
        "language": candidate.language,
        "excerpt": candidate.excerpt or None,
        "position_label": candidate.position_label or None,
        # Phase 5: present only when the provider can name an indexed passage.
        "passage_id": candidate.passage_id or None,
    }


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


def _require_notebook(notebook_id: str) -> dict:
    notebook = notebook_store.get_notebook(notebook_id)
    if notebook is None:
        raise FileNotFoundError(f"notebook not found: {notebook_id}")
    return notebook


def _notebook_payload(notebook: dict) -> dict:
    """Attach the Phase 5 brief to a Notebook row for the API.

    ``brief`` is read by its own store query (see ``store.get_notebook_brief``)
    so the Phase 1 notebook column list is unchanged; every Notebook response
    that carries the row goes through here to keep the field consistent.
    """
    if "brief" in notebook:
        return notebook
    brief = notebook_store.get_notebook_brief(notebook["notebook_id"])
    return {**notebook, "brief": brief}


def _require_active_notebook(notebook_id: str) -> dict:
    notebook = _require_notebook(notebook_id)
    if notebook["status"] != notebook_store.NOTEBOOK_STATUS_ACTIVE:
        raise NotebookArchived(f"notebook is archived: {notebook_id}")
    return notebook


def _validated_vault_id(vault_id: str | None) -> str | None:
    """Return the stripped Vault id, or raise for a non-existent Vault."""
    if vault_id is None:
        return None
    if not isinstance(vault_id, str) or not vault_id.strip():
        raise ValueError("vault id must be a non-empty string")
    cleaned = vault_id.strip()
    config.resolve_vault_descriptor(cleaned)
    return cleaned


def _require_membership(notebook_id: str, notebook_source_id: str) -> None:
    active_ids = {
        row["notebook_source_id"]
        for row in notebook_store.list_notebook_sources(notebook_id)
    }
    if notebook_source_id not in active_ids:
        raise FileNotFoundError(
            f"notebook source not found: {notebook_source_id}"
        )


def _require_note(notebook_id: str, notebook_note_id: str) -> None:
    active_ids = {
        row["notebook_note_id"]
        for row in notebook_store.list_notebook_notes(notebook_id)
    }
    if notebook_note_id not in active_ids:
        raise FileNotFoundError(f"notebook note not found: {notebook_note_id}")


# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------


def list_notebooks(status: str | None = None) -> dict:
    if status is not None and status not in NOTEBOOK_STATUSES:
        raise ValueError(f"status must be one of {sorted(NOTEBOOK_STATUSES)}")
    items = notebook_store.list_notebooks(status)
    counts = notebook_store.list_notebook_member_counts()
    briefs = notebook_store.list_notebook_briefs()
    for item in items:
        item.update(
            counts.get(
                item["notebook_id"],
                {"source_count": 0, "note_count": 0, "chat_count": 0},
            )
        )
        item["brief"] = briefs.get(item["notebook_id"], "")
    return {"items": items, "total": len(items)}


def create_notebook(
    name: str,
    description: str | None = None,
    default_vault_id: str | None = None,
    default_note_dir: str | None = None,
) -> dict:
    vault_id = _validated_vault_id(default_vault_id)
    notebook = notebook_store.create_notebook(
        name,
        description=description,
        default_vault_id=vault_id,
        default_note_dir=default_note_dir,
    )
    return {"notebook": _notebook_payload(notebook)}


def get_notebook_detail(notebook_id: str) -> dict:
    detail = notebook_store.get_notebook_detail(notebook_id)
    notebook = {**detail["notebook"], "brief": detail["brief"]}
    return {
        "notebook": notebook,
        "sources": [_source_item(row) for row in detail["sources"]],
        "notes": [_note_item(row) for row in detail["notes"]],
        "chats": notebook_store.list_notebook_sessions(notebook_id),
        "pinned_passages": detail["pinned_passages"],
    }


def set_brief(notebook_id: str, brief: str) -> dict:
    """Store the per-turn Notebook brief (``''`` clears it)."""
    _require_active_notebook(notebook_id)
    notebook = notebook_store.set_notebook_brief(notebook_id, brief)
    return {"notebook": notebook}


def update_notebook(notebook_id: str, **fields: Any) -> dict:
    """Apply the caller's explicit PATCH fields (omitted fields stay put)."""
    _require_notebook(notebook_id)
    if "default_vault_id" in fields:
        fields["default_vault_id"] = _validated_vault_id(fields["default_vault_id"])
    notebook = notebook_store.update_notebook(notebook_id, **fields)
    return {"notebook": _notebook_payload(notebook)}


def archive_notebook(notebook_id: str) -> dict:
    _require_notebook(notebook_id)
    archived = notebook_store.archive_notebook(notebook_id)
    return {"notebook": _notebook_payload(archived)}


def unarchive_notebook(notebook_id: str) -> dict:
    _require_notebook(notebook_id)
    return {
        "notebook": _notebook_payload(notebook_store.unarchive_notebook(notebook_id))
    }


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def list_sources(notebook_id: str) -> dict:
    _require_notebook(notebook_id)
    rows = notebook_store.list_notebook_sources(notebook_id)
    return {"items": [_source_item(row) for row in rows]}


def get_source_content(notebook_id: str, notebook_source_id: str) -> dict:
    """Return the readable content of one active Notebook Source.

    The newest ready representation is used (a ready full text wins over an
    excerpt). Indexed full-text passages are returned for reading and pinning;
    an excerpt or an unindexed full text falls back to its stored body text.
    Reading stays allowed for archived Notebooks.
    """
    _require_notebook(notebook_id)
    memberships = notebook_store.list_notebook_sources(notebook_id)
    membership = next(
        (
            row
            for row in memberships
            if row["notebook_source_id"] == notebook_source_id
        ),
        None,
    )
    if membership is None:
        raise FileNotFoundError(
            f"notebook source not found: {notebook_source_id}"
        )
    source_id = membership["source_id"]
    conn = get_db_connection()
    try:
        ready = notebook_representations.ready_representation(conn, source_id)
        passages = (
            notebook_store.list_representation_passages(
                ready["representation_id"], conn=conn
            )
            if ready is not None
            and ready.get("representation_kind") == "full_text"
            else []
        )
    finally:
        conn.close()

    body: str | None = None
    if ready is not None and not passages:
        content_path = ready.get("content_rel_path")
        if isinstance(content_path, str) and content_path.strip():
            try:
                body = content_store.read_text(content_path)
            except (OSError, ValueError) as exc:
                raise FileNotFoundError(
                    "stored representation content is unreadable"
                ) from exc

    return {
        "notebook_source_id": notebook_source_id,
        "representation": _representation_summary(ready),
        "body": body,
        "passages": [
            {
                "passage_id": passage["passage_id"],
                "ordinal": passage["ordinal"],
                "position_label": passage["position_label"],
                "text": passage["text"],
            }
            for passage in passages
        ],
    }


def _manual_canonical_key(candidate: dict) -> str:
    """Derive a manual source's identity from the caller's input string.

    A human-entered source has no provider identity, so the normalized URL is
    the canonical key; without one, the first non-empty input string stands in
    (explicit key, title, or excerpt). Display text never becomes identity for
    the vectorsearch provider; this rule applies to ``manual`` only.
    """
    for field in ("canonical_key", "normalized_url", "title", "excerpt"):
        value = candidate.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise ValueError(
        "manual candidate needs a canonical_key, normalized_url, title, or excerpt"
    )


def _register_manual_source(
    notebook_id: str, candidate: dict, context_policy: str
) -> dict:
    """Store a human-entered URL/reference source without fetching anything."""
    canonical_key = _manual_canonical_key(candidate)
    excerpt = (candidate.get("excerpt") or "").strip()
    position_label = (candidate.get("position_label") or "").strip()
    provider_metadata = {"position_label": position_label} if position_label else {}
    source = notebook_store.add_source(
        MANUAL_PROVIDER_KIND,
        canonical_key,
        normalized_url=(candidate.get("normalized_url") or "").strip() or None,
        title=candidate.get("title") or None,
        language=candidate.get("language"),
    )
    if excerpt:
        stored = content_store.put_bytes(
            excerpt.encode("utf-8"), suggest_name="manual-source.txt"
        )
        representation = notebook_store.add_representation(
            source["source_id"],
            "excerpt",
            content_hash=stored["content_hash"],
            content_path=stored["content_path"],
            provider_metadata=provider_metadata,
        )
    else:
        representation = notebook_store.add_representation(
            source["source_id"], "reference", provider_metadata=provider_metadata
        )
    membership = notebook_store.add_notebook_source(
        notebook_id, source["source_id"], context_policy=context_policy
    )
    return {
        "source": source,
        "representation": representation,
        "notebook_source": membership,
    }


def _register_vectorsearch_source(
    notebook_id: str, candidate: dict, context_policy: str
) -> dict:
    canonical_key = candidate.get("canonical_key")
    if not isinstance(canonical_key, str) or not canonical_key.strip():
        raise ValueError("candidate canonical_key is required")
    normalized_url = candidate.get("normalized_url") or ""
    if not normalized_url:
        # Identity is the provider key, so the URL is re-derived from it. The
        # injected provider carries the base URL; without one the candidate is
        # rejected before anything is written.
        if _provider is None:
            raise ValueError(
                "candidate normalized_url is required when vectorsearch "
                "is not configured"
            )
        normalized_url = _provider.canonical_url(canonical_key)
    source_candidate = SourceCandidate(
        provider_kind=VECTORSEARCH_PROVIDER_KIND,
        canonical_key=canonical_key,
        normalized_url=normalized_url,
        title=candidate.get("title") or "",
        language=candidate.get("language"),
        excerpt=candidate.get("excerpt") or "",
        position_label=candidate.get("position_label") or "",
    )
    return notebook_service.register_vectorsearch_result(
        notebook_id, source_candidate, context_policy=context_policy
    )


def register_source(
    notebook_id: str,
    candidate: dict,
    context_policy: str = "retrievable",
) -> dict:
    _require_active_notebook(notebook_id)
    if context_policy not in SOURCE_REGISTER_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(SOURCE_REGISTER_POLICIES)}"
        )
    provider_kind = candidate.get("provider_kind")
    if provider_kind not in SOURCE_PROVIDER_KINDS:
        raise ValueError(
            f"provider_kind must be one of {sorted(SOURCE_PROVIDER_KINDS)}"
        )
    if provider_kind == MANUAL_PROVIDER_KIND:
        result = _register_manual_source(notebook_id, candidate, context_policy)
    elif provider_kind == VECTORSEARCH_PROVIDER_KIND:
        result = _register_vectorsearch_source(
            notebook_id, candidate, context_policy
        )
    else:
        raise ValueError(
            f"provider_kind {provider_kind!r} has no candidate registration handler"
        )
    return {
        "source": result["source"],
        "representation": _representation_summary(result["representation"]),
        "notebook_source": result["notebook_source"],
    }


def ingest_pasted_text(
    notebook_id: str,
    text: str,
    *,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Ingest user-pasted text as a ready full-text Source in this Notebook."""
    _require_active_notebook(notebook_id)
    if context_policy not in SOURCE_REGISTER_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(SOURCE_REGISTER_POLICIES)}"
        )
    result = notebook_ingest.ingest_pasted_text(
        notebook_id,
        text,
        title=title,
        context_policy=context_policy,
    )
    return {
        "source": result["source"],
        "representation": _representation_summary(result["representation"]),
        "notebook_source": result["notebook_source"],
    }


def ingest_uploaded_file(
    notebook_id: str,
    data: bytes,
    filename: str,
    *,
    media_type: str | None = None,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Extract and ingest a user-uploaded TXT/MD/PDF/DOCX file."""
    _require_active_notebook(notebook_id)
    if context_policy not in SOURCE_REGISTER_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(SOURCE_REGISTER_POLICIES)}"
        )
    result = notebook_ingest.ingest_uploaded_file(
        notebook_id,
        data,
        filename,
        media_type=media_type,
        title=title,
        context_policy=context_policy,
    )
    return {
        "source": result["source"],
        "representation": _representation_summary(result["representation"]),
        "notebook_source": result["notebook_source"],
    }


def add_web_extract_source(
    notebook_id: str,
    url: str,
    *,
    title: str | None = None,
    context_policy: str = "retrievable",
) -> dict:
    """Register a Web URL and enqueue its first full-text extraction job."""
    from obsidian_ai_hub.web_extract import WebExtractError, ensure_web_extract_configured

    _require_active_notebook(notebook_id)
    if context_policy not in SOURCE_REGISTER_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(SOURCE_REGISTER_POLICIES)}"
        )
    try:
        ensure_web_extract_configured()
    except WebExtractError as exc:
        if exc.code in ("provider_not_configured", "external_access_blocked"):
            raise WebExtractNotConfigured(exc.message) from exc
        raise
    result = notebook_service.register_web_extract_source(
        notebook_id,
        url,
        title=title,
        context_policy=context_policy,
    )
    job = result.get("fetch_job")
    fetch_job_payload = None
    if job is not None:
        fetch_job_payload = {
            "job_id": job["job_id"],
            "source_id": result["source"]["source_id"],
            "state": notebook_representations.STATUS_PENDING,
        }
    return {
        "source": result["source"],
        "representation": _representation_summary(result.get("representation")),
        "notebook_source": result["notebook_source"],
        "fetch_job": fetch_job_payload,
    }


def update_source_policy(
    notebook_id: str, notebook_source_id: str, context_policy: str
) -> dict:
    _require_active_notebook(notebook_id)
    if context_policy not in SOURCE_CONTEXT_POLICIES:
        raise ValueError(
            f"context_policy must be one of {sorted(SOURCE_CONTEXT_POLICIES)}"
        )
    _require_membership(notebook_id, notebook_source_id)
    membership = notebook_store.update_notebook_source_policy(
        notebook_source_id, context_policy
    )
    return {"notebook_source": membership}


def remove_source(notebook_id: str, notebook_source_id: str) -> dict:
    # Removal stays allowed on an archived Notebook: it only sets removed_at
    # and never deletes the Source row or its cached representation.
    _require_notebook(notebook_id)
    _require_membership(notebook_id, notebook_source_id)
    return {"notebook_source": notebook_store.remove_notebook_source(notebook_source_id)}


def provider_search(notebook_id: str, query: str, k: int = 10) -> dict:
    _require_active_notebook(notebook_id)
    if _provider is None:
        raise VectorsearchNotConfigured("vectorsearch not configured")
    candidates = _provider.search(query, limit=k)
    return {
        "items": [_candidate_payload(candidate) for candidate in candidates],
        "provider": VECTORSEARCH_PROVIDER_KIND,
    }


# ---------------------------------------------------------------------------
# Pinned passages
# ---------------------------------------------------------------------------


def _preview(text: str | None) -> str:
    body = text or ""
    cap = notebook_store.PINNED_PASSAGE_PREVIEW_CHARS
    return body if len(body) <= cap else f"{body[:cap]}…"


def _pin_item(row: dict) -> dict:
    return {
        "passage_id": row["passage_id"],
        "source_id": row["source_id"],
        "source_title": row.get("source_title"),
        "position_label": row.get("position_label"),
        "text": _preview(row.get("text")),
        "added_at": row["added_at"],
    }


def pin_passage(notebook_id: str, passage_id: str) -> dict:
    """Pin a passage whose Source is an active member of this Notebook."""
    _require_active_notebook(notebook_id)
    row = notebook_store.pin_passage(notebook_id, passage_id)
    return {"pin": _pin_item(row)}


def unpin_passage(notebook_id: str, passage_id: str) -> dict:
    """Unpin a passage; a pin that was not there is reported as not removed."""
    _require_notebook(notebook_id)
    return notebook_store.unpin_passage(notebook_id, passage_id)


# ---------------------------------------------------------------------------
# Full-text fetch
# ---------------------------------------------------------------------------


def _active_source_ids(notebook_id: str) -> set[str]:
    return {
        row["source_id"]
        for row in notebook_store.list_notebook_sources(notebook_id)
    }


def enqueue_fetch(notebook_id: str, source_id: str) -> dict:
    """Queue a full-text fetch for one active Source of an active Notebook.

    The fetcher owns the queue; this only applies the Notebook gates (active
    Notebook, active membership) so a client cannot fetch a Source it never
    added. An archived Notebook is refused with :class:`NotebookArchived`.
    """
    _require_active_notebook(notebook_id)
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("source_id must be a non-empty string")
    if source_id not in _active_source_ids(notebook_id):
        raise FileNotFoundError(f"notebook source not found: {source_id}")
    if _fetch_enqueuer is None:
        raise FetchNotConfigured("full-text fetch is not configured")
    payload = _fetch_enqueuer(notebook_id, source_id) or {}
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        raise RuntimeError("fetch enqueuer returned no job_id")
    return {
        "job_id": job_id,
        "source_id": source_id,
        "state": payload.get("state") or notebook_representations.STATUS_PENDING,
    }


def _default_fetch_job_reader(notebook_id: str, job_id: str) -> dict:
    """Resolve a job id as the pending full-text representation id.

    This is the contract the fetcher can adopt without extra plumbing: the
    enqueuer returns the ``representation_id`` it created, and progress comes
    from :func:`notebooks.representations.build_progress`. An injected job
    reader replaces it when the fetcher keeps its own job rows.
    """
    conn = get_db_connection()
    try:
        representation = notebook_representations.get_representation(conn, job_id)
        if representation is None:
            raise FileNotFoundError(f"fetch job not found: {job_id}")
        if representation["source_id"] not in _active_source_ids(notebook_id):
            raise FileNotFoundError(f"fetch job not found: {job_id}")
        progress = notebook_representations.build_progress(
            conn, representation["source_id"]
        )
    finally:
        conn.close()
    return {"job_id": job_id, **progress}


def get_fetch_job(notebook_id: str, job_id: str) -> dict:
    """Return the progress payload of one queued fetch."""
    _require_notebook(notebook_id)
    reader = _fetch_job_reader or _default_fetch_job_reader
    return reader(notebook_id, job_id)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------


def list_notes(notebook_id: str) -> dict:
    _require_notebook(notebook_id)
    rows = notebook_store.list_notebook_notes(notebook_id)
    return {"items": [_note_item(row) for row in rows]}


def add_note(
    notebook_id: str,
    vault_id: str,
    relative_path: str,
    display_name: str | None = None,
    context_policy: str | None = None,
) -> dict:
    _require_active_notebook(notebook_id)
    if context_policy is not None and context_policy != "manual":
        raise ValueError("context_policy must be 'manual' for notebook notes")
    # Validates containment, the Markdown-only rule, and existence without
    # reading the body; the Vault file itself is never modified.
    normalized_path = validate_vault_file_ref(relative_path, vault_id)
    note = notebook_store.add_notebook_note(
        notebook_id, vault_id, normalized_path, display_name
    )
    return {"note": _note_item(note)}


def remove_note(notebook_id: str, notebook_note_id: str) -> dict:
    _require_notebook(notebook_id)
    _require_note(notebook_id, notebook_note_id)
    note = notebook_store.remove_notebook_note(notebook_note_id)
    return {"note": _note_item(note)}


# ---------------------------------------------------------------------------
# Chats
# ---------------------------------------------------------------------------


def list_chats(notebook_id: str) -> dict:
    _require_notebook(notebook_id)
    return {"items": notebook_store.list_notebook_sessions(notebook_id)}


def create_chat(
    notebook_id: str, agent_id: str, title: str | None = None
) -> dict:
    """Create a Notebook-bound Agent session and return its row.

    The Agent store owns session creation (``source='notebook'``); binding is a
    separate write here so ``create_session`` keeps its existing signature.
    An unknown agent is refused by the Agent store before anything is written.
    """
    _require_active_notebook(notebook_id)
    session = agents_store.create_session(
        agent_id, title=title, source="notebook"
    )
    try:
        bound = notebook_store.bind_session_to_notebook(
            session["session_id"], notebook_id
        )
    except Exception:
        # A failed bind must not leave a session that neither the Notebook nor
        # the chat history lists. Remove the row this call just created, then
        # re-raise the original failure.
        try:
            agents_store.delete_session(session["session_id"])
        except Exception:
            logger.exception(
                "failed to remove unbound notebook session %s",
                session["session_id"],
            )
        raise
    return {"session": bound}
