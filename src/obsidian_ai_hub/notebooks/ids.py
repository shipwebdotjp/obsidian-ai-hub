"""Opaque server-generated identifiers for the Notebook domain.

Clients never choose Notebook identifiers and never resolve an object from its
display name or URL. Every row gets a random, prefixed id that is stable for
its lifetime; re-adding a removed membership issues a new id (see
:mod:`obsidian_ai_hub.notebooks.store`).

The prefixes are part of the public API shape, so they are fixed here:

===============  =========================================
Prefix           Object
===============  =========================================
``nb_``          Notebook
``src_``         Source
``rep_``         Source representation version
``nbs_``         Notebook ↔ Source membership
``nbn_``         Notebook ↔ Vault note link
``psg_``         Passage extracted from a source representation
===============  =========================================
"""

from __future__ import annotations

import secrets

#: Public id prefixes, keyed by the object the id names.
ID_PREFIXES: dict[str, str] = {
    "notebook": "nb",
    "source": "src",
    "representation": "rep",
    "notebook_source": "nbs",
    "notebook_note": "nbn",
    "passage": "psg",
}

#: 128 bits of randomness: collision-safe for local single-writer SQLite.
_TOKEN_BYTES = 16


def generate_id(kind: str) -> str:
    """Return a new opaque id such as ``nb_9f2c...`` for ``kind``."""
    try:
        prefix = ID_PREFIXES[kind]
    except KeyError:
        raise ValueError(f"unknown notebook id kind: {kind!r}") from None
    return f"{prefix}_{secrets.token_hex(_TOKEN_BYTES)}"


def new_notebook_id() -> str:
    return generate_id("notebook")


def new_source_id() -> str:
    return generate_id("source")


def new_representation_id() -> str:
    return generate_id("representation")


def new_notebook_source_id() -> str:
    return generate_id("notebook_source")


def new_notebook_note_id() -> str:
    return generate_id("notebook_note")


def new_passage_id() -> str:
    return generate_id("passage")
