"""Best-effort synchronization of NEWS stars to ai-news-brief-ja picks.

NEWS articles and their picks are owned by ai-news-brief-ja.  This
application keeps only a read-only database role, so writes are delegated to
that project's own CLI (``tools/picks.py --pick/--unpick``).

A star is mirrored as a durable editorial pick.  Local notes are also sent
with ``--note`` when a star is created or its note changes.  A failed sync
must not discard the user's local star: the local mark remains the source of
truth and the caller receives a ``failed`` status to surface.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from obsidian_ai_hub.utils import config as app_config

logger = logging.getLogger(__name__)

SourceSyncStatus = Literal["ok", "skipped", "failed"]

_SYNC_TIMEOUT_SECONDS = 20.0
_CLI_RELATIVE_PATH = Path("tools/picks.py")
_PYTHON_RELATIVE_PATH = Path(".venv/bin/python")
_ERROR_TAIL_CHARS = 500
# Full UUIDs and slugs are safe argv values.  Reject leading dashes and
# control/shell characters so the id cannot be parsed as a CLI option.
_ARTICLE_ID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._:-]{0,127}")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class SourceMarkResult:
    status: SourceSyncStatus
    detail: str | None = None


class SourceMarkSync:
    """Run ai-news-brief-ja's picks CLI for one article."""

    def __init__(
        self,
        project_dir: str | Path | None = None,
        *,
        timeout: float = _SYNC_TIMEOUT_SECONDS,
        run: Runner = subprocess.run,
    ) -> None:
        self._project_dir = (
            Path(project_dir).expanduser().resolve() if project_dir else None
        )
        self._timeout = timeout
        self._run = run

    @classmethod
    def from_config(cls) -> "SourceMarkSync":
        return cls(app_config.AI_NEWS_BRIEF_DIR or None)

    def mark(self, article_id: str, *, note: str | None = None) -> SourceMarkResult:
        """Pick the article and make its external note match ``note``.

        ``None`` clears the note so removing a local note is reflected too.
        """
        return self._run_cli(
            "--pick", article_id, note="" if note is None else note
        )

    def unmark(self, article_id: str) -> SourceMarkResult:
        return self._run_cli("--unpick", article_id)

    def _run_cli(
        self, flag: str, article_id: str, *, note: str | None = None
    ) -> SourceMarkResult:
        if note is not None and flag != "--pick":
            raise ValueError("note can only be used with --pick")
        article = str(article_id or "").strip()
        if not article or not _ARTICLE_ID_RE.fullmatch(article):
            return SourceMarkResult("failed", "invalid article id")
        if self._project_dir is None:
            return SourceMarkResult(
                "skipped", "AI_NEWS_BRIEF_DIR is not configured"
            )

        python = self._project_dir / _PYTHON_RELATIVE_PATH
        script = self._project_dir / _CLI_RELATIVE_PATH
        missing = [
            str(path) for path in (python, script) if not path.is_file()
        ]
        if missing:
            logger.warning(
                "AI News pick sync is unavailable: missing %s",
                ", ".join(missing),
            )
            return SourceMarkResult("failed", "source project is incomplete")

        argv = [str(python), str(script), flag, article]
        if note is not None:
            # ``--note=<text>`` keeps arbitrary memo text (including leading
            # dashes or an empty value) as one value for argparse.
            argv.append(f"--note={note}")
        try:
            completed = self._run(
                argv,
                cwd=str(self._project_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "AI News pick sync timed out: %s %s", flag, article
            )
            return SourceMarkResult("failed", "timeout")
        except subprocess.SubprocessError as exc:
            logger.warning("AI News pick sync failed: %s", exc)
            return SourceMarkResult("failed", "subprocess error")
        except OSError as exc:
            logger.warning("AI News pick sync failed to start: %s", exc)
            return SourceMarkResult("failed", "start error")
        except Exception:
            # The external picks table is best-effort; never fail the local star.
            logger.exception("AI News pick sync raised unexpectedly")
            return SourceMarkResult("failed", "sync error")

        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip()
            logger.warning(
                "AI News pick sync failed: %s %s (code=%s) %s",
                flag,
                article,
                completed.returncode,
                output[-_ERROR_TAIL_CHARS:],
            )
            return SourceMarkResult(
                "failed", f"exit {completed.returncode}"
            )

        return SourceMarkResult("ok")


def backfill_source_picks(
    marks: Mapping[str, Mapping[str, Any]],
    *,
    sync: SourceMarkSync,
    apply: bool = False,
) -> dict[str, Any]:
    """Plan or apply a one-time sync of local NEWS stars to source picks.

    Marks are processed oldest-first so the external ``picked_at`` order
    follows the local star order.  The local ``news_marks`` store remains the
    source of truth; a dry run never calls the external CLI.
    """
    ordered = sorted(
        marks.items(),
        key=lambda item: (str(item[1].get("marked_at") or ""), item[0]),
    )
    counts = {"ok": 0, "failed": 0, "skipped": 0}
    items: list[dict[str, Any]] = []
    for article_id, mark in ordered:
        raw_note = mark.get("note")
        note = raw_note if isinstance(raw_note, str) else None
        if not apply:
            items.append(
                {
                    "article_id": article_id,
                    "note": note,
                    "status": "planned",
                    "detail": None,
                }
            )
            continue
        result = sync.mark(article_id, note=note)
        counts[result.status] += 1
        items.append(
            {
                "article_id": article_id,
                "note": note,
                "status": result.status,
                "detail": result.detail,
            }
        )
    return {
        "mode": "apply" if apply else "dry-run",
        "total": len(ordered),
        **counts,
        "items": items,
    }
