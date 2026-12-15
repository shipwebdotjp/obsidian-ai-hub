import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.web.app import create_app


@pytest.fixture
def auth_headers(api_token):
    return {"Authorization": f"Bearer {api_token}"}


@pytest.fixture
def client(api_token):
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    return TestClient(app)


def test_agent_endpoints_require_auth(client):
    res = client.get("/api/v1/agents")
    assert res.status_code == 401

    res = client.get("/api/v1/agent-tools")
    assert res.status_code == 401

    res = client.get("/api/v1/agent-sessions/search?q=test")
    assert res.status_code == 401


def test_list_agent_tools(client, auth_headers):
    res = client.get("/api/v1/agent-tools", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    tools = data["tools"]
    tool_ids = [t["tool_id"] for t in tools]
    assert "web_search" in tool_ids
    assert "calendar_create_proposal" in tool_ids


def test_agent_crud_flow(client, auth_headers):
    # 1. Create agent
    payload = {
        "name": "API Assistant",
        "system_prompt": "Prompt text",
        "tool_ids": ["web_search", "calendar_read"],
        "provider": "openai",
        "model": "gpt-4o",
    }
    res = client.post("/api/v1/agents", json=payload, headers=auth_headers)
    assert res.status_code == 201
    agent = res.json()["agent"]
    agent_id = agent["agent_id"]
    assert agent["name"] == "API Assistant"

    # 2. Duplicate name error
    res = client.post("/api/v1/agents", json=payload, headers=auth_headers)
    assert res.status_code == 409

    # 3. List agents
    res = client.get("/api/v1/agents", headers=auth_headers)
    assert res.status_code == 200
    agents = res.json()["agents"]
    assert any(a["agent_id"] == agent_id for a in agents)

    # 4. Get detail
    res = client.get(f"/api/v1/agents/{agent_id}", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["agent"]["agent_id"] == agent_id

    # 5. Patch update
    res = client.patch(
        f"/api/v1/agents/{agent_id}",
        json={"name": "Updated API Assistant", "provider": ""},
        headers=auth_headers,
    )
    assert res.status_code == 200
    updated = res.json()["agent"]
    assert updated["name"] == "Updated API Assistant"
    assert updated["provider"] is None

    # 6. Delete agent
    res = client.delete(f"/api/v1/agents/{agent_id}", headers=auth_headers)
    assert res.status_code == 200

    res = client.get(f"/api/v1/agents/{agent_id}", headers=auth_headers)
    assert res.status_code == 404


def test_session_crud_flow(client, auth_headers):
    # Create agent
    agent_res = client.post(
        "/api/v1/agents",
        json={"name": "Session Agent", "system_prompt": "Prompt"},
        headers=auth_headers,
    )
    agent_id = agent_res.json()["agent"]["agent_id"]

    # Create session
    sess_res = client.post(
        f"/api/v1/agents/{agent_id}/sessions",
        json={"title": "Session Title"},
        headers=auth_headers,
    )
    assert sess_res.status_code == 201
    session_id = sess_res.json()["session"]["session_id"]

    # List sessions
    list_res = client.get(f"/api/v1/agents/{agent_id}/sessions", headers=auth_headers)
    assert list_res.status_code == 200
    sessions = list_res.json()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == session_id

    # Get session detail
    detail_res = client.get(f"/api/v1/agent-sessions/{session_id}", headers=auth_headers)
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["session"]["session_id"] == session_id
    assert detail["agent"]["agent_id"] == agent_id
    assert detail["messages"] == []
    assert detail["runs"] == []

    # Delete session
    del_res = client.delete(f"/api/v1/agent-sessions/{session_id}", headers=auth_headers)
    assert del_res.status_code == 200

    res = client.get(f"/api/v1/agent-sessions/{session_id}", headers=auth_headers)
    assert res.status_code == 404


def test_list_sessions_paginates_with_has_more(client, auth_headers):
    agent_id = client.post(
        "/api/v1/agents",
        json={"name": "Session Page Agent", "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]["agent_id"]
    for index in range(3):
        client.post(
            f"/api/v1/agents/{agent_id}/sessions",
            json={"title": f"Page {index}"},
            headers=auth_headers,
        )

    first = client.get(
        f"/api/v1/agents/{agent_id}/sessions",
        params={"limit": 2, "offset": 0},
        headers=auth_headers,
    )
    assert first.status_code == 200
    assert len(first.json()["sessions"]) == 2
    assert first.json()["has_more"] is True

    second = client.get(
        f"/api/v1/agents/{agent_id}/sessions",
        params={"limit": 2, "offset": 2},
        headers=auth_headers,
    )
    assert second.status_code == 200
    assert len(second.json()["sessions"]) == 1
    assert second.json()["has_more"] is False


def test_search_agent_messages_across_agents(client, auth_headers):
    from obsidian_ai_hub.agents import store

    first_agent = client.post(
        "/api/v1/agents",
        json={"name": "Search API First", "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]
    second_agent = client.post(
        "/api/v1/agents",
        json={"name": "Search API Second", "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]
    first_session = client.post(
        f"/api/v1/agents/{first_agent['agent_id']}/sessions",
        json={"title": "第一会話"},
        headers=auth_headers,
    ).json()["session"]
    second_session = client.post(
        f"/api/v1/agents/{second_agent['agent_id']}/sessions",
        json={"title": "第二会話"},
        headers=auth_headers,
    ).json()["session"]
    first_message, _ = store.start_user_run(first_session["session_id"], "共通の検索語")
    second_message, _ = store.start_user_run(second_session["session_id"], "共通の検索語です")

    res = client.get("/api/v1/agent-sessions/search?q=%E5%85%B1%E9%80%9A", headers=auth_headers)

    assert res.status_code == 200
    results = res.json()["results"]
    assert {item["message_id"] for item in results} == {
        first_message["message_id"],
        second_message["message_id"],
    }
    assert {item["agent_name"] for item in results} == {
        "Search API First",
        "Search API Second",
    }

    blank = client.get("/api/v1/agent-sessions/search?q=%20%20", headers=auth_headers)
    assert blank.status_code == 400


def _make_run_session(client, auth_headers, name="Run Agent"):
    agent_id = client.post(
        "/api/v1/agents",
        json={"name": name, "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]["agent_id"]
    session_id = client.post(
        f"/api/v1/agents/{agent_id}/sessions", json={}, headers=auth_headers
    ).json()["session"]["session_id"]
    return session_id


def test_start_run_errors(client, auth_headers):
    res = client.post(
        "/api/v1/agent-sessions/non_existent_session/runs",
        json={"content": "hi"},
        headers=auth_headers,
    )
    assert res.status_code == 404

    session_id = _make_run_session(client, auth_headers, "Empty Run Agent")
    res_empty = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={"content": "   "},
        headers=auth_headers,
    )
    assert res_empty.status_code == 400


def test_start_run_with_images_persists_attachments(client, auth_headers):
    import base64

    session_id = _make_run_session(client, auth_headers, "Image Run Agent")
    image_b64 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVQYV2NgAAIAAAUAAen63NgAAAAASUVORK5CYII="
    )
    encoded = base64.b64encode(image_b64).decode("ascii")
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "この画像は?",
            "images": [{"name": "pixel.png", "mime_type": "image/png", "data": encoded}],
        },
        headers=auth_headers,
    )
    assert res.status_code == 202
    detail = client.get(
        f"/api/v1/agent-sessions/{session_id}", headers=auth_headers
    ).json()
    # Queued run already persisted the user message with attachments.
    assert len(detail["messages"]) == 1
    assert detail["messages"][0]["attachments"][0]["name"] == "pixel.png"


def test_start_run_rejects_unsupported_attachment_type(client, auth_headers):
    session_id = _make_run_session(client, auth_headers, "Bad Mime Run Agent")
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "ファイルを送ります",
            "attachments": [
                {"name": "archive.zip", "mime_type": "application/zip", "data": "AAAA"}
            ],
        },
        headers=auth_headers,
    )
    assert res.status_code == 422
    assert "unsupported_type" in res.json()["detail"]


def test_start_run_with_document_attachments_uses_shared_extraction(client, auth_headers):
    import base64
    import io
    from pathlib import Path

    from docx import Document

    from obsidian_ai_hub.agents import store

    session_id = _make_run_session(client, auth_headers, "Document Run Agent")
    pdf_bytes = (
        Path(__file__).parent / "fixtures" / "documents" / "sample.pdf"
    ).read_bytes()
    document = Document()
    document.add_paragraph("docx alpha paragraph")
    buf = io.BytesIO()
    document.save(buf)
    mime_docx = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "",
            "attachments": [
                {
                    "name": "sample.pdf",
                    "mime_type": "application/pdf",
                    "data": base64.b64encode(pdf_bytes).decode("ascii"),
                },
                {
                    "name": "notes.docx",
                    "mime_type": mime_docx,
                    "data": base64.b64encode(buf.getvalue()).decode("ascii"),
                },
            ],
        },
        headers=auth_headers,
    )
    assert res.status_code == 202

    detail = client.get(
        f"/api/v1/agent-sessions/{session_id}", headers=auth_headers
    ).json()
    public_attachments = detail["messages"][0]["attachments"]
    assert [att["name"] for att in public_attachments] == ["sample.pdf", "notes.docx"]
    assert all("text" not in att for att in public_attachments)

    stored_message = store.get_message(detail["runs"][0]["user_message_id"])
    stored_by_name = {
        att["name"]: att for att in stored_message["attachments"]
    }
    assert "Sample PDF source text" in stored_by_name["sample.pdf"]["text"]
    assert stored_by_name["sample.pdf"]["kind"] == "document"
    assert "docx alpha paragraph" in stored_by_name["notes.docx"]["text"]


def test_start_run_rejects_scanned_pdf_with_extraction_error(client, auth_headers):
    import base64
    from pathlib import Path

    session_id = _make_run_session(client, auth_headers, "Scanned PDF Run Agent")
    blank_pdf = (
        Path(__file__).parent / "fixtures" / "documents" / "blank.pdf"
    ).read_bytes()
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "このPDFを要約して",
            "attachments": [
                {
                    "name": "scan.pdf",
                    "mime_type": "application/pdf",
                    "data": base64.b64encode(blank_pdf).decode("ascii"),
                }
            ],
        },
        headers=auth_headers,
    )
    assert res.status_code == 422
    assert "ocr_required" in res.json()["detail"]


def test_start_run_rejects_too_many_images(client, auth_headers):
    session_id = _make_run_session(client, auth_headers, "Too Many Run Agent")
    images = [
        {"name": f"img{i}.png", "mime_type": "image/png", "data": "AAAA"} for i in range(6)
    ]
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={"content": "まとめて", "images": images},
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert "5" in res.json()["detail"]


def test_start_run_rejects_invalid_base64(client, auth_headers):
    session_id = _make_run_session(client, auth_headers, "Bad B64 Run Agent")
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "壊れた画像",
            "images": [{"name": "bad.png", "mime_type": "image/png", "data": "!!!not-base64!!!"}],
        },
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert "base64" in res.json()["detail"].lower()


def test_start_run_with_only_images_is_allowed(client, auth_headers):
    import base64

    session_id = _make_run_session(client, auth_headers, "Image-Only Run Agent")
    image_b64 = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVQYV2NgAAIAAAUAAen63NgAAAAASUVORK5CYII="
    )
    encoded = base64.b64encode(image_b64).decode("ascii")
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={
            "content": "",
            "images": [{"name": "pixel.png", "mime_type": "image/png", "data": encoded}],
        },
        headers=auth_headers,
    )
    assert res.status_code == 202


def test_start_run_rejects_fully_empty_payload(client, auth_headers):
    session_id = _make_run_session(client, auth_headers, "Empty Empty Run Agent")
    res = client.post(
        f"/api/v1/agent-sessions/{session_id}/runs",
        json={"content": "   ", "images": []},
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert "empty" in res.json()["detail"].lower()


def test_get_slash_candidates_endpoint(client, auth_headers, tmp_path, monkeypatch):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()
    skill_dir = primary_root / "test_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: test_skill\ndescription: Test Skill Desc\n---\nBody",
        encoding="utf-8",
    )
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_PRIMARY_ROOT", primary_root)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_ROOT", tmp_path / "sec_empty")

    # Agent without skills tool
    agent_no_skills = client.post(
        "/api/v1/agents",
        json={"name": "No Skills Agent", "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]
    session_no_skills = client.post(
        f"/api/v1/agents/{agent_no_skills['agent_id']}/sessions",
        json={},
        headers=auth_headers,
    ).json()["session"]

    res = client.get(
        f"/api/v1/agent-sessions/{session_no_skills['session_id']}/slash-candidates",
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["has_skills_tool"] is False
    assert data["candidates"] == []

    # Agent with skills tool
    agent_with_skills = client.post(
        "/api/v1/agents",
        json={"name": "With Skills Agent", "system_prompt": "Prompt", "tool_ids": ["skills"]},
        headers=auth_headers,
    ).json()["agent"]
    session_with_skills = client.post(
        f"/api/v1/agents/{agent_with_skills['agent_id']}/sessions",
        json={},
        headers=auth_headers,
    ).json()["session"]

    res = client.get(
        f"/api/v1/agent-sessions/{session_with_skills['session_id']}/slash-candidates",
        headers=auth_headers,
    )
    assert res.status_code == 200
    data = res.json()
    assert data["has_skills_tool"] is True
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["kind"] == "skill"
    assert data["candidates"][0]["name"] == "test_skill"
    assert data["candidates"][0]["description"] == "Test Skill Desc"


def test_start_run_validation_for_slash_invocation(client, auth_headers, tmp_path, monkeypatch):
    primary_root = tmp_path / "primary_skills"
    primary_root.mkdir()
    skill_dir = primary_root / "valid_skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: valid_skill\ndescription: Valid Skill\n---\nBody",
        encoding="utf-8",
    )
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_PRIMARY_ROOT", primary_root)
    monkeypatch.setattr("obsidian_ai_hub.utils.config.AGENT_SKILLS_ROOT", tmp_path / "sec_empty")

    agent_no_skills = client.post(
        "/api/v1/agents",
        json={"name": "No Skills Run Agent", "system_prompt": "Prompt"},
        headers=auth_headers,
    ).json()["agent"]
    sess_no_skills = client.post(
        f"/api/v1/agents/{agent_no_skills['agent_id']}/sessions", json={}, headers=auth_headers
    ).json()["session"]["session_id"]

    # 1. Reject when agent doesn't have skills tool enabled
    res = client.post(
        f"/api/v1/agent-sessions/{sess_no_skills}/runs",
        json={
            "content": "do this",
            "slash_invocation": {"kind": "skill", "name": "valid_skill"},
        },
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert "skills" in res.json()["detail"].lower()

    agent_skills = client.post(
        "/api/v1/agents",
        json={"name": "Skills Run Agent", "system_prompt": "Prompt", "tool_ids": ["skills"]},
        headers=auth_headers,
    ).json()["agent"]
    sess_skills = client.post(
        f"/api/v1/agents/{agent_skills['agent_id']}/sessions", json={}, headers=auth_headers
    ).json()["session"]["session_id"]

    # 2. Reject unknown skill
    res = client.post(
        f"/api/v1/agent-sessions/{sess_skills}/runs",
        json={
            "content": "do this",
            "slash_invocation": {"kind": "skill", "name": "unknown_skill"},
        },
        headers=auth_headers,
    )
    assert res.status_code == 400
    assert "unknown_skill" in res.json()["detail"]

    # 3. Accept valid skill
    res = client.post(
        f"/api/v1/agent-sessions/{sess_skills}/runs",
        json={
            "content": "do this",
            "slash_invocation": {"kind": "skill", "name": "valid_skill"},
        },
        headers=auth_headers,
    )
    assert res.status_code == 202
    run = res.json()["run"]
    assert run["slash_invocation"] == {"kind": "skill", "name": "valid_skill"}


def test_list_agents_orders_by_recent_chat_usage(client, auth_headers):
    from obsidian_ai_hub.agents import store

    def create_agent(name: str) -> dict:
        res = client.post(
            "/api/v1/agents",
            json={"name": name, "system_prompt": "Prompt"},
            headers=auth_headers,
        )
        assert res.status_code == 201
        return res.json()["agent"]

    def pin_agent(agent_id: str) -> None:
        res = client.patch(
            f"/api/v1/agents/{agent_id}", json={"pinned": True}, headers=auth_headers
        )
        assert res.status_code == 200

    def chat_session(agent_id: str, ephemeral: bool = False) -> str:
        res = client.post(
            f"/api/v1/agents/{agent_id}/sessions",
            json={"ephemeral": ephemeral},
            headers=auth_headers,
        )
        assert res.status_code == 201
        return res.json()["session"]["session_id"]

    def send_message(session_id: str) -> None:
        store.start_user_run(session_id, "hello")

    unused_old = create_agent("Usage Sort Unused Old")
    unused_new = create_agent("Usage Sort Unused New")
    used_old = create_agent("Usage Sort Used Old")
    used_recent = create_agent("Usage Sort Used Recent")
    pinned_unused = create_agent("Usage Sort Pinned Unused")
    pinned_used = create_agent("Usage Sort Pinned Used")
    task_only = create_agent("Usage Sort Task Only")
    workflow_only = create_agent("Usage Sort Workflow Only")
    ephemeral_only = create_agent("Usage Sort Ephemeral Only")

    pin_agent(pinned_unused["agent_id"])
    pin_agent(pinned_used["agent_id"])

    send_message(chat_session(used_old["agent_id"]))
    send_message(chat_session(pinned_used["agent_id"]))
    send_message(chat_session(used_recent["agent_id"]))

    # An empty chat session must not make an unused agent "used".
    chat_session(unused_old["agent_id"])

    # Task / Workflow / ephemeral messages are sent last but must not count.
    send_message(store.create_session(task_only["agent_id"], source="task")["session_id"])
    send_message(
        store.create_session(workflow_only["agent_id"], source="workflow")["session_id"]
    )
    send_message(chat_session(ephemeral_only["agent_id"], ephemeral=True))

    # Updating agent settings must not move it within the unused group.
    res = client.patch(
        f"/api/v1/agents/{unused_old['agent_id']}",
        json={"name": "Usage Sort Renamed Old"},
        headers=auth_headers,
    )
    assert res.status_code == 200

    res = client.get("/api/v1/agents", headers=auth_headers)
    assert res.status_code == 200
    agent_ids = [agent["agent_id"] for agent in res.json()["agents"]]
    assert agent_ids == [
        pinned_used["agent_id"],
        pinned_unused["agent_id"],
        used_recent["agent_id"],
        used_old["agent_id"],
        ephemeral_only["agent_id"],
        workflow_only["agent_id"],
        task_only["agent_id"],
        unused_new["agent_id"],
        unused_old["agent_id"],
    ]
