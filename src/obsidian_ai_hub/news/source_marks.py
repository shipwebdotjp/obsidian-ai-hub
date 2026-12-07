"""Best-effort synchronization of NEWS stars to ai-news-brief-ja marks.

NEWS articles and their comment queue are owned by ai-news-brief-ja.  This
application keeps only a read-only database role, so writes are delegated to
that project's own CLI (``tools/comment_jobs.py --mark/--unmark``).

A failed sync must not discard the user's local star: the local mark remains
the source of truth and the caller receives a ``failed`` status to surface.
"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from obsidian_ai_hub.utils import config as app_config

logger = logging.getLogger(__name__)

SourceSyncStatus = Literal["ok", "skipped", "failed"]

_SYNC_TIMEOUT_SECONDS = 20.0
_CLI_RELATIVE_PATH = Path("tools/comment_jobs.py")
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
    """Run ai-news-brief-ja's priority-mark CLI for one article."""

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

    def mark(self, article_id: str) -> SourceMarkResult:
        return self._run_cli("--mark", article_id)

    def unmark(self, article_id: str) -> SourceMarkResult:
        return self._run_cli("--unmark", article_id)

    def _run_cli(self, flag: str, article_id: str) -> SourceMarkResult:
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
                "AI News mark sync is unavailable: missing %s",
                ", ".join(missing),
            )
            return SourceMarkResult("failed", "source project is incomplete")

        argv = [str(python), str(script), flag, article]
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
                "AI News mark sync timed out: %s %s", flag, article
            )
            return SourceMarkResult("failed", "timeout")
        except subprocess.SubprocessError as exc:
            logger.warning("AI News mark sync failed: %s", exc)
            return SourceMarkResult("failed", "subprocess error")
        except OSError as exc:
            logger.warning("AI News mark sync failed to start: %s", exc)
            return SourceMarkResult("failed", "start error")
        except Exception:
            # The external queue is best-effort; never fail the local star.
            logger.exception("AI News mark sync raised unexpectedly")
            return SourceMarkResult("failed", "sync error")

        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip()
            logger.warning(
                "AI News mark sync failed: %s %s (code=%s) %s",
                flag,
                article,
                completed.returncode,
                output[-_ERROR_TAIL_CHARS:],
            )
            return SourceMarkResult(
                "failed", f"exit {completed.returncode}"
            )

        return SourceMarkResult("ok")
