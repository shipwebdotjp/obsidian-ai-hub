import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.realtime import manager as manager_mod
from obsidian_ai_hub.realtime import store as rt_store
from obsidian_ai_hub.realtime.client import CreateOutcomeUnknown
from obsidian_ai_hub.realtime.manager import RealtimeManager
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app


class _Append:
    def __init__(self, conn, kind):
        self._conn = conn
        self._kind = kind

    async def append(self, *, content, delegation_id, event_id=None):
        self._conn.appends.append((self._kind, delegation_id, content, event_id))


class _FakeConnection:
    def __init__(self, client):
        self.client = client
        self.session = SimpleNamespace(
            commentary=_Append(self, "commentary"),
            thinking=_Append(self, "thinking"),
            instructions=SimpleNamespace(append=_Append(self, "instructions").append),
            close=self._close,
        )

    async def _close(self, event_id=None):
        self.client.events.append(SimpleNamespace(
            type="session.closed", event_id=f"closed-{id(self)}-{len(self.client.events)}",
            reason="close_requested", usage=SimpleNamespace(seconds=3.0)))
        self.client.closed = True

    def __aiter__(self):
        self._idx = 0
        return self

    async def __anext__(self):
        while True:
            if self._idx < len(self.client.events):
                ev = self.client.events[self._idx]
                self._idx += 1
                return ev
            if self.client.closed:
                raise StopAsyncIteration
            await asyncio.sleep(0.02)


class _FakeCM:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return _FakeConnection(self._client)

    async def __aexit__(self, *a):
        return False


class FakeLiveClient:
    def __init__(self, fail_unknown=False):
        self.events = []
        self.closed = False
        self.fail_unknown = fail_unknown
        self.created_configs = []

    async def create_webrtc_session(self, session_config, sdp_offer):
        self.created_configs.append((session_config, sdp_offer))
        if self.fail_unknown:
            raise CreateOutcomeUnknown("timeout")
        return "live_test123", "v=0 answer"

    def connect_sideband(self, session_id):
        return _FakeCM(self)


@pytest.fixture
def fake_client():
    return FakeLiveClient()


@pytest.fixture
def client(api_token, fake_client, monkeypatch):
    monkeypatch.setattr(app_config, "OPENAI_API_KEY", "sk-test")
    manager_mod.set_manager(RealtimeManager(client_factory=lambda cfg: fake_client))
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    with TestClient(app) as c:
        yield c
    manager_mod.set_manager(None)


@pytest.fixture
def auth(api_token):
    return {"Authorization": f"Bearer {api_token}"}


def _make_agent(client, auth, name="Voice Agent"):
    res = client.post("/api/v1/agents", json={
        "name": name, "system_prompt": "p", "tool_ids": ["web_search"],
    }, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()["agent"]["agent_id"]


def test_status_requires_auth_and_hides_secrets(client):
    assert client.get("/api/v1/live/status").status_code == 401
    res = client.get("/api/v1/live/status", headers={"Authorization": "Bearer test-api-token"})
    assert res.status_code == 200
    data = res.json()
    assert data["model"] == "gpt-live-1.2"
    assert data["api_key_configured"] is True
    assert "sk-test" not in str(data)
    assert "harema" in data["voices"] and "shida" in data["voices"]
    assert set(data["instructions"]) >= {
        "assistant_name", "user_name", "tone", "speech_pace",
        "backchannel_policy", "interruption_policy", "patience",
        "in_progress_speech", "extra",
    }


def test_create_session_happy_and_idempotent_replay(client, auth, fake_client):
    agent_id = _make_agent(client, auth)
    payload = {"agent_id": agent_id, "sdp_offer": "v=0 offer", "idempotency_key": "key-1"}
    res = client.post("/api/v1/live/sessions", json=payload, headers=auth)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["sdp_answer"] == "v=0 answer"
    assert body["openai_session_id"] == "live_test123"
    assert fake_client.created_configs[0][0]["delegation"] == {"type": "client"}
    assert fake_client.created_configs[0][0]["store"] is False

    # Same key replay returns the same session without a second OpenAI create.
    res2 = client.post("/api/v1/live/sessions", json=payload, headers=auth)
    assert res2.json()["live_session_id"] == body["live_session_id"]
    assert len(fake_client.created_configs) == 1

    # Different key while active -> 409 with existing id.
    res3 = client.post("/api/v1/live/sessions", json={**payload, "idempotency_key": "key-2"}, headers=auth)
    assert res3.status_code == 409
    assert res3.json()["live_session_id"] == body["live_session_id"]

    # Close confirms via fake session.closed.
    res4 = client.post(f"/api/v1/live/sessions/{body['live_session_id']}/close", headers=auth)
    assert res4.status_code == 200
    assert res4.json()["status"] == "closed"
    assert res4.json()["finalization_state"] == "confirmed"


def test_create_session_validation(client, auth):
    agent_id = _make_agent(client, auth)
    res = client.post("/api/v1/live/sessions", json={
        "agent_id": agent_id, "sdp_offer": "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n...", "idempotency_key": "kv"}, headers=auth)
    assert res.status_code == 400
    res = client.post("/api/v1/live/sessions", json={
        "agent_id": "agent_missing", "sdp_offer": "v=0", "idempotency_key": "k404"}, headers=auth)
    assert res.status_code == 404
    res = client.post("/api/v1/live/sessions", json={
        "agent_id": agent_id, "sdp_offer": "v=0"}, headers=auth)
    assert res.status_code == 422


def test_create_outcome_unknown_is_recorded_without_retry(client, auth, fake_client):
    fake_client.fail_unknown = True
    agent_id = _make_agent(client, auth)
    res = client.post("/api/v1/live/sessions", json={
        "agent_id": agent_id, "sdp_offer": "v=0 offer", "idempotency_key": "k-unk"}, headers=auth)
    assert res.status_code == 502
    assert res.json()["error"] == "create_outcome_unknown"
    assert len(fake_client.created_configs) == 1
    row = rt_store.get_by_idempotency("k-unk")
    assert row["status"] == "failed"
    assert row["last_error"] == "create_outcome_unknown"
    assert row["agent_session_id"]  # agent session created before the OpenAI call


def test_delegation_flow_transcript_run_and_commentary(client, auth, fake_client, monkeypatch):
    agent_id = _make_agent(client, auth)
    created_runs = {}

    def fake_start(session_id, content, **kw):
        run_id = "arun_fake1"
        created_runs["content"] = content
        created_runs["idem"] = kw.get("idempotency_key")
        return ({"message_id": "amsg_u"}, {"run_id": run_id, "status": "succeeded",
                                           "assistant_message_id": "amsg_a",
                                           "created_hitl_run_ids": []})

    monkeypatch.setattr(agent_store, "start_queued_run", fake_start)
    monkeypatch.setattr(agent_store, "get_run", lambda rid, conn=None: {
        "run_id": rid, "status": "succeeded", "assistant_message_id": "amsg_a",
        "created_hitl_run_ids": [], "error_message": None})
    monkeypatch.setattr(agent_store, "get_message", lambda mid, conn=None: {"content": "明日の予定を確認しました。"})

    res = client.post("/api/v1/live/sessions", json={
        "agent_id": agent_id, "sdp_offer": "v=0 offer", "idempotency_key": "k-del"}, headers=auth)
    assert res.status_code == 201, res.text
    live_id = res.json()["live_session_id"]

    fake_client.events.append(SimpleNamespace(
        type="session.input_transcript.delta", event_id="ev1", delta="明日の予定を教えて",
        start_ms=1000, end_ms=1800))
    fake_client.events.append(SimpleNamespace(
        type="session.delegation.created", event_id="ev2", offset_ms=2000,
        delegation=SimpleNamespace(id="item_del1", target="client", type="delegation")))

    # Poll until the delegation completes.
    snap = None
    for _ in range(60):
        r = client.get(f"/api/v1/live/sessions/{live_id}", headers=auth)
        assert r.status_code == 200
        snap = r.json()
        if snap["delegations"] and snap["delegations"][0]["status"] == "succeeded":
            break
        import time; time.sleep(0.2)
    assert snap["delegations"][0]["status"] == "succeeded"
    assert created_runs["idem"] == f"live:{live_id}:item_del1"
    assert "明日の予定を教えて" in created_runs["content"]

    row = rt_store.get_delegation(live_id, "item_del1")
    assert row["run_id"] == "arun_fake1"
    assert snap["conversation_revision"] == 1

    res = client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)
    assert res.status_code == 200


def test_sweep_other_instances():
    conn = get_db_connection()
    try:
        with conn:
            pass
        # Seed an agent + realtime session owned by another instance directly.
        agent = agent_store.create_agent(name="Sweep Agent", system_prompt="p", tool_ids=[])
        sess = agent_store.create_session(agent["agent_id"], title="t", source="realtime", conn=conn)
        row = rt_store.create_live_session(
            live_session_id="rts_sweep1", idempotency_key="k-sweep", owner_instance_id="inst_other",
            agent_id=agent["agent_id"], agent_session_id=sess["session_id"],
            model="gpt-live-1.2", voice="harema", speech_eagerness="medium", idle_timeout_s=60,
            conn=conn)
        rt_store.create_delegation(live_session_id=row["live_session_id"], delegation_id="item_s1",
                                   offset_ms=100, conn=conn)
        conn.commit()
    finally:
        conn.close()
    count = rt_store.sweep_other_instances("inst_current")
    assert count == 1
    live = rt_store.get_live_session("rts_sweep1")
    assert live["status"] == "recovery_required"
    deleg = rt_store.get_delegation("rts_sweep1", "item_s1")
    assert deleg["status"] == "cancelled"
    assert deleg["cancel_reason"] == "recovery_required"

def test_create_session_applies_and_stores_settings_overrides(client, auth, fake_client):
    agent_id = _make_agent(client, auth, name="Override Agent")
    payload = {
        "agent_id": agent_id,
        "sdp_offer": "v=0 offer",
        "idempotency_key": "k-override",
        "voice": "shida",
        "speech_eagerness": "high",
        "idle_timeout_s": 25,
        "instructions": {
            "assistant_name": "ハル",
            "user_name": "シップ",
            "tone": "落ち着いて丁寧",
            "speech_pace": "slow",
            "backchannel_policy": "frequent",
            "interruption_policy": "",
            "patience": "急かさない",
            "in_progress_speech": "短く確認する",
            "extra": "関西弁は使わない",
        },
    }
    res = client.post("/api/v1/live/sessions", json=payload, headers=auth)
    assert res.status_code == 201, res.text
    live_id = res.json()["live_session_id"]

    config = fake_client.created_configs[0][0]
    assert config["audio"]["output"]["voice"] == "shida"
    assert config["speech_eagerness"] == "high"
    assert config["idle_timeout_s"] == 25
    assert isinstance(config["instructions"], str) and config["instructions"]

    row = rt_store.get_live_session(live_id)
    assert row["voice"] == "shida"
    assert row["speech_eagerness"] == "high"
    assert row["idle_timeout_s"] == 25
    assert row["instructions"] == config["instructions"]
    import json
    overrides = json.loads(row["instructions_overrides_json"])
    assert overrides["assistant_name"] == "ハル"
    assert overrides["user_name"] == "シップ"
    assert overrides["speech_pace"] == "slow"
    assert overrides["backchannel_policy"] == "frequent"
    assert overrides["interruption_policy"] == ""

    res = client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)
    assert res.status_code == 200


def test_create_session_rejects_invalid_settings_overrides(client, auth, fake_client):
    agent_id = _make_agent(client, auth, name="Validation Agent")
    base = {"agent_id": agent_id, "sdp_offer": "v=0 offer", "idempotency_key": "k-bad"}
    for overrides in (
        {"speech_eagerness": "extreme"},
        {"idle_timeout_s": 4},
        {"voice": "   "},
        {"instructions": {"speech_pace": "warp"}},
        {"instructions": {"backchannel_policy": "loud"}},
        {"instructions": {"assistant_name": "line1\nline2"}},
    ):
        res = client.post("/api/v1/live/sessions", json={**base, **overrides}, headers=auth)
        assert res.status_code == 400, (overrides, res.text)
    assert fake_client.created_configs == []
    assert rt_store.get_by_idempotency("k-bad") is None


def test_migration_v104_adds_instruction_columns_idempotently():
    conn = get_db_connection()
    try:
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 105
        cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(realtime_live_sessions);").fetchall()
        }
        assert {"instructions", "instructions_overrides_json"} <= cols
        from obsidian_ai_hub import database
        database.run_migration_v104(conn)
        assert conn.execute("PRAGMA user_version;").fetchone()[0] == 104
    finally:
        conn.close()


def _seed_history_session(conn, *, live_session_id, created_at, agent_id, status="closed",
                          agent_name="History Agent", **extra):
    agent = agent_store.get_agent(agent_id, conn=conn)
    if agent is None:
        agent = agent_store.create_agent(
            name=agent_name, system_prompt="p", tool_ids=[], conn=conn)
    agent_id = agent["agent_id"]
    sess = agent_store.create_session(
        agent_id, title=f"live {live_session_id}", source="realtime", conn=conn)
    row = rt_store.create_live_session(
        live_session_id=live_session_id,
        idempotency_key=f"idem-{live_session_id}",
        owner_instance_id="inst_history_test",
        agent_id=agent_id,
        agent_session_id=sess["session_id"],
        model="gpt-live-1.2",
        voice="harema",
        speech_eagerness="medium",
        idle_timeout_s=60,
        instructions="effective instructions",
        instructions_overrides_json=json.dumps({"assistant_name": "ハル"}),
        conn=conn,
    )
    fields = {
        "created_at": created_at,
        "sdp_answer": "v=0 SECRET_SDP",
        "openai_session_id": f"live_secret_{live_session_id}",
        "status": status,
        "started_at": "2026-01-01T10:00:01+00:00",
        "ended_at": "2026-01-01T10:01:01+00:00" if status == "closed" else None,
        "usage_seconds": 12.6,
        "close_reason": "close_requested" if status == "closed" else None,
        "finalization_state": "confirmed" if status == "closed" else "pending",
        "last_client_seen_at": "2025-12-31T00:00:00+00:00",
        "last_event_at": "2025-12-31T00:00:00+00:00",
    }
    fields.update(extra)
    rt_store.update_live_session(live_session_id, conn=conn, **fields)
    return agent_id, sess["session_id"], row


def test_history_list_and_record_are_read_only_and_curated(client, auth):
    conn = get_db_connection()
    try:
        agent_id, sess_id, _ = _seed_history_session(
            conn, live_session_id="rts_hist_z", created_at="2026-01-02T10:00:00+00:00",
            agent_id="__new__", agent_name="History Agent")
        # Same created_at: live_session_id DESC tie-breaker puts z before a.
        _seed_history_session(
            conn, live_session_id="rts_hist_a", created_at="2026-01-02T10:00:00+00:00",
            agent_id=agent_id)
        _seed_history_session(
            conn, live_session_id="rts_hist_old", created_at="2026-01-01T10:00:00+00:00",
            agent_id=agent_id, status="recovery_required")
        rt_store.add_fragment(
            live_session_id="rts_hist_z", speaker="user", delta=" 明日の予定は？ ",
            start_ms=100, end_ms=500, event_id="frag-1", conn=conn)
        rt_store.add_fragment(
            live_session_id="rts_hist_z", speaker="assistant", delta="確認します。",
            start_ms=600, end_ms=900, event_id="frag-2", conn=conn)
        rt_store.create_delegation(
            live_session_id="rts_hist_z", delegation_id="item_hist_1",
            offset_ms=1000, conn=conn)
        rt_store.update_delegation(
            live_session_id="rts_hist_z", delegation_id="item_hist_1", conn=conn,
            status="succeeded", task_text="予定を確認する", run_id="arun_1",
            agent_session_id=sess_id, hitl_run_id="hrun_1")
        conn.commit()
    finally:
        conn.close()

    before_list = rt_store.get_live_session("rts_hist_z")
    res = client.get("/api/v1/live/sessions", headers=auth)
    assert res.status_code == 200, res.text
    payload = res.json()
    assert payload["total"] == 3
    assert payload["limit"] == 20
    assert payload["offset"] == 0
    assert [s["live_session_id"] for s in payload["sessions"]] == [
        "rts_hist_z", "rts_hist_a", "rts_hist_old"]
    first = payload["sessions"][0]
    assert first == {
        "live_session_id": "rts_hist_z",
        "agent_id": agent_id,
        "agent_name": "History Agent",
        "status": "closed",
        "inference_state": "active",
        "finalization_state": "confirmed",
        "usage_seconds": 12.6,
        "close_reason": "close_requested",
        "error": None,
        "created_at": "2026-01-02T10:00:00+00:00",
        "started_at": "2026-01-01T10:00:01+00:00",
        "ended_at": "2026-01-01T10:01:01+00:00",
        "delegation_count": 1,
    }
    for forbidden in ("sdp_answer", "openai_session_id", "idempotency_key",
                      "owner_instance_id", "last_client_seen_at", "source_fragments_json"):
        assert forbidden not in first
    assert "SECRET_SDP" not in res.text
    assert "live_secret_" not in res.text

    # Pagination and validation.
    page = client.get("/api/v1/live/sessions?limit=2&offset=1", headers=auth)
    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 1
    assert [s["live_session_id"] for s in body["sessions"]] == [
        "rts_hist_a", "rts_hist_old"]
    assert client.get("/api/v1/live/sessions?limit=0", headers=auth).status_code == 422
    assert client.get("/api/v1/live/sessions?limit=101", headers=auth).status_code == 422
    assert client.get("/api/v1/live/sessions?offset=-1", headers=auth).status_code == 422

    record = client.get("/api/v1/live/sessions/rts_hist_z/record", headers=auth)
    assert record.status_code == 200, record.text
    rec = record.json()
    assert rec["live_session_id"] == "rts_hist_z"
    assert rec["agent_name"] == "History Agent"
    assert rec["delegation_count"] == 1
    assert rec["conversation_revision"] == 1
    assert rec["settings"] == {
        "model": "gpt-live-1.2",
        "voice": "harema",
        "speech_eagerness": "medium",
        "idle_timeout_s": 60,
        "instructions": "effective instructions",
        "instructions_overrides": {"assistant_name": "ハル"},
    }
    assert rec["fragments"] == [
        {
            "id": rec["fragments"][0]["id"],
            "speaker": "user",
            "delta": " 明日の予定は？ ",
            "start_ms": 100,
            "end_ms": 500,
            "created_at": rec["fragments"][0]["created_at"],
        },
        {
            "id": rec["fragments"][1]["id"],
            "speaker": "assistant",
            "delta": "確認します。",
            "start_ms": 600,
            "end_ms": 900,
            "created_at": rec["fragments"][1]["created_at"],
        },
    ]
    for frag in rec["fragments"]:
        assert "event_id" not in frag
    assert rec["delegations"] == [{
        "delegation_id": "item_hist_1",
        "status": "succeeded",
        "offset_ms": 1000,
        "task_text": "予定を確認する",
        "run_id": "arun_1",
        "agent_session_id": sess_id,
        "hitl_run_id": "hrun_1",
        "cancel_reason": None,
        "error": None,
        "created_at": rec["delegations"][0]["created_at"],
        "started_at": None,
        "completed_at": rec["delegations"][0]["completed_at"],
    }]
    for forbidden in ("sdp_answer", "openai_session_id", "idempotency_key",
                      "owner_instance_id", "last_client_seen_at", "source_fragments_json"):
        assert forbidden not in rec
    assert "SECRET_SDP" not in record.text
    assert "live_secret_" not in record.text

    # Both history endpoints must not touch heartbeat state.
    after_list = rt_store.get_live_session("rts_hist_z")
    assert after_list["last_client_seen_at"] == before_list["last_client_seen_at"]
    assert after_list["updated_at"] == before_list["updated_at"]


def test_history_record_handles_deleted_agent_and_unknown_id(client, auth):
    conn = get_db_connection()
    try:
        live_id = "rts_hist_missing_agent"
        rt_store.create_live_session(
            live_session_id=live_id,
            idempotency_key="idem-missing-agent",
            owner_instance_id="inst_history_test",
            agent_id="agent_deleted",
            agent_session_id="asess_deleted",
            model="gpt-live-1.2", voice="harema", speech_eagerness="medium",
            idle_timeout_s=60, conn=conn)
        conn.commit()
    finally:
        conn.close()

    res = client.get(f"/api/v1/live/sessions/{live_id}/record", headers=auth)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["agent_id"] == "agent_deleted"
    assert body["agent_name"] is None
    assert body["fragments"] == []
    assert body["delegations"] == []
    assert body["settings"]["instructions_overrides"] is None

    assert client.get("/api/v1/live/sessions/rts_unknown/record", headers=auth).status_code == 404
    assert client.get("/api/v1/live/sessions/rts_unknown", headers=auth).status_code == 404
    assert client.get("/api/v1/live/sessions").status_code == 401
    assert client.get(f"/api/v1/live/sessions/{live_id}/record").status_code == 401


def test_history_list_empty(client, auth):
    res = client.get("/api/v1/live/sessions", headers=auth)
    assert res.status_code == 200
    assert res.json() == {"sessions": [], "total": 0, "limit": 20, "offset": 0}
