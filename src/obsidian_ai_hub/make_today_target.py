from __future__ import annotations

import logging
from datetime import date
from typing import Any

# Kept as a compatibility re-export for callers of the old module.
from obsidian_ai_hub.morning_focus.generator import build_system_prompt  # noqa: F401
from obsidian_ai_hub.morning_focus.service import run_morning_focus

logger = logging.getLogger(__name__)


def main(target_date: date | str | None = None) -> dict[str, Any]:
    """Entry point kept under the existing ``make_today_target`` name.

    Behavior is now the morning-focus generator: one validated focus proposal
    written under ``## 🚩今日の目標`` as a marked AI block, or nothing when the
    day has no material / the user already wrote a goal / a block already
    exists. Raises RuntimeError when generation or writing fails so callers
    record a failed run without touching the daily note.
    """
    result = run_morning_focus(target_date)
    if result.get("status") == "error":
        message = result.get("error") or result.get("reason") or "morning focus failed"
        raise RuntimeError(message)
    if result.get("status") == "written":
        logger.info("Generated morning focus for %s", result.get("target_date"))
    else:
        logger.info(
            "Skipped morning focus for %s (%s)",
            result.get("target_date"),
            result.get("reason"),
        )
    return result


if __name__ == "__main__":
    main()
