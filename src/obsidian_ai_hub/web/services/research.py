import logging
from typing import Optional

logger = logging.getLogger(__name__)


# --- Research Theme services ---


def list_research_themes(
    status: Optional[str] = None,
    job_status: Optional[str] = None,
    q: Optional[str] = None,
) -> list[dict]:
    from obsidian_ai_hub.research import db

    return db.list_themes(status=status, job_status=job_status, q=q)


def _research_job_vault_ref(job: Optional[dict]) -> tuple[Optional[str], Optional[str]]:
    """Derive the Vault reference for a succeeded research job.

    Source of truth is ``research_jobs.output_path`` (absolute path under the
    primary Vault). Returns ``(vault_id, relative_path)`` in POSIX form, or
    ``(None, None)`` when the job is not succeeded, has no output, lives
    outside the Vault, or the file is missing. Absolute paths are never
    exposed; only the relative path is returned.
    """
    if not job or job.get("status") != "succeeded":
        return None, None
    output_path = job.get("output_path")
    if not output_path or not isinstance(output_path, str):
        return None, None
    from pathlib import Path

    from obsidian_ai_hub.utils import config as app_config

    vault_path = Path(app_config.VAULT_PATH)
    try:
        rel = Path(output_path).relative_to(vault_path)
    except ValueError:
        return None, None
    if rel.suffix.lower() != ".md" or ".." in rel.parts:
        return None, None
    try:
        resolved = (vault_path / rel).resolve(strict=True)
    except FileNotFoundError:
        return None, None
    except OSError:
        return None, None
    try:
        resolved.relative_to(vault_path.resolve())
    except ValueError:
        return None, None
    vault_id = "main"
    registry = app_config.VAULT_REGISTRY
    if registry is not None:
        try:
            vault_id = registry.get_primary().vault_id
        except (ValueError, KeyError, AttributeError):
            vault_id = "main"
    return vault_id, rel.as_posix()


def get_research_theme(theme_id: str) -> Optional[dict]:
    from obsidian_ai_hub.research import db

    theme = db.get_theme(theme_id)
    if theme is None:
        return None
    job = db.latest_job(theme_id)
    if job is not None:
        vault_id, relative_path = _research_job_vault_ref(job)
        job = dict(job)
        job["vault_id"] = vault_id
        job["relative_path"] = relative_path
    theme["latest_job"] = job
    return theme


def rerun_research_theme(theme_id: str) -> Optional[dict]:
    from obsidian_ai_hub import research_agent

    job = research_agent.run_theme_research(theme_id)
    return job


def run_research_theme(
    theme: str, mode: str = "auto", project_id: Optional[int] = None
) -> tuple[dict, dict]:
    from obsidian_ai_hub.research.runner import (
        get_or_create_theme_and_job,
        submit_research_job_bg,
    )
    from obsidian_ai_hub.research import db

    theme_rec, job_rec = get_or_create_theme_and_job(
        theme=theme, mode=mode, project_id=project_id
    )
    try:
        submit_research_job_bg(
            theme_id=theme_rec["theme_id"],
            job_id=job_rec["job_id"],
            mode=mode,
        )
    except Exception as e:
        logger.exception("Failed to submit background research job")
        db.update_job(job_rec["job_id"], status="failed", error=str(e))
        raise
    return theme_rec, job_rec
