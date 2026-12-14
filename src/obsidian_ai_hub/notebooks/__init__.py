"""Notebook domain package.

Phase 0 establishes the shared seams: the single migration runner in
:mod:`obsidian_ai_hub.database` dispatches Notebook SQL into
:mod:`obsidian_ai_hub.notebooks.migrations`, and the contracts other phases
share live in :mod:`obsidian_ai_hub.notebooks.representations` (Source
representation lifecycle) and :mod:`obsidian_ai_hub.notebooks.jw_source`
(external Source Provider adapter).

Phase 1 adds the SQLite tables (migration 99), opaque id generation in
:mod:`obsidian_ai_hub.notebooks.ids`, and the CRUD store in
:mod:`obsidian_ai_hub.notebooks.store`. Service, FTS5/passages, and Web routes
arrive in later phases.
"""
