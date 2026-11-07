from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app


@pytest.fixture
def client(api_token, api_auth_headers):
    app = create_app(host="127.0.0.1", port=8765, token=api_token)
    return TestClient(app, headers=api_auth_headers)


def _theme_with_job(status="succeeded", markdown="# R\nbody\n"):
    from obsidian_ai_hub.research import db as research_db

    theme = research_db.create_theme(theme="consult-link-theme")
    job = research_db.create_job(theme["theme_id"])
    research_db.update_job(job["job_id"], status=status, markdown=markdown)
    return theme, research_db.get_job(job["job_id"])


def test_succeeded_job_exposes_relative_ref_and_hides_absolute(client, tmp_path):
    from obsidian_ai_hub.research import db as research_db

    vault = Path(app_config.VAULT_PATH)
    vault.mkdir(parents=True, exist_ok=True)
    research_dir = vault / "research"
    research_dir.mkdir(parents=True, exist_ok=True)
    target = research_dir / "report_consult_test.md"
    target.write_text("# R\nbody\n", encoding="utf-8")

    theme, job = _theme_with_job()
    research_db.update_job(job["job_id"], output_path=str(target), is_published=1)

    resp = client.get(f"/api/v1/research-themes/{theme['theme_id']}")
    assert resp.status_code == 200
    latest = resp.json()["latest_job"]
    assert latest["vault_id"] == "main"
    assert latest["relative_path"] == "research/report_consult_test.md"
    assert "output_path" not in latest


def test_failed_job_hides_ref(client, tmp_path):
    from obsidian_ai_hub.research import db as research_db

    vault = Path(app_config.VAULT_PATH)
    (vault / "research").mkdir(parents=True, exist_ok=True)
    target = vault / "research" / "report_failed.md"
    target.write_text("# R\n", encoding="utf-8")

    theme, job = _theme_with_job(status="failed")
    research_db.update_job(job["job_id"], output_path=str(target), is_published=0)

    resp = client.get(f"/api/v1/research-themes/{theme['theme_id']}")
    assert resp.status_code == 200
    latest = resp.json()["latest_job"]
    assert latest["vault_id"] is None
    assert latest["relative_path"] is None


def test_missing_file_hides_ref(client):
    from obsidian_ai_hub.research import db as research_db

    vault = Path(app_config.VAULT_PATH)
    missing = vault / "research" / "report_missing_xyz.md"
    if missing.exists():
        missing.unlink()

    theme, job = _theme_with_job()
    research_db.update_job(job["job_id"], output_path=str(missing), is_published=1)

    resp = client.get(f"/api/v1/research-themes/{theme['theme_id']}")
    assert resp.status_code == 200
    latest = resp.json()["latest_job"]
    assert latest["vault_id"] is None
    assert latest["relative_path"] is None


def test_outside_vault_hides_ref(client, tmp_path):
    from obsidian_ai_hub.research import db as research_db

    outside = tmp_path / "outside.md"
    outside.write_text("# R\n", encoding="utf-8")

    theme, job = _theme_with_job()
    research_db.update_job(job["job_id"], output_path=str(outside), is_published=1)

    resp = client.get(f"/api/v1/research-themes/{theme['theme_id']}")
    assert resp.status_code == 200
    latest = resp.json()["latest_job"]
    assert latest["vault_id"] is None
    assert latest["relative_path"] is None
