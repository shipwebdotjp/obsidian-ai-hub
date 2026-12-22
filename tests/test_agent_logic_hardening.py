"""Regression tests for agent/coding run store hardening and runtime fixes."""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from obsidian_ai_hub.agents import registry, runtime
from obsidian_ai_hub.agents import skills as skills_module
from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.agents.store_parts import common as agent_common
from obsidian_ai_hub.coding import store as coding_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.utils import execution_logger


class _InterceptConnection:
    """Connection proxy that runs a hook when a query matches a fragment."""

    def __init__(self, inner, fragment: str, callback):
        self._inner = inner
        self._fragment = fragment
        self._callback = callback
        self._triggered = False

    def execute(self, sql, params=()):
        cursor = self._inner.execute(sql, params)
        if not self._triggered and self._fragment in sql:
            self._triggered = True
            self._callback()
        return cursor

    def __enter__(self):
        self._inner.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._inner.__exit__(exc_type, exc, tb)

    def __getattr__(self, name):
        return getattr(self._inner, name)


_ACTIVE_GUARD_FRAGMENT = (
    "SELECT run_id FROM agent_runs WHERE session_id = ? AND status IN"
)


def _insert_race_agent_run(
    session_id: str,
    *,
    run_id: str | None = None,
    idempotency_key: str | None = None,
    idempotency_hash: str | None = None,
) -> tuple[str, str]:
    run_id = run_id or f"arun_race_{uuid.uuid4().hex[:8]}"
    msg_id = f"amsg_race_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            seq = conn.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM agent_messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO agent_messages (
                    message_id, session_id, sequence, role, content, created_at
                ) VALUES (?, ?, ?, 'user', ?, ?)
                """,
                (msg_id, session_id, seq, "winner", now),
            )
            conn.execute(
                """
                INSERT INTO agent_runs (
                    run_id, session_id, user_message_id, assistant_message_id, status,
                    used_tools_json, created_hitl_run_ids_json, error_message,
                    started_at, finished_at, idempotency_key, idempotency_hash
                ) VALUES (?, ?, ?, NULL, 'running', '[]', '[]', NULL, ?, NULL, ?, ?)
                """,
                (run_id, session_id, msg_id, now, idempotency_key, idempotency_hash),
            )
    finally:
        conn.close()
    return msg_id, run_id


def _legacy_agent_connection(tmp_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(tmp_path / "legacy.sqlite3"))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE agents (
            agent_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            system_prompt TEXT NOT NULL,
            provider TEXT,
            model TEXT,
            tool_ids_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE agent_sessions (
            session_id TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            title TEXT NOT NULL,
            source TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO agents (agent_id, name, system_prompt, tool_ids_json, created_at, updated_at)"
        " VALUES ('agent_legacy', 'Legacy', 'P', '[]', 't', 't')"
    )
    conn.commit()
    return conn


def test_write_transaction_preserves_original_error_when_rollback_fails():
    class _RollbackFailConnection:
        def __init__(self):
            self.in_transaction = True

        def execute(self, sql, params=()):
            if "ROLLBACK TO SAVEPOINT" in sql:
                raise sqlite3.OperationalError("no such savepoint")
            return None

    with pytest.raises(RuntimeError, match="body failure"):
        with agent_common.write_transaction(_RollbackFailConnection(), False):
            raise RuntimeError("body failure")


def test_coding_start_queued_run_cleans_message_on_non_integrity_failure(
    test_memory_db_path, coding_session_factory, monkeypatch
):
    session = coding_session_factory()
    sid = session["session_id"]
    real_has_column = coding_store._has_column

    def fake_has_column(conn, table, column):
        if table == "coding_runs" and column == "idempotency_key":
            return False
        if table == "coding_runs" and column == "slash_invocation_json":
            return True
        return real_has_column(conn, table, column)

    monkeypatch.setattr(coding_store, "_has_column", fake_has_column)
    with pytest.raises(ValueError):
        coding_store.start_queued_run(
            sid, "hello", slash_invocation={"kind": "skill", "name": "x"}
        )
    assert coding_store.list_messages(sid) == []
    assert coding_store.list_runs_for_session(sid) == []


def test_create_session_legacy_schema_without_is_ephemeral(tmp_path):
    conn = _legacy_agent_connection(tmp_path)
    try:
        session = agent_store.create_session(
            "agent_legacy", title="legacy", ephemeral=False, conn=conn
        )
        assert session["title"] == "legacy"
        assert session["is_ephemeral"] is False

        with pytest.raises(ValueError):
            agent_store.create_session(
                "agent_legacy", title="ephemeral", ephemeral=True, conn=conn
            )

        conn.commit()
        rows = conn.execute("SELECT title FROM agent_sessions").fetchall()
        assert [row["title"] for row in rows] == ["legacy"]
    finally:
        conn.close()


def test_agent_start_queued_run_single_active_race_reports_active(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(name="Race Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]
    race_state: dict[str, str] = {}

    def inject_winner():
        msg_id, run_id = _insert_race_agent_run(sid)
        race_state["msg_id"] = msg_id
        race_state["run_id"] = run_id

    real_get_db_connection = agent_common.get_db_connection
    monkeypatch.setattr(
        agent_common,
        "get_db_connection",
        lambda: _InterceptConnection(
            real_get_db_connection(), _ACTIVE_GUARD_FRAGMENT, inject_winner
        ),
    )

    with pytest.raises(ValueError, match="active"):
        agent_store.start_queued_run(sid, "loser")

    assert [m["message_id"] for m in agent_store.list_messages(sid)] == [
        race_state["msg_id"]
    ]
    assert [r["run_id"] for r in agent_store.list_runs(sid)] == [
        race_state["run_id"]
    ]
    assert agent_store.get_run(race_state["run_id"])["status"] == "running"


def test_agent_start_queued_run_idempotency_race_replay_and_conflict(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(name="Idem Race Agent", system_prompt="P")
    expected_hash = agent_store.compute_idempotency_hash("hello")

    # Matching hash: replay the concurrent winner, dropping our duplicate message.
    session_replay = agent_store.create_session(agent["agent_id"])
    sid_replay = session_replay["session_id"]
    replay_state: dict[str, str] = {}

    def inject_same(session_id, key, hash_value):
        def _inject():
            msg_id, run_id = _insert_race_agent_run(
                session_id, idempotency_key=key, idempotency_hash=hash_value
            )
            if session_id == sid_replay:
                replay_state["msg_id"] = msg_id
                replay_state["run_id"] = run_id
            else:
                conflict_state["msg_id"] = msg_id
                conflict_state["run_id"] = run_id

        return _inject

    conflict_state: dict[str, str] = {}
    session_conflict = agent_store.create_session(agent["agent_id"])
    sid_conflict = session_conflict["session_id"]

    real_get_db_connection = agent_common.get_db_connection
    current_session = {"sid": sid_replay, "hash": expected_hash}

    def get_conn():
        sid = current_session["sid"]
        return _InterceptConnection(
            real_get_db_connection(),
            _ACTIVE_GUARD_FRAGMENT,
            inject_same(sid, "key-race", current_session["hash"]),
        )

    monkeypatch.setattr(agent_common, "get_db_connection", get_conn)

    msg, run = agent_store.start_queued_run(
        sid_replay,
        "hello",
        idempotency_key="key-race",
        idempotency_hash=expected_hash,
    )
    assert msg["message_id"] == replay_state["msg_id"]
    assert run["run_id"] == replay_state["run_id"]
    assert len(agent_store.list_messages(sid_replay)) == 1
    assert len(agent_store.list_runs(sid_replay)) == 1

    # Different hash: reject as an idempotency conflict and clean up our message.
    current_session["sid"] = sid_conflict
    current_session["hash"] = "concurrent-different-hash"
    with pytest.raises(ValueError, match="conflict"):
        agent_store.start_queued_run(
            sid_conflict,
            "hello",
            idempotency_key="key-race",
            idempotency_hash=expected_hash,
        )
    assert [m["message_id"] for m in agent_store.list_messages(sid_conflict)] == [
        conflict_state["msg_id"]
    ]
    assert len(agent_store.list_runs(sid_conflict)) == 1


def test_start_user_run_rejects_active_run_without_orphan_message(test_memory_db_path):
    agent = agent_store.create_agent(name="User Guard Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]

    _msg, run = agent_store.start_user_run(sid, "first")
    assert run["status"] == "running"
    with pytest.raises(ValueError, match="active"):
        agent_store.start_user_run(sid, "second")

    assert len(agent_store.list_messages(sid)) == 1
    assert len(agent_store.list_runs(sid)) == 1

    agent_store.complete_run(run["run_id"], "answer")
    _msg2, run2 = agent_store.start_user_run(sid, "second")
    assert run2["status"] == "running"


def test_start_user_run_handles_active_race_and_rolls_back_message(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(name="User Race Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]
    race_state: dict[str, str] = {}

    def inject_winner():
        msg_id, run_id = _insert_race_agent_run(sid)
        race_state["msg_id"] = msg_id
        race_state["run_id"] = run_id

    real_get_db_connection = agent_common.get_db_connection
    monkeypatch.setattr(
        agent_common,
        "get_db_connection",
        lambda: _InterceptConnection(
            real_get_db_connection(), _ACTIVE_GUARD_FRAGMENT, inject_winner
        ),
    )

    with pytest.raises(ValueError, match="active"):
        agent_store.start_user_run(sid, "loser")

    assert [m["message_id"] for m in agent_store.list_messages(sid)] == [
        race_state["msg_id"]
    ]
    assert [r["run_id"] for r in agent_store.list_runs(sid)] == [
        race_state["run_id"]
    ]


def test_start_user_run_with_caller_connection_keeps_transaction_and_guard(
    test_memory_db_path,
):
    agent = agent_store.create_agent(name="Conn User Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]
    conn = get_db_connection()
    try:
        msg, run = agent_store.start_user_run(sid, "first", conn=conn)
        assert msg["content"] == "first"
        assert run["status"] == "running"
        with pytest.raises(ValueError, match="active"):
            agent_store.start_user_run(sid, "second", conn=conn)
        rows = conn.execute(
            "SELECT message_id FROM agent_messages WHERE session_id = ?", (sid,)
        ).fetchall()
        assert [row["message_id"] for row in rows] == [msg["message_id"]]
        conn.commit()
    finally:
        conn.close()

    assert len(agent_store.list_messages(sid)) == 1


def test_mark_runs_interrupted_only_mine_scopes_and_validates(test_memory_db_path):
    agent = agent_store.create_agent(name="Interrupt Agent", system_prompt="P")
    sessions = [
        agent_store.create_session(agent["agent_id"])["session_id"] for _ in range(3)
    ]
    _, run_a = agent_store.start_queued_run(
        sessions[0], "a", created_instance_id="inst-a"
    )
    _, run_b = agent_store.start_queued_run(
        sessions[1], "b", created_instance_id="inst-b"
    )
    _, run_c = agent_store.start_queued_run(
        sessions[2], "c", created_instance_id="inst-a"
    )

    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_runs SET worker_instance_id = 'inst-b' WHERE run_id = ?;",
                (run_c["run_id"],),
            )
    finally:
        conn.close()

    with pytest.raises(ValueError):
        agent_store.mark_runs_interrupted(only_mine=True, owner_instance_id=None)
    with pytest.raises(ValueError):
        agent_store.mark_runs_interrupted(only_mine=True, owner_instance_id="  ")
    assert agent_store.get_run(run_a["run_id"])["status"] == "queued"

    count = agent_store.mark_runs_interrupted(
        only_mine=True, owner_instance_id="inst-a"
    )
    assert count == 1
    assert agent_store.get_run(run_a["run_id"])["status"] == "interrupted"
    assert agent_store.get_run(run_b["run_id"])["status"] == "queued"
    assert agent_store.get_run(run_c["run_id"])["status"] == "queued"

    # only_mine=False keeps the existing shutdown-wide behavior.
    assert agent_store.mark_runs_interrupted(only_mine=False) == 2
    assert agent_store.get_run(run_b["run_id"])["status"] == "interrupted"
    assert agent_store.get_run(run_c["run_id"])["status"] == "interrupted"


def test_mark_runs_interrupted_legacy_schema_without_ownership_columns(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "legacy_runs.sqlite3"))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(
            """
            CREATE TABLE agent_runs (
                run_id TEXT PRIMARY KEY,
                session_id TEXT,
                status TEXT,
                error_message TEXT,
                finished_at TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO agent_runs (run_id, session_id, status) VALUES ('r1', 's1', 'running')"
        )
        conn.commit()

        assert (
            agent_store.mark_runs_interrupted(
                only_mine=True, owner_instance_id="inst-a", conn=conn
            )
            == 0
        )
        row = conn.execute(
            "SELECT status FROM agent_runs WHERE run_id = 'r1'"
        ).fetchone()
        assert row["status"] == "running"
    finally:
        conn.close()


@pytest.fixture
def coding_session_factory(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@e.com"], cwd=repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
    (repo / "README.md").write_text("# R\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True)

    conn = get_db_connection()
    try:
        cur = conn.execute(
            "INSERT INTO projects (normalized_name, display_name, domain, status, project_path, created_at, updated_at)"
            " VALUES ('hardening-proj', 'Hardening Proj', 'personal', 'active', ?, datetime('now'), datetime('now'));",
            (str(repo),),
        )
        pid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    def make(title: str = "Coding Session"):
        return coding_store.create_session(
            project_id=pid, backend="opencode", repo_path=str(repo), title=title
        )

    return make


def test_coding_mark_own_runs_interrupted_scopes_and_rejects_missing_columns(
    test_memory_db_path, coding_session_factory, monkeypatch
):
    session_a = coding_session_factory("A")
    session_b = coding_session_factory("B")
    _, run_a = coding_store.start_queued_run(
        session_a["session_id"], "a", created_instance_id="inst-a"
    )
    _, run_b = coding_store.start_queued_run(
        session_b["session_id"], "b", created_instance_id="inst-b"
    )

    assert coding_store.mark_own_runs_interrupted("inst-a") == 1
    assert coding_store.get_run(run_a["run_id"])["status"] == "interrupted"
    assert coding_store.get_run(run_b["run_id"])["status"] == "queued"

    with pytest.raises(ValueError):
        coding_store.mark_own_runs_interrupted("   ")

    # Legacy schema path: no ownership columns means do not touch any run.
    monkeypatch.setattr(coding_store, "_has_column", lambda *args, **kwargs: False)
    assert coding_store.mark_own_runs_interrupted("inst-b") == 0
    assert coding_store.get_run(run_b["run_id"])["status"] == "queued"


def test_agent_request_cancel_run_cas_handles_stale_and_terminal(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(name="Cancel Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]
    _, run1 = agent_store.start_queued_run(sid, "one")
    rid1 = run1["run_id"]
    agent_store.transition_run_status(rid1, "failed", finished=True)

    real_get_run = agent_store.get_run
    calls = {"n": 0}

    def stale_running(run_id, conn=None):
        if run_id == rid1 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "running"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(agent_store, "get_run", stale_running)
    result = agent_store.request_cancel_run(rid1)
    assert result["status"] == "failed"
    assert real_get_run(rid1)["status"] == "failed"

    monkeypatch.setattr(agent_store, "get_run", real_get_run)
    _, run2 = agent_store.start_queued_run(sid, "two")
    rid2 = run2["run_id"]
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_runs SET status = 'waiting_user' WHERE run_id = ?;",
                (rid2,),
            )
    finally:
        conn.close()

    calls["n"] = 0

    def stale_running_for_second(run_id, conn=None):
        if run_id == rid2 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "running"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(agent_store, "get_run", stale_running_for_second)
    # A concurrent transition to another non-terminal status still allows
    # cancellation, so the CAS retries against the fresh status.
    result2 = agent_store.request_cancel_run(rid2)
    assert result2["status"] == "cancelling"
    assert real_get_run(rid2)["status"] == "cancelling"

    # Exhausting CAS retries raises a clear conflict instead of overwriting.
    agent_store.transition_run_status(rid2, "cancelled", finished=True)
    _, run3 = agent_store.start_queued_run(sid, "three")
    rid3 = run3["run_id"]
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_runs SET status = 'waiting_user' WHERE run_id = ?;",
                (rid3,),
            )
    finally:
        conn.close()

    def always_stale_running(run_id, conn=None):
        current = real_get_run(run_id, conn=conn)
        assert current is not None
        return {**current, "status": "running"}

    monkeypatch.setattr(agent_store, "get_run", always_stale_running)
    with pytest.raises(ValueError, match="changed concurrently"):
        agent_store.request_cancel_run(rid3)
    assert real_get_run(rid3)["status"] == "waiting_user"


def test_coding_request_cancel_run_cas_handles_stale_and_terminal(
    test_memory_db_path, coding_session_factory, monkeypatch
):
    session = coding_session_factory()
    sid = session["session_id"]
    _, run1 = coding_store.start_queued_run(sid, "one")
    rid1 = run1["run_id"]
    coding_store.transition_run_status(rid1, "failed", finished=True)

    real_get_run = coding_store.get_run
    calls = {"n": 0}

    def stale_queued(run_id, conn=None):
        if run_id == rid1 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "queued"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(coding_store, "get_run", stale_queued)
    result = coding_store.request_cancel_run(rid1)
    assert result["status"] == "failed"
    assert real_get_run(rid1)["status"] == "failed"

    monkeypatch.setattr(coding_store, "get_run", real_get_run)
    _, run2 = coding_store.start_queued_run(sid, "two")
    rid2 = run2["run_id"]
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE coding_runs SET status = 'waiting_user' WHERE run_id = ?;",
                (rid2,),
            )
    finally:
        conn.close()

    calls["n"] = 0

    def stale_running(run_id, conn=None):
        if run_id == rid2 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "running"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(coding_store, "get_run", stale_running)
    result2 = coding_store.request_cancel_run(rid2)
    assert result2["status"] == "cancelling"
    assert real_get_run(rid2)["status"] == "cancelling"

    coding_store.transition_run_status(rid2, "cancelled", finished=True)
    _, run3 = coding_store.start_queued_run(sid, "three")
    rid3 = run3["run_id"]
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE coding_runs SET status = 'waiting_user' WHERE run_id = ?;",
                (rid3,),
            )
    finally:
        conn.close()

    def always_stale_running(run_id, conn=None):
        current = real_get_run(run_id, conn=conn)
        assert current is not None
        return {**current, "status": "running"}

    monkeypatch.setattr(coding_store, "get_run", always_stale_running)
    with pytest.raises(ValueError, match="changed concurrently"):
        coding_store.request_cancel_run(rid3)
    assert real_get_run(rid3)["status"] == "waiting_user"


def test_update_run_hitl_cas_conflict_idempotent_and_notification(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(name="Hitl CAS Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    sid = session["session_id"]
    _, run1 = agent_store.start_queued_run(sid, "one")
    rid1 = run1["run_id"]
    agent_store.transition_run_status(rid1, "running")
    agent_store.complete_run(rid1, "done")
    assert agent_store.get_run(rid1)["status"] == "succeeded"

    real_get_run = agent_store.get_run
    calls = {"n": 0}

    def stale_queued(run_id, conn=None):
        if run_id == rid1 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "queued"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(agent_store, "get_run", stale_queued)
    with patch("obsidian_ai_hub.notifications.publish_notification") as mock_publish:
        with pytest.raises(ValueError, match="changed concurrently"):
            agent_store.update_run_hitl(rid1, "waiting_user")
        assert mock_publish.call_count == 0
    assert real_get_run(rid1)["status"] == "succeeded"

    # Concurrent state already equals the requested status: idempotent no-op.
    monkeypatch.setattr(agent_store, "get_run", real_get_run)
    _, run2 = agent_store.start_queued_run(sid, "two")
    rid2 = run2["run_id"]
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_runs SET status = 'waiting_user' WHERE run_id = ?;",
                (rid2,),
            )
    finally:
        conn.close()

    calls["n"] = 0

    def stale_queued_for_second(run_id, conn=None):
        if run_id == rid2 and calls["n"] == 0:
            calls["n"] += 1
            current = real_get_run(run_id, conn=conn)
            assert current is not None
            return {**current, "status": "queued"}
        return real_get_run(run_id, conn=conn)

    monkeypatch.setattr(agent_store, "get_run", stale_queued_for_second)
    with patch("obsidian_ai_hub.notifications.publish_notification") as mock_publish:
        result = agent_store.update_run_hitl(rid2, "waiting_user")
        assert result["status"] == "waiting_user"
        assert mock_publish.call_count == 0

    # Successful CAS transition publishes exactly once.
    monkeypatch.setattr(agent_store, "get_run", real_get_run)
    session2 = agent_store.create_session(agent["agent_id"])
    _, run3 = agent_store.start_queued_run(session2["session_id"], "three")
    rid3 = run3["run_id"]
    with patch("obsidian_ai_hub.notifications.publish_notification") as mock_publish:
        agent_store.update_run_hitl(rid3, "waiting_user")
        assert mock_publish.call_count == 1


def test_notify_agent_status_change_fails_closed_when_session_lookup_fails(
    test_memory_db_path, monkeypatch, caplog
):
    agent = agent_store.create_agent(name="Notify Fail Agent", system_prompt="P")
    session = agent_store.create_session(agent["agent_id"])
    _, run = agent_store.start_queued_run(session["session_id"], "hello")

    def failing_get_session(session_id):
        raise RuntimeError("session lookup failed")

    monkeypatch.setattr(agent_store, "get_session", failing_get_session)
    with caplog.at_level(logging.WARNING):
        with patch("obsidian_ai_hub.notifications.publish_notification") as mock_publish:
            agent_store.update_run_hitl(run["run_id"], "waiting_user")
            assert mock_publish.call_count == 0
    assert any(record.levelno == logging.WARNING for record in caplog.records)


@pytest.mark.anyio
async def test_generate_agent_stream_resets_run_context_on_tool_resolution_error(
    test_memory_db_path, monkeypatch
):
    agent = agent_store.create_agent(
        name="Context Leak Agent", system_prompt="P"
    )
    session = agent_store.create_session(agent["agent_id"])
    user_msg, run = agent_store.start_user_run(session["session_id"], "hello")

    def failing_resolve(*args, **kwargs):
        raise RuntimeError("tool resolution failed")

    monkeypatch.setattr(runtime, "_resolve_run_tool_ids", failing_resolve)

    with pytest.raises(RuntimeError, match="tool resolution failed"):
        async for _ in runtime.generate_agent_stream(
            agent=agent,
            session=session,
            run=run,
            history_messages=[user_msg],
            user_content="hello",
        ):
            pass

    assert execution_logger.current_agent_run_id.get() is None


def test_delegate_subagent_propagates_notebook_id(monkeypatch):
    child = agent_store.create_agent(name="Notebook Child", system_prompt="P")
    parent = agent_store.create_agent(
        name="Notebook Parent",
        system_prompt="P",
        delegate_agent_ids=[child["agent_id"]],
    )
    captured: dict = {}

    def fake_core(agent, task, trusted_ctx, depth):
        captured["ctx"] = dict(trusted_ctx)
        return {
            "status": "succeeded",
            "agent_id": agent["agent_id"],
            "agent_name": agent["name"],
            "depth": depth,
            "final_answer": "ok",
            "used_tools": [],
            "created_hitl_run_ids": [],
            "error": None,
        }

    monkeypatch.setattr(runtime, "execute_subagent_core", fake_core)
    parent_ctx = {
        "agent_id": parent["agent_id"],
        "session_id": "asess_notebook",
        "run_id": "arun_notebook",
        "user_message_id": "amsg_notebook",
        "user_content": "notebook task",
        "notebook_id": "nb_parent_123",
    }
    runtime.delegate_subagent(child["agent_id"], "task", parent_ctx)
    assert captured["ctx"]["notebook_id"] == "nb_parent_123"


def test_execute_subagent_core_pre_discovers_skills_once(monkeypatch):
    fake_index = SimpleNamespace(
        get_catalog_summary=lambda: [
            {"name": "demo-skill", "description": "Demo skill"}
        ]
    )
    discover_calls: list[int] = []

    def fake_discover():
        discover_calls.append(1)
        return fake_index

    monkeypatch.setattr(skills_module, "discover_skills", fake_discover)

    captured_ctx: dict = {}

    def fake_resolve(tool_ids, trusted_ctx):
        captured_ctx.update(trusted_ctx)
        return []

    monkeypatch.setattr(
        registry, "resolve_tools_with_context", fake_resolve
    )

    agent = {
        "agent_id": "agent_skill",
        "name": "Skill Agent",
        "system_prompt": "P",
        "provider": "openai",
        "model": "gpt-4o",
        "tool_ids": ["skills"],
    }
    mock_llm = MagicMock()
    mock_ai_msg = MagicMock()
    mock_ai_msg.content = "done"
    mock_ai_msg.tool_calls = []
    mock_llm.invoke.return_value = mock_ai_msg
    mock_llm.bind_tools.return_value = mock_llm

    with patch(
        "obsidian_ai_hub.agents.runtime.create_langchain_llm",
        return_value=mock_llm,
    ):
        result = runtime.execute_subagent_core(
            agent=agent,
            task="run skill",
            trusted_ctx={"agent_id": "agent_skill", "session_id": "sess_1"},
            depth=0,
        )

    assert result["status"] == "succeeded"
    assert len(discover_calls) == 1
    assert captured_ctx["skill_index"] is fake_index
    messages = mock_llm.invoke.call_args[0][0]
    assert "demo-skill" in str(messages[0].content)


def test_coding_start_queued_run_single_active_race_reports_active_and_cleans_message(
    test_memory_db_path, coding_session_factory, monkeypatch
):
    session = coding_session_factory()
    sid = session["session_id"]
    real_add_message = coding_store.add_message
    race_state: dict[str, str] = {}

    def racing_add_message(session_id, role, content, run_id=None):
        msg = real_add_message(session_id, role, content, run_id)
        now = datetime.now(timezone.utc).isoformat()
        conn = get_db_connection()
        try:
            with conn:
                seq = conn.execute(
                    "SELECT COALESCE(MAX(sequence), 0) + 1 FROM coding_messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
                race_msg_id = f"cmsg_race_{uuid.uuid4().hex[:8]}"
                race_run_id = f"crun_race_{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO coding_messages (
                        message_id, session_id, sequence, role, content, created_at
                    ) VALUES (?, ?, ?, 'user', 'winner', ?)
                    """,
                    (race_msg_id, session_id, seq, now),
                )
                conn.execute(
                    """
                    INSERT INTO coding_runs (
                        run_id, session_id, user_message_id, status, started_at
                    ) VALUES (?, ?, ?, 'running', ?)
                    """,
                    (race_run_id, session_id, race_msg_id, now),
                )
                race_state["msg_id"] = race_msg_id
                race_state["run_id"] = race_run_id
        finally:
            conn.close()
        return msg

    monkeypatch.setattr(coding_store, "add_message", racing_add_message)
    with pytest.raises(ValueError, match="active"):
        coding_store.start_queued_run(sid, "loser")

    assert [m["message_id"] for m in coding_store.list_messages(sid)] == [
        race_state["msg_id"]
    ]
    assert [r["run_id"] for r in coding_store.list_runs_for_session(sid)] == [
        race_state["run_id"]
    ]


def test_coding_start_queued_run_idempotency_race_replay_and_conflict(
    test_memory_db_path, coding_session_factory, monkeypatch
):
    real_add_message = coding_store.add_message
    expected_hash = coding_store.compute_idempotency_hash("hello")

    def make_racing_add(hash_holder, state_holder):
        def racing_add_message(session_id, role, content, run_id=None):
            msg = real_add_message(session_id, role, content, run_id)
            now = datetime.now(timezone.utc).isoformat()
            conn = get_db_connection()
            try:
                with conn:
                    seq = conn.execute(
                        "SELECT COALESCE(MAX(sequence), 0) + 1 FROM coding_messages WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()[0]
                    race_msg_id = f"cmsg_race_{uuid.uuid4().hex[:8]}"
                    race_run_id = f"crun_race_{uuid.uuid4().hex[:8]}"
                    conn.execute(
                        """
                        INSERT INTO coding_messages (
                            message_id, session_id, sequence, role, content, created_at
                        ) VALUES (?, ?, ?, 'user', 'winner', ?)
                        """,
                        (race_msg_id, session_id, seq, now),
                    )
                    conn.execute(
                        """
                        INSERT INTO coding_runs (
                            run_id, session_id, user_message_id, status, started_at,
                            idempotency_key, idempotency_hash
                        ) VALUES (?, ?, ?, 'running', ?, ?, ?)
                        """,
                        (
                            race_run_id,
                            session_id,
                            race_msg_id,
                            now,
                            "ck-race",
                            hash_holder["hash"],
                        ),
                    )
                    state_holder["msg_id"] = race_msg_id
                    state_holder["run_id"] = race_run_id
            finally:
                conn.close()
            return msg

        return racing_add_message

    session_replay = coding_session_factory("Replay")
    sid_replay = session_replay["session_id"]
    replay_state: dict[str, str] = {}
    hash_holder = {"hash": expected_hash}
    monkeypatch.setattr(
        coding_store,
        "add_message",
        make_racing_add(hash_holder, replay_state),
    )

    msg, run = coding_store.start_queued_run(
        sid_replay,
        "hello",
        idempotency_key="ck-race",
        idempotency_hash=expected_hash,
    )
    assert msg["message_id"] == replay_state["msg_id"]
    assert run["run_id"] == replay_state["run_id"]
    assert len(coding_store.list_messages(sid_replay)) == 1
    assert len(coding_store.list_runs_for_session(sid_replay)) == 1

    session_conflict = coding_session_factory("Conflict")
    sid_conflict = session_conflict["session_id"]
    conflict_state: dict[str, str] = {}
    hash_holder["hash"] = "concurrent-different-hash"
    monkeypatch.setattr(
        coding_store,
        "add_message",
        make_racing_add(hash_holder, conflict_state),
    )

    with pytest.raises(ValueError, match="conflict"):
        coding_store.start_queued_run(
            sid_conflict,
            "hello",
            idempotency_key="ck-race",
            idempotency_hash=expected_hash,
        )
    assert [m["message_id"] for m in coding_store.list_messages(sid_conflict)] == [
        conflict_state["msg_id"]
    ]
    assert len(coding_store.list_runs_for_session(sid_conflict)) == 1
