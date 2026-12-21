"""Realtime V2-8a: voice ask_user answers and HITL notification/result delivery."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.agents.ask_user import build_questions_data
from obsidian_ai_hub.hitl import service as hitl_service
from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.realtime import manager as manager_mod
from obsidian_ai_hub.realtime import store as rt_store
from obsidian_ai_hub.realtime import voice_hitl as vh
from obsidian_ai_hub.realtime.manager import RealtimeManager
from obsidian_ai_hub.utils import config as app_config
from obsidian_ai_hub.web.app import create_app


class _Append:
    def __init__(self, conn, kind):
        self._conn = conn
        self._kind = kind

    async def append(self, *, content, delegation_id, event_id=None):
        if self._conn.client.fail_append:
            raise RuntimeError("append failed")
        self._conn.client.appends.append(
            (self._kind, delegation_id, content, event_id))


class _FakeConnection:
    def __init__(self, client):
        self.client = client
        self.session = SimpleNamespace(
            commentary=_Append(self, "commentary"),
            thinking=_Append(self, "thinking"),
            instructions=SimpleNamespace(
                append=_Append(self, "instructions").append),
            close=self._close,
        )

    async def _close(self, event_id=None):
        self.client.events.append(SimpleNamespace(
            type="session.closed",
            event_id=f"closed-{id(self)}-{len(self.client.events)}",
            reason="close_requested",
            usage=SimpleNamespace(seconds=3.0),
        ))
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
    def __init__(self):
        self.events = []
        self.appends = []
        self.closed = False
        self.fail_append = False
        self.created_configs = []

    async def create_webrtc_session(self, session_config, sdp_offer):
        self.created_configs.append((session_config, sdp_offer))
        return "live_voice_test", "v=0 answer"

    def connect_sideband(self, session_id):
        return _FakeCM(self)


class FakeInterpreter:
    def __init__(self):
        self.answer_calls = []
        self.confirm_calls = []
        self.answer_result = vh.VoiceInterpretation(intent="not_answer")
        self.confirm_result = "yes"

    def interpret_answer(self, question, utterance):
        self.answer_calls.append((question.get("question_key"), utterance))
        return self.answer_result

    def interpret_confirmation(self, utterance):
        self.confirm_calls.append(utterance)
        return self.confirm_result


@pytest.fixture
def fake_client():
    return FakeLiveClient()


@pytest.fixture
def fake_interpreter():
    return FakeInterpreter()


@pytest.fixture
def client(api_token, fake_client, fake_interpreter, monkeypatch):
    monkeypatch.setattr(app_config, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(app_config, "REALTIME_ASK_USER_ENABLED", True)
    monkeypatch.setattr(manager_mod, "DEBOUNCE_S", 0.03)
    monkeypatch.setattr(manager_mod, "VOICE_POLL_S", 0.01)
    monkeypatch.setattr(manager_mod, "VOICE_READ_SETTLE_S", 0.02)
    monkeypatch.setattr(manager_mod, "VOICE_READ_FALLBACK_S", 0.05)
    monkeypatch.setattr(manager_mod, "VOICE_READ_MAX_WAIT_S", 0.2)
    monkeypatch.setattr(manager_mod, "VOICE_ANSWER_DEBOUNCE_S", 0.05)
    monkeypatch.setattr(manager_mod, "VOICE_ANSWER_TIMEOUT_S", 1.0)
    monkeypatch.setattr(manager_mod, "HITL_WATCH_POLL_S", 0.02)
    monkeypatch.setattr(manager_mod, "RUN_WATCH_POLL_S", 0.03)
    manager_mod.set_manager(RealtimeManager(
        client_factory=lambda cfg: fake_client,
        interpreter_factory=lambda provider, model: fake_interpreter,
    ))
    app = create_app(host="127.0.0.1", port=0, token=api_token)
    with TestClient(app) as c:
        yield c
    manager_mod.set_manager(None)


@pytest.fixture
def auth(api_token):
    return {"Authorization": f"Bearer {api_token}"}


def _make_agent(client, auth, name="Voice HITL Agent"):
    res = client.post("/api/v1/agents", json={
        "name": name, "system_prompt": "p", "tool_ids": ["web_search"],
    }, headers=auth)
    assert res.status_code == 201, res.text
    return res.json()["agent"]["agent_id"]


def _wait_for(predicate, timeout=5.0, interval=0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    pytest.fail("condition was not met before timeout")


def _open_live(client, auth, fake_client, key="k-voice"):
    agent_id = _make_agent(client, auth)
    res = client.post("/api/v1/live/sessions", json={
        "agent_id": agent_id, "sdp_offer": "v=0 offer", "idempotency_key": key,
    }, headers=auth)
    assert res.status_code == 201, res.text
    live_id = res.json()["live_session_id"]
    # Wait for the sideband loop to attach.
    _wait_for(lambda: live_id in manager_mod.get_manager()._runtimes
              and manager_mod.get_manager()._runtimes[live_id].connection is not None)
    return live_id


def _register_ask_user_hitl(
    *,
    live_id: str,
    hitl_id: str,
    run_id: str,
    questions: list[dict],
):
    questions_data = build_questions_data(questions)
    hitl_service.register_run_and_questions(
        run_id=hitl_id,
        handler="agents.ask_user",
        checkpoint=json.dumps({
            "domain": "agent",
            "run_id": run_id,
            "question_set_id": "qset_1",
            "questions": questions_data,
        }),
        question_set_id="qset_1",
        questions_data=questions_data,
        title="会話内の要件確認",
        description="Agent 確認質問",
        display_type="in_conversation_question",
    )
    return questions_data


def _setup_fake_run(monkeypatch, *, run_id="arun_voice1", hitl_id: str | None = None,
                    initial_status="waiting_user", assistant_text="予定を確認しました。",
                    created_hitl_run_ids=None):
    state = {
        "run": {
            "run_id": run_id,
            "status": initial_status,
            "hitl_run_id": hitl_id,
            "assistant_message_id": "amsg_voice_a",
            "created_hitl_run_ids": created_hitl_run_ids or [],
            "error_message": None,
        },
        "content": "",
        "start_text": "",
    }

    def fake_start(session_id, content, **kw):
        state["start_text"] = content
        return ({"message_id": "amsg_voice_u"}, dict(state["run"]))

    def fake_get_run(rid, conn=None):
        return dict(state["run"])

    def fake_get_message(mid, conn=None):
        if mid == "amsg_voice_a":
            return {"content": assistant_text}
        return {"content": ""}

    monkeypatch.setattr(agent_store, "start_queued_run", fake_start)
    monkeypatch.setattr(agent_store, "get_run", fake_get_run)
    monkeypatch.setattr(agent_store, "get_message", fake_get_message)
    return state


def _send_delegation(fake_client, *, live_id, delegation_id="item_voice1",
                     user_text="明日の予定を教えて", offset_ms=2000, start_ms=1000):
    fake_client.events.append(SimpleNamespace(
        type="session.input_transcript.delta", event_id=f"ev-u-{delegation_id}",
        delta=user_text, start_ms=start_ms, end_ms=start_ms + 500))
    fake_client.events.append(SimpleNamespace(
        type="session.delegation.created", event_id=f"ev-d-{delegation_id}",
        offset_ms=offset_ms,
        delegation=SimpleNamespace(id=delegation_id, target="client", type="delegation")))


def _append_user_voice(fake_client, *, text, start_ms=3000, end_ms=3600, event_id="ev-ans1"):
    fake_client.events.append(SimpleNamespace(
        type="session.input_transcript.delta", event_id=event_id,
        delta=text, start_ms=start_ms, end_ms=end_ms))


def _commentary(fake_client, delegation_id=None):
    return [a for a in fake_client.appends
            if a[0] == "commentary" and (delegation_id is None or a[1] == delegation_id)]


def test_voice_choice_answer_saves_provenance_and_delivers_resumed_result(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-choice2")
    hitl_id = "hitl_ask_choice2"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_voice2",
        questions=[{
            "question_id": "q1", "question": "どちらにしますか",
            "choices": [
                {"value": "yes", "label": "はい"},
                {"value": "no", "label": "いいえ"},
            ],
        }],
    )
    state = _setup_fake_run(
        monkeypatch, run_id="arun_voice2", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_choice")
    _wait_for(lambda: _commentary(fake_client, "item_choice"))
    _wait_for(lambda: hitl_store.get_run(hitl_id)["status"] == "pending_user")
    time.sleep(0.15)
    _append_user_voice(fake_client, text="いいえ", event_id="ev-no")
    _wait_for(lambda: hitl_store.get_question(hitl_id, "qset_1", "q1")["status"] == "answered")
    q = hitl_store.get_question(hitl_id, "qset_1", "q1")
    assert q["answer"]["value"] == "no"
    _wait_for(lambda: hitl_store.get_run(hitl_id)["status"] == "ready_to_resume")
    answers = rt_store.list_voice_answers(live_id)
    assert len(answers) == 1
    assert answers[0]["question_key"] == "q1"
    assert answers[0]["answered_via"] == "voice"
    assert answers[0]["fragment_ids"]

    state["run"]["status"] = "succeeded"
    _wait_for(lambda: rt_store.get_delegation(live_id, "item_choice")["status"] == "succeeded")
    _wait_for(lambda: any("予定を確認しました。" in a[2] for a in _commentary(fake_client, "item_choice")))
    snap = client.get(f"/api/v1/live/sessions/{live_id}", headers=auth).json()
    assert snap["voice_answers"][0]["hitl_run_id"] == hitl_id
    record = client.get(f"/api/v1/live/sessions/{live_id}/record", headers=auth).json()
    assert record["voice_answers"][0]["question_key"] == "q1"
    res = client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)
    assert res.status_code == 200


def test_voice_free_text_is_saved_as_raw_utterance_without_confirmation(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-free")
    hitl_id = "hitl_ask_free"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_free",
        questions=[{
            "question_id": "q_when", "question": "いつにしますか",
            "choices": [{"value": "tomorrow", "label": "明日"}],
        }],
    )
    fake_interpreter.answer_result = vh.VoiceInterpretation(
        intent="answer", kind="other")
    state = _setup_fake_run(monkeypatch, run_id="arun_free", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_free")
    _wait_for(lambda: _commentary(fake_client, "item_free"))
    time.sleep(0.12)
    _append_user_voice(fake_client, text="来週の火曜の午後", event_id="ev-free")
    _wait_for(lambda: hitl_store.get_question(hitl_id, "qset_1", "q_when")["status"] == "answered")
    q = hitl_store.get_question(hitl_id, "qset_1", "q_when")
    assert q["answer"] == {"value": "other", "comment": "来週の火曜の午後"}
    assert fake_interpreter.answer_calls == [("q_when", "来週の火曜の午後")]
    state["run"]["status"] = "succeeded"
    _wait_for(lambda: rt_store.get_delegation(live_id, "item_free")["status"] == "succeeded")
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_voice_ambiguous_reasks_then_falls_back_to_ui(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-amb")
    hitl_id = "hitl_ask_amb"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_amb",
        questions=[{
            "question_id": "q_amb", "question": "どれにしますか",
            "choices": [
                {"value": "a", "label": "リンゴ"},
                {"value": "b", "label": "バナナ"},
            ],
        }],
    )
    fake_interpreter.answer_result = vh.VoiceInterpretation(intent="ambiguous")
    state = _setup_fake_run(monkeypatch, run_id="arun_amb", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_amb")
    _wait_for(lambda: _commentary(fake_client, "item_amb"))
    base_commentary = len(_commentary(fake_client, "item_amb"))
    for i in range(3):
        time.sleep(0.15)
        _append_user_voice(
            fake_client, text=f"よくわからない{i}", start_ms=3000 + i * 1000,
            end_ms=3500 + i * 1000, event_id=f"ev-amb-{i}")
        _wait_for(lambda i=i: len(fake_interpreter.answer_calls) == i + 1)
        if i < 2:
            _wait_for(lambda i=i: len(_commentary(fake_client, "item_amb")) >= base_commentary + i + 1)
    _wait_for(lambda: len(fake_interpreter.answer_calls) == 3)
    assert hitl_store.get_question(hitl_id, "qset_1", "q_amb")["status"] == "pending"
    assert rt_store.list_voice_answers(live_id) == []
    # Voice collection ends after exceeding the reask limit; pending remains.
    _wait_for(lambda: _commentary(fake_client, "item_amb"))
    _wait_for(lambda: manager_mod.get_manager()._runtimes[live_id].voice_slot is None)
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_voice_not_answer_is_ignored_without_saving(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-na")
    hitl_id = "hitl_ask_na"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_na",
        questions=[{
            "question_id": "q_na", "question": "どれにしますか",
            "choices": [{"value": "a", "label": "リンゴ"}],
        }],
    )
    fake_interpreter.answer_result = vh.VoiceInterpretation(intent="not_answer")
    _setup_fake_run(monkeypatch, run_id="arun_na", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_na")
    _wait_for(lambda: _commentary(fake_client, "item_na"))
    time.sleep(0.12)
    _append_user_voice(fake_client, text="別の用事があるんだけど", event_id="ev-na")
    _wait_for(lambda: len(fake_interpreter.answer_calls) == 1)
    assert hitl_store.get_question(hitl_id, "qset_1", "q_na")["status"] == "pending"
    assert rt_store.list_voice_answers(live_id) == []
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_voice_cancel_requires_confirmation_and_cancels_runs(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-cancel")
    hitl_id = "hitl_ask_cancel"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_cancel",
        questions=[{
            "question_id": "q_c", "question": "どれにしますか",
            "choices": [{"value": "a", "label": "リンゴ"}],
        }],
    )
    fake_interpreter.answer_result = vh.VoiceInterpretation(intent="cancel")
    fake_interpreter.confirm_result = "no"
    _setup_fake_run(monkeypatch, run_id="arun_cancel", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_cancel")
    _wait_for(lambda: _commentary(fake_client, "item_cancel"))
    time.sleep(0.12)
    _append_user_voice(fake_client, text="キャンセル", event_id="ev-c1")
    _wait_for(lambda: len(fake_interpreter.answer_calls) == 1)
    time.sleep(0.15)
    assert hitl_store.get_run(hitl_id)["status"] == "pending_user"
    _append_user_voice(fake_client, text="いいえ", start_ms=5000, end_ms=5300, event_id="ev-c2")
    _wait_for(lambda: len(fake_interpreter.confirm_calls) == 1)
    assert hitl_store.get_run(hitl_id)["status"] == "pending_user"
    # Confirm once more and affirm.
    fake_interpreter.confirm_result = "yes"
    time.sleep(0.15)
    _append_user_voice(fake_client, text="キャンセル", start_ms=7000, end_ms=7300, event_id="ev-c3")
    _wait_for(lambda: len(fake_interpreter.answer_calls) == 2)
    time.sleep(0.15)
    _append_user_voice(fake_client, text="はい", start_ms=9000, end_ms=9300, event_id="ev-c4")
    _wait_for(lambda: hitl_store.get_run(hitl_id)["status"] == "cancelled")
    _wait_for(lambda: rt_store.get_delegation(live_id, "item_cancel")["status"] == "cancelled")
    assert rt_store.get_delegation(live_id, "item_cancel")["cancel_reason"] == "voice_cancel"
    assert hitl_store.get_question(hitl_id, "qset_1", "q_c")["status"] == "cancelled"
    assert rt_store.list_voice_answers(live_id) == []
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_sensitive_question_is_not_read_or_voice_answered(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-sens")
    hitl_id = "hitl_ask_sens"
    secret_question = "APIキーを教えてください"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_sens",
        questions=[{
            "question_id": "q_s", "question": secret_question,
            "sensitive": True,
            "choices": [{"value": "a", "label": "おぼえている"}],
        }],
    )
    _setup_fake_run(monkeypatch, run_id="arun_sens", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_sens")
    _wait_for(lambda: any(a[1] == "item_sens" for a in fake_client.appends))
    time.sleep(0.15)
    assert secret_question not in "\n".join(a[2] for a in fake_client.appends)
    _append_user_voice(fake_client, text="sk-secret-value", event_id="ev-sens")
    time.sleep(0.2)
    assert fake_interpreter.answer_calls == []
    assert hitl_store.get_question(hitl_id, "qset_1", "q_s")["status"] == "pending"
    assert rt_store.list_voice_answers(live_id) == []
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_inline_ui_answer_wins_over_voice_collection(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-race")
    hitl_id = "hitl_ask_race"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_race",
        questions=[{
            "question_id": "q_r", "question": "どちらにしますか",
            "choices": [
                {"value": "a", "label": "はい"},
                {"value": "b", "label": "いいえ"},
            ],
        }],
    )
    _setup_fake_run(monkeypatch, run_id="arun_race", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_race")
    _wait_for(lambda: _commentary(fake_client, "item_race"))
    time.sleep(0.15)
    # Simulate the inline UI submitting first.
    hitl_service.submit_answer(
        hitl_id, "qset_1", "q_r", {"value": "a", "comment": None})
    _wait_for(lambda: manager_mod.get_manager()._runtimes[live_id].voice_slot is None)
    _append_user_voice(fake_client, text="いいえ", event_id="ev-race")
    time.sleep(0.25)
    q = hitl_store.get_question(hitl_id, "qset_1", "q_r")
    assert q["answer"]["value"] == "a"
    assert rt_store.list_voice_answers(live_id) == []
    assert fake_interpreter.answer_calls == []
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_new_delegation_stops_old_voice_collection_and_keeps_question_pending(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-super")
    hitl_id = "hitl_ask_super"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_super",
        questions=[{
            "question_id": "q_sup", "question": "どちらにしますか",
            "choices": [{"value": "a", "label": "はい"}],
        }],
    )
    state = _setup_fake_run(monkeypatch, run_id="arun_super", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_super1")
    _wait_for(lambda: _commentary(fake_client, "item_super1"))
    time.sleep(0.12)
    # Second delegation arrives while the first question awaits an answer.
    def fake_start(session_id, content, **kw):
        return ({"message_id": "amsg_u2"}, {
            "run_id": "arun_super2", "status": "succeeded",
            "assistant_message_id": "amsg_voice_a",
            "created_hitl_run_ids": [], "error_message": None,
        })

    monkeypatch.setattr(agent_store, "start_queued_run", fake_start)
    monkeypatch.setattr(agent_store, "get_run", lambda rid, conn=None: (
        dict(state["run"]) if rid == "arun_super" else {
            "run_id": "arun_super2", "status": "succeeded",
            "assistant_message_id": "amsg_voice_a",
            "created_hitl_run_ids": [], "error_message": None,
        }))
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_super2",
                     user_text="別の用事を頼む", offset_ms=5000, start_ms=3000)
    _wait_for(lambda: (rt_store.get_delegation(live_id, "item_super2") or {}).get("status") == "succeeded")
    _wait_for(lambda: manager_mod.get_manager()._runtimes[live_id].voice_slot is None)
    assert hitl_store.get_question(hitl_id, "qset_1", "q_sup")["status"] == "pending"
    # Old question voice answer is no longer collected.
    _append_user_voice(fake_client, text="はい", event_id="ev-old-ans")
    time.sleep(0.2)
    assert rt_store.list_voice_answers(live_id) == []
    assert hitl_store.get_question(hitl_id, "qset_1", "q_sup")["status"] == "pending"
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_voice_answer_timeout_falls_back_to_ui_without_saving(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    monkeypatch.setattr(manager_mod, "VOICE_ANSWER_TIMEOUT_S", 0.15)
    live_id = _open_live(client, auth, fake_client, key="k-timeout")
    hitl_id = "hitl_ask_timeout"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_timeout",
        questions=[{
            "question_id": "q_t", "question": "どちらにしますか",
            "choices": [{"value": "a", "label": "リンゴ"}],
        }],
    )
    _setup_fake_run(monkeypatch, run_id="arun_timeout", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_timeout")
    _wait_for(lambda: _commentary(fake_client, "item_timeout"))
    before = len(_commentary(fake_client, "item_timeout"))
    _wait_for(lambda: manager_mod.get_manager()._runtimes[live_id].voice_slot is None)
    assert len(_commentary(fake_client, "item_timeout")) > before
    assert hitl_store.get_question(hitl_id, "qset_1", "q_t")["status"] == "pending"
    assert rt_store.list_voice_answers(live_id) == []
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_declined_proposal_is_not_announced_and_cancel_is_silent(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-decl")
    proposal_id = "hitl_cal_declined"
    hitl_service.register_run_and_questions(
        run_id=proposal_id,
        handler="calendar.add_approved_event",
        checkpoint=json.dumps({"type": "calendar_event", "phase": "awaiting_approval"}),
        question_set_id="confirm_calendar",
        questions_data=[{
            "question_key": "action",
            "question_type": "select",
            "display_text": "登録しますか？",
            "choices": [{"value": "approve", "label": "承認"},
                        {"value": "decline", "label": "登録しない"}],
            "is_required": 1,
            "context_json": {"type": "calendar_event", "event": {"title": "予定X"}},
        }],
        title="予定X",
        display_type="カレンダー登録",
    )
    _setup_fake_run(
        monkeypatch, run_id="arun_decl", hitl_id=None,
        initial_status="succeeded", created_hitl_run_ids=[proposal_id])
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_decl")
    _wait_for(lambda: (rt_store.get_delegation(live_id, "item_decl") or {}).get("status") == "succeeded")
    _wait_for(lambda: len(_commentary(fake_client, "item_decl")) >= 1)
    hitl_service.submit_answer(
        proposal_id, "confirm_calendar", "action",
        {"value": "decline", "comment": None})
    from obsidian_ai_hub.database import get_db_connection
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE hitl_runs SET status='completed', checkpoint=? WHERE run_id=?",
                (json.dumps({"type": "calendar_event", "phase": "declined"}), proposal_id),
            )
    finally:
        conn.close()
    before = len(fake_client.appends)
    time.sleep(0.2)
    assert len(fake_client.appends) == before
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_runtime_tool_ids_ask_user_switch_and_status(monkeypatch):
    from obsidian_ai_hub.agents import runtime

    monkeypatch.setattr(app_config, "REALTIME_ASK_USER_ENABLED", True)
    assert "ask_user" in runtime._resolve_run_tool_ids(
        ["web_search"], session_source="realtime")
    monkeypatch.setattr(app_config, "REALTIME_ASK_USER_ENABLED", False)
    assert "ask_user" not in runtime._resolve_run_tool_ids(
        ["ask_user", "web_search"], session_source="realtime")
    assert "ask_user" in runtime._resolve_run_tool_ids(
        ["web_search"], session_source="chat")
    assert "ask_user" not in runtime._resolve_run_tool_ids(
        ["web_search"], session_source="chat", disable_ask_user=True)


def test_multi_question_ask_user_saves_progressively_and_continues_after_ui_answer(
    client, auth, fake_client, fake_interpreter, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-multi")
    hitl_id = "hitl_ask_multi"
    _register_ask_user_hitl(
        live_id=live_id, hitl_id=hitl_id, run_id="arun_multi",
        questions=[
            {
                "question_id": "q1", "question": "1つ目は？",
                "choices": [
                    {"value": "a", "label": "リンゴ"},
                    {"value": "b", "label": "バナナ"},
                ],
            },
            {
                "question_id": "q2", "question": "2つ目は？",
                "choices": [
                    {"value": "c", "label": "牛乳"},
                    {"value": "d", "label": "パン"},
                ],
            },
        ],
    )
    _setup_fake_run(monkeypatch, run_id="arun_multi", hitl_id=hitl_id)
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_multi")
    _wait_for(lambda: _commentary(fake_client, "item_multi"))
    time.sleep(0.12)
    _append_user_voice(fake_client, text="リンゴ", event_id="ev-m1")
    _wait_for(lambda: hitl_store.get_question(hitl_id, "qset_1", "q1")["status"] == "answered")
    assert hitl_store.get_question(hitl_id, "qset_1", "q2")["status"] == "pending"
    assert hitl_store.get_run(hitl_id)["status"] == "pending_user"
    answers = rt_store.list_voice_answers(live_id)
    assert [a["question_key"] for a in answers] == ["q1"]
    # User answers the second question in the inline UI instead of by voice.
    time.sleep(0.15)
    hitl_service.submit_answer(
        hitl_id, "qset_1", "q2", {"value": "d", "comment": None})
    _wait_for(lambda: hitl_store.get_run(hitl_id)["status"] == "ready_to_resume")
    q2 = hitl_store.get_question(hitl_id, "qset_1", "q2")
    assert q2["answer"]["value"] == "d"
    assert [a["question_key"] for a in rt_store.list_voice_answers(live_id)] == ["q1"]
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)


def test_voice_hitl_unit_contract():
    from obsidian_ai_hub.agents.ask_user import build_questions_data

    qs = build_questions_data([{
        "question_id": "q1",
        "question": "パスワードは？",
        "sensitive": True,
        "choices": [{"value": "yes", "label": "はい"}],
    }])
    assert qs[0]["context_json"] == {"type": "ask_user", "sensitive": True}
    assert vh.question_is_sensitive(qs[0]) is True

    question = {
        "question_key": "q1",
        "display_text": "どちらにしますか",
        "choices": [
            {"value": "yes", "label": "はい"},
            {"value": "no", "label": "いいえ"},
            {"value": "other", "label": "その他（自由入力）"},
        ],
    }
    assert vh.match_choice_exact(" はい。", question["choices"])["value"] == "yes"
    assert vh.match_choice_exact("その他", question["choices"]) is None
    reading = vh.question_reading_text({**question, "prompt": "説明文は読まない"})
    assert "どちらにしますか" in reading
    assert "はい" in reading and "いいえ" in reading
    assert "説明文は読まない" not in reading

    outcome, payload = vh.validate_interpretation(
        question,
        vh.VoiceInterpretation(intent="answer", kind="choice", choice_value="no"),
        "違う方",
    )
    assert outcome == "answer" and payload == {"value": "no", "comment": None}
    outcome, payload = vh.validate_interpretation(
        question,
        vh.VoiceInterpretation(intent="answer", kind="choice", choice_value="unknown"),
        "謎",
    )
    assert outcome == "ambiguous" and payload is None
    outcome, payload = vh.validate_interpretation(
        question,
        vh.VoiceInterpretation(intent="answer", kind="other"),
        "来週の火曜",
    )
    assert outcome == "answer" and payload == {"value": "other", "comment": "来週の火曜"}
    outcome, payload = vh.validate_interpretation(
        question,
        vh.VoiceInterpretation(intent="answer", kind="other"),
        "その他（自由入力）",
    )
    assert outcome == "ambiguous" and payload is None

    run = {
        "title": "テスト予定",
        "description": "SECRET_DESCRIPTION",
        "display_type": "カレンダー登録",
    }
    proposal_qs = [{
        "context_json": {
            "type": "calendar_event",
            "event": {"title": "テスト予定", "start_time": "2026-12-22T10:00:00+09:00"},
            "content": "SECRET_RAW_CONTENT",
        }
    }]
    notification = vh.hitl_notification_text(run, proposal_qs)
    assert "テスト予定" in notification
    assert "SECRET_DESCRIPTION" not in notification
    assert "SECRET_RAW_CONTENT" not in notification
    declined = vh.hitl_result_was_declined(
        {"checkpoint": json.dumps({"phase": "declined"})},
        [{"answer": {"value": "decline"}}],
    )
    assert declined is True


def test_hitl_proposal_notifies_with_safe_summary_and_delivers_result(
    client, auth, fake_client, monkeypatch
):
    live_id = _open_live(client, auth, fake_client, key="k-prop")
    proposal_id = "hitl_cal_1"
    hitl_service.register_run_and_questions(
        run_id=proposal_id,
        handler="calendar.add_approved_event",
        checkpoint=json.dumps({"type": "calendar_event"}),
        question_set_id="confirm_calendar",
        questions_data=[{
            "question_key": "action",
            "question_type": "select",
            "display_text": "この内容をカレンダーに登録しますか？",
            "choices": [{"value": "approve", "label": "承認"},
                        {"value": "decline", "label": "登録しない"}],
            "is_required": 1,
            "context_json": {
                "type": "calendar_event",
                "event": {"title": "テスト予定", "start_time": "2026-12-22T10:00:00+09:00"},
                "content": "SECRET_RAW_CONTENT",
            },
        }],
        title="テスト予定",
        description="SECRET_DESCRIPTION",
        display_type="カレンダー登録",
    )
    _setup_fake_run(
        monkeypatch, run_id="arun_prop", hitl_id=None,
        initial_status="succeeded", created_hitl_run_ids=[proposal_id])
    _send_delegation(fake_client, live_id=live_id, delegation_id="item_prop")
    _wait_for(lambda: (rt_store.get_delegation(live_id, "item_prop") or {}).get("status") == "succeeded")
    _wait_for(lambda: "テスト予定" in "\n".join(a[2] for a in _commentary(fake_client, "item_prop")))
    notes = [a[2] for a in _commentary(fake_client, "item_prop")]
    joined = "\n".join(notes)
    assert "テスト予定" in joined
    assert "SECRET_RAW_CONTENT" not in joined
    assert "SECRET_DESCRIPTION" not in joined

    before_results = len(_commentary(fake_client, "item_prop"))

    # Simulate the HITL handler completing on approval.
    from obsidian_ai_hub.database import get_db_connection

    conn = get_db_connection()
    try:
        with conn:
            conn.execute("UPDATE hitl_runs SET status='completed' WHERE run_id=?", (proposal_id,))
    finally:
        conn.close()
    _wait_for(lambda: len(_commentary(fake_client, "item_prop")) > before_results)
    client.post(f"/api/v1/live/sessions/{live_id}/close", headers=auth)
