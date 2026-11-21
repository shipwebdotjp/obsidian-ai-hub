"""Image generation/edit calls are recorded in the existing command-run log.

R8 keeps image calls in ``command_runs`` (no new table): one row per tool
invocation, prompt included in ``args_json``, media ids in ``summary``, and
failures recorded with the provider exception. Images are never logged.
"""

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from obsidian_ai_hub.agents import registry as agent_registry
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.media import generation, ingest
from obsidian_ai_hub.utils import config as app_config


def _png(color: str) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(buf, format="PNG")
    return buf.getvalue()


class _FakeImages:
    def generate(self, **kwargs):
        return self._response(int(kwargs.get("n", 1)))

    def edit(self, **kwargs):
        return self._response(int(kwargs.get("n", 1)))

    @staticmethod
    def _response(n: int):
        payload = base64.b64encode(_png("green")).decode("ascii")
        return SimpleNamespace(
            data=[
                SimpleNamespace(b64_json=payload, revised_prompt=None)
                for _ in range(n)
            ]
        )


class _FakeClient:
    def __init__(self) -> None:
        self.images = _FakeImages()


@pytest.fixture
def media_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    out = tmp_path / "media-out"
    inputs = tmp_path / "media-input"
    inputs.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_OUTPUT_DIR", out)
    monkeypatch.setattr(app_config, "IMAGE_GENERATION_INPUT_DIR", inputs)
    fake = _FakeClient()
    monkeypatch.setattr(generation, "_default_client_factory", lambda: fake)
    return SimpleNamespace(dir=out, inputs=inputs, fake=fake)


def _command_rows(command: str) -> list[dict]:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM command_runs WHERE command = ? ORDER BY started_at DESC",
            (command,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _generate_tool(ctx: dict | None = None):
    return agent_registry.TOOL_DEFINITIONS["image_generate"][
        "get_tool_with_context"
    ](ctx or {})


def _edit_tool(ctx: dict | None = None):
    return agent_registry.TOOL_DEFINITIONS["image_edit"][
        "get_tool_with_context"
    ](ctx or {})


def test_generate_logs_prompt_context_and_media_ids(media_env):
    res = json.loads(
        _generate_tool(
            {
                "session_id": "asess_1",
                "run_id": "arun_1",
                "task_id": "task_1",
                "workflow_run_id": "wrun_1",
            }
        ).invoke({"prompt": "a red square", "count": 2})
    )
    assert "error" not in res

    rows = _command_rows("image.generate")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "succeeded"
    args = json.loads(row["args_json"])
    assert args["prompt"] == "a red square"
    assert args["model"] == app_config.IMAGE_GENERATION_MODEL
    assert args["count"] == 2
    assert args["session_id"] == "asess_1"
    assert args["run_id"] == "arun_1"
    assert args["task_id"] == "task_1"
    assert args["workflow_run_id"] == "wrun_1"

    summary = json.loads(row["summary"])
    assert summary["count"] == 2
    assert set(summary["media_ids"]) == {
        image["media_id"] for image in res["images"]
    }


def test_generate_failure_logs_prompt_and_exception(media_env, monkeypatch):
    def boom():
        raise RuntimeError("provider down")

    monkeypatch.setattr(generation, "_default_client_factory", boom)
    res = json.loads(_generate_tool().invoke({"prompt": "will fail"}))
    assert "error" in res

    rows = _command_rows("image.generate")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "failed"
    assert row["exception_type"] == "RuntimeError"
    assert row["exception_message"] == "provider down"
    assert json.loads(row["args_json"])["prompt"] == "will fail"
    assert json.loads(row["summary"])["media_ids"] == []


def test_edit_logs_source_and_media_ids(media_env):
    source = ingest._ingest_bytes(_png("red"), source="upload")
    res = json.loads(
        _edit_tool({"session_id": "asess_1", "run_id": "arun_1"}).invoke(
            {"prompt": "make it blue", "source_media_id": source["media_id"]}
        )
    )
    assert "error" not in res

    rows = _command_rows("image.edit")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "succeeded"
    args = json.loads(row["args_json"])
    assert args["prompt"] == "make it blue"
    assert args["source_kind"] == "media"
    assert args["source_media_id"] == source["media_id"]
    assert args["mask_media_id"] is None

    summary = json.loads(row["summary"])
    assert set(summary["media_ids"]) == {
        image["media_id"] for image in res["images"]
    }
