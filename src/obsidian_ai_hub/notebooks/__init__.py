"""Notebook domain package.

Phase 0 only establishes the migration delegation seam: the single migration
runner in :mod:`obsidian_ai_hub.database` dispatches Notebook SQL into
:mod:`obsidian_ai_hub.notebooks.migrations`. Store, service, retrieval and
Source Provider modules arrive in later phases.
"""
