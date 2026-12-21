"""Subcommand groups.

Each module exposes ``register(subparsers)`` and owns exactly one top-level
group, so ``aihub <group>`` mirrors the package it drives.
"""

from __future__ import annotations

from obsidian_ai_hub.cli.commands import (
    activity,
    agent,
    backup,
    coding,
    context,
    daily,
    gmail,
    health,
    hitl,
    inbox,
    line,
    memory,
    news,
    ops,
    planner,
    research,
    screenshot,
    summary,
    sync,
    task,
    vault,
    workflow,
)

COMMAND_MODULES = (
    inbox,
    daily,
    summary,
    backup,
    sync,
    vault,
    research,
    planner,
    memory,
    activity,
    screenshot,
    line,
    hitl,
    health,
    gmail,
    agent,
    coding,
    task,
    workflow,
    news,
    ops,
    context,
)
