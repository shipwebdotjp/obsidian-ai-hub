"""Notebook domain package.

Phase 0 only establishes the shared seams: the single migration runner in
:mod:`obsidian_ai_hub.database` dispatches Notebook SQL into
:mod:`obsidian_ai_hub.notebooks.migrations`, and the contracts other phases
share live in :mod:`obsidian_ai_hub.notebooks.representations` (Source
representation lifecycle) and :mod:`obsidian_ai_hub.notebooks.vectorsearch_source`
(external Source Provider adapter). Store, service, FTS5, and Web routes
arrive in later phases.
"""
