from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from obsidian_ai_hub.database import get_db_connection

TERMINAL_LIVE_STATUSES = frozenset({"closed", "failed", "recovery_required"})
NON_TERMINAL_LIVE_STATUSES = frozenset({"creating", "starting", "active", "standby", "closing"})
TERMINAL_DELEGATION_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
_SQL_WHITESPACE = (
    "char(9)||char(10)||char(11)||char(12)||char(13)||char(28)||char(29)||char(30)||char(31)"
    "||' '||char(133)||char(160)||char(5760)"
    "||char(8192)||char(8193)||char(8194)||char(8195)||char(8196)||char(8197)"
    "||char(8198)||char(8199)||char(8200)||char(8201)||char(8202)"
    "||char(8232)||char(8233)||char(8239)||char(8287)||char(12288)"
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _conn(conn):
    return conn if conn is not None else get_db_connection()


def _close(conn, owned):
    if owned:
        conn.close()


def _row(row) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def new_live_session_id() -> str:
    return f"rts_{uuid.uuid4().hex[:16]}"


def get_by_idempotency(key: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute("SELECT * FROM realtime_live_sessions WHERE idempotency_key=?", (key,)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def get_live_session(live_session_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute("SELECT * FROM realtime_live_sessions WHERE live_session_id=?", (live_session_id,)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def get_active_live_session(conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        ph = ",".join("?" for _ in NON_TERMINAL_LIVE_STATUSES)
        r = c.execute(
            f"SELECT * FROM realtime_live_sessions WHERE status IN ({ph}) ORDER BY created_at DESC LIMIT 1",
            tuple(sorted(NON_TERMINAL_LIVE_STATUSES)),
        ).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def list_non_terminal(conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        ph = ",".join("?" for _ in NON_TERMINAL_LIVE_STATUSES)
        rows = c.execute(
            f"SELECT * FROM realtime_live_sessions WHERE status IN ({ph}) ORDER BY created_at ASC",
            tuple(sorted(NON_TERMINAL_LIVE_STATUSES)),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def list_live_sessions(*, limit: int = 20, offset: int = 0, conn=None) -> list[dict]:
    """Read-only history list, newest first with a stable tie-breaker."""
    c = _conn(conn)
    owned = conn is None
    try:
        rows = c.execute(
            f"""SELECT s.live_session_id, s.agent_id, s.status, s.inference_state,
                      s.video_enabled,
                      s.finalization_state, s.usage_seconds, s.close_reason, s.last_error,
                      s.resumed_from_live_session_id,
                      s.created_at, s.started_at, s.ended_at,
                      (SELECT COUNT(*) FROM realtime_delegations d
                       WHERE d.live_session_id = s.live_session_id) AS delegation_count,
                      (SELECT COUNT(*) FROM realtime_transcript_fragments f
                       WHERE f.live_session_id = s.live_session_id
                         AND TRIM(f.delta, {_SQL_WHITESPACE}) <> '') AS fragment_count
               FROM realtime_live_sessions s
               ORDER BY s.created_at DESC, s.live_session_id DESC
               LIMIT ? OFFSET ?""",
            (limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def count_live_sessions(conn=None) -> int:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute("SELECT COUNT(*) FROM realtime_live_sessions").fetchone()
        return int(r[0]) if r else 0
    finally:
        _close(c, owned)


def create_live_session(*, live_session_id, idempotency_key, owner_instance_id, agent_id,
                        agent_session_id, model, voice, speech_eagerness, idle_timeout_s,
                        instructions=None, instructions_overrides_json=None,
                        resumed_from_live_session_id=None, video_enabled=False, conn=None) -> dict:
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do():
            c.execute(
                """INSERT INTO realtime_live_sessions
                   (live_session_id,idempotency_key,owner_instance_id,openai_session_id,sdp_answer,agent_id,agent_session_id,
                    model,voice,speech_eagerness,idle_timeout_s,instructions,instructions_overrides_json,
                    resumed_from_live_session_id,video_enabled,
                    status,inference_state,finalization_state,
                    conversation_revision,usage_seconds,created_at,updated_at)
                   VALUES (?,?,?,NULL,NULL,?,?,?,?,?,?,?,?,?,? , 'creating','active','pending',0,0,?,?)""",
                (live_session_id, idempotency_key, owner_instance_id, agent_id, agent_session_id,
                 model, voice, speech_eagerness, idle_timeout_s, instructions,
                 instructions_overrides_json, resumed_from_live_session_id,
                 1 if video_enabled else 0, now, now),
            )
        if owned:
            with c:
                _do()
        else:
            _do()
        return get_live_session(live_session_id, conn=c)  # type: ignore[return-value]
    finally:
        _close(c, owned)


def update_live_session(live_session_id: str, conn=None, **fields) -> None:
    if not fields:
        return
    c = _conn(conn)
    owned = conn is None
    fields = dict(fields)
    fields.setdefault("updated_at", now_iso())
    cols = ", ".join(f"{k}=?" for k in fields)
    try:
        def _do():
            c.execute(f"UPDATE realtime_live_sessions SET {cols} WHERE live_session_id=?",
                      (*fields.values(), live_session_id))
        if owned:
            with c:
                _do()
        else:
            _do()
    finally:
        _close(c, owned)


def touch_client_seen(live_session_id: str, conn=None) -> None:
    update_live_session(live_session_id, conn=conn, last_client_seen_at=now_iso())


def add_fragment(*, live_session_id, speaker, delta, start_ms, end_ms, event_id,
                 source="voice", append_state=None, conn=None) -> bool:
    """Insert fragment; return False if duplicate event_id. Increments revision for user."""
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> bool:
            if event_id:
                exists = c.execute(
                    "SELECT 1 FROM realtime_transcript_fragments WHERE live_session_id=? AND event_id=?",
                    (live_session_id, event_id)).fetchone()
                if exists:
                    return False
            c.execute(
                "INSERT INTO realtime_transcript_fragments "
                "(live_session_id,speaker,delta,start_ms,end_ms,event_id,source,append_state,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (live_session_id, speaker, delta, start_ms, end_ms, event_id, source, append_state, now))
            if speaker == "user":
                c.execute(
                    "UPDATE realtime_live_sessions SET conversation_revision=conversation_revision+1, last_event_at=?, updated_at=? WHERE live_session_id=?",
                    (now, now, live_session_id))
            else:
                c.execute("UPDATE realtime_live_sessions SET last_event_at=?, updated_at=? WHERE live_session_id=?",
                          (now, now, live_session_id))
            return True
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def get_fragment(live_session_id: str, fragment_id: int, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_transcript_fragments WHERE live_session_id=? AND id=?",
            (live_session_id, fragment_id)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def get_fragment_by_event(live_session_id: str, event_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_transcript_fragments WHERE live_session_id=? AND event_id=?",
            (live_session_id, event_id)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def update_fragment_append_state(live_session_id: str, fragment_id: int,
                                 append_state: str, conn=None) -> None:
    c = _conn(conn)
    owned = conn is None
    try:
        def _do():
            c.execute(
                "UPDATE realtime_transcript_fragments SET append_state=? "
                "WHERE live_session_id=? AND id=? AND source='typed'",
                (append_state, live_session_id, fragment_id))
        if owned:
            with c:
                _do()
        else:
            _do()
    finally:
        _close(c, owned)


def list_fragments(live_session_id: str, conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        rows = c.execute(
            "SELECT * FROM realtime_transcript_fragments WHERE live_session_id=? ORDER BY start_ms ASC, id ASC",
            (live_session_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def get_latest_fragment_id(live_session_id: str, *, speaker: str | None = None,
                           source: str | None = None, conn=None) -> int:
    c = _conn(conn)
    owned = conn is None
    try:
        sql = "SELECT COALESCE(MAX(id), 0) FROM realtime_transcript_fragments WHERE live_session_id=?"
        params: list[Any] = [live_session_id]
        if speaker:
            sql += " AND speaker=?"
            params.append(speaker)
        if source:
            sql += " AND source=?"
            params.append(source)
        row = c.execute(sql, tuple(params)).fetchone()
        return int(row[0]) if row else 0
    finally:
        _close(c, owned)


def list_fragments_after(live_session_id: str, after_id: int, *, speaker: str | None = None,
                         source: str | None = None, conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        sql = "SELECT * FROM realtime_transcript_fragments WHERE live_session_id=? AND id>?"
        params: list[Any] = [live_session_id, after_id]
        if speaker:
            sql += " AND speaker=?"
            params.append(speaker)
        if source:
            sql += " AND source=?"
            params.append(source)
        sql += " ORDER BY id ASC"
        rows = c.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def record_voice_answer(*, live_session_id: str, hitl_run_id: str,
                        question_key: str, delegation_id: str | None,
                        fragment_ids: list[int], answered_via: str = "voice",
                        conn=None) -> bool:
    """Record voice-answer provenance once per (live session, HITL run, question)."""
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> bool:
            cur = c.execute(
                """INSERT OR IGNORE INTO realtime_voice_answers
                   (live_session_id, hitl_run_id, delegation_id, question_key,
                    answered_via, fragment_ids_json, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (live_session_id, hitl_run_id, delegation_id, question_key,
                 answered_via, json.dumps(fragment_ids, ensure_ascii=False), now),
            )
            return cur.rowcount > 0
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def list_voice_answers(live_session_id: str, conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        rows = c.execute(
            """SELECT * FROM realtime_voice_answers
               WHERE live_session_id=? ORDER BY id ASC""",
            (live_session_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                ids = json.loads(item.get("fragment_ids_json") or "[]")
            except (TypeError, json.JSONDecodeError):
                ids = []
            item["fragment_ids"] = [int(x) for x in ids if isinstance(x, int) or str(x).isdigit()]
            item.pop("fragment_ids_json", None)
            result.append(item)
        return result
    finally:
        _close(c, owned)


def create_video_event(*, live_session_id: str, client_event_id: str, state: str,
                       start_ms: int, append_state: str = "pending", conn=None) -> dict:
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> dict:
            c.execute(
                "INSERT INTO realtime_video_events "
                "(live_session_id,client_event_id,state,start_ms,append_state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (live_session_id, client_event_id, state, start_ms, append_state, now, now),
            )
            row = c.execute(
                "SELECT * FROM realtime_video_events WHERE live_session_id=? AND client_event_id=?",
                (live_session_id, client_event_id),
            ).fetchone()
            return dict(row)
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def get_video_event(live_session_id: str, event_id: int, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_video_events WHERE live_session_id=? AND id=?",
            (live_session_id, event_id),
        ).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def get_video_event_by_client_event(live_session_id: str, client_event_id: str,
                                    conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_video_events WHERE live_session_id=? AND client_event_id=?",
            (live_session_id, client_event_id),
        ).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def update_video_event_append_state(live_session_id: str, event_id: int, append_state: str,
                                    conn=None) -> None:
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do():
            c.execute(
                "UPDATE realtime_video_events SET append_state=?, updated_at=? "
                "WHERE live_session_id=? AND id=?",
                (append_state, now, live_session_id, event_id),
            )
        if owned:
            with c:
                _do()
        else:
            _do()
    finally:
        _close(c, owned)


def list_video_events(live_session_id: str, conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        rows = c.execute(
            "SELECT * FROM realtime_video_events WHERE live_session_id=? "
            "ORDER BY start_ms ASC, id ASC",
            (live_session_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def get_latest_video_event(live_session_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_video_events WHERE live_session_id=? "
            "ORDER BY id DESC LIMIT 1",
            (live_session_id,),
        ).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def get_last_sent_video_event(live_session_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_video_events WHERE live_session_id=? AND append_state='sent' "
            "ORDER BY id DESC LIMIT 1",
            (live_session_id,),
        ).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def create_delegation(*, live_session_id, delegation_id, offset_ms, conn=None) -> tuple[dict, bool]:
    """Return (row, created). Existing row returned on duplicate."""
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> tuple[dict, bool]:
            existing = c.execute(
                "SELECT * FROM realtime_delegations WHERE live_session_id=? AND delegation_id=?",
                (live_session_id, delegation_id)).fetchone()
            if existing:
                return dict(existing), False
            c.execute(
                "INSERT INTO realtime_delegations (live_session_id,delegation_id,offset_ms,status,created_at,updated_at) VALUES (?,?,?,'queued',?,?)",
                (live_session_id, delegation_id, offset_ms, now, now))
            row = c.execute("SELECT * FROM realtime_delegations WHERE live_session_id=? AND delegation_id=?",
                            (live_session_id, delegation_id)).fetchone()
            return dict(row), True
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def get_delegation(live_session_id: str, delegation_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute("SELECT * FROM realtime_delegations WHERE live_session_id=? AND delegation_id=?",
                      (live_session_id, delegation_id)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)


def list_delegations(live_session_id: str, conn=None) -> list[dict]:
    c = _conn(conn)
    owned = conn is None
    try:
        rows = c.execute(
            "SELECT * FROM realtime_delegations WHERE live_session_id=? ORDER BY created_at ASC, id ASC",
            (live_session_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        _close(c, owned)


def count_queued(live_session_id: str, conn=None) -> int:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute("SELECT COUNT(*) FROM realtime_delegations WHERE live_session_id=? AND status='queued'",
                      (live_session_id,)).fetchone()
        return int(r[0]) if r else 0
    finally:
        _close(c, owned)


def update_delegation(live_session_id: str, delegation_id: str, conn=None, **fields) -> None:
    if not fields:
        return
    c = _conn(conn)
    owned = conn is None
    fields = dict(fields)
    fields.setdefault("updated_at", now_iso())
    if "status" in fields and fields["status"] in TERMINAL_DELEGATION_STATUSES and "completed_at" not in fields:
        fields["completed_at"] = now_iso()
    cols = ", ".join(f"{k}=?" for k in fields)
    try:
        def _do():
            c.execute(f"UPDATE realtime_delegations SET {cols} WHERE live_session_id=? AND delegation_id=?",
                      (*fields.values(), live_session_id, delegation_id))
        if owned:
            with c:
                _do()
        else:
            _do()
    finally:
        _close(c, owned)


def cancel_queued_delegations(live_session_id: str, reason: str, exclude_delegation_id: str | None = None, conn=None) -> int:
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> int:
            if exclude_delegation_id:
                cur = c.execute(
                    "UPDATE realtime_delegations SET status='cancelled', cancel_reason=?, completed_at=?, updated_at=? WHERE live_session_id=? AND status='queued' AND delegation_id<>?",
                    (reason, now, now, live_session_id, exclude_delegation_id))
            else:
                cur = c.execute(
                    "UPDATE realtime_delegations SET status='cancelled', cancel_reason=?, completed_at=?, updated_at=? WHERE live_session_id=? AND status='queued'",
                    (reason, now, now, live_session_id))
            return cur.rowcount
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def sweep_other_instances(instance_id: str, conn=None) -> int:
    """Mark non-terminal sessions owned by other instances recovery_required."""
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do() -> int:
            ph = ",".join("?" for _ in NON_TERMINAL_LIVE_STATUSES)
            rows = c.execute(
                f"SELECT live_session_id FROM realtime_live_sessions WHERE status IN ({ph}) AND owner_instance_id<>?",
                (*sorted(NON_TERMINAL_LIVE_STATUSES), instance_id)).fetchall()
            ids = [r[0] for r in rows]
            for lid in ids:
                c.execute(
                    "UPDATE realtime_live_sessions SET status='recovery_required', finalization_state='unconfirmed', last_error='recovery_required', ended_at=?, updated_at=? WHERE live_session_id=?",
                    (now, now, lid))
                c.execute(
                    "UPDATE realtime_delegations SET status='cancelled', cancel_reason='recovery_required', completed_at=?, updated_at=? WHERE live_session_id=? AND status NOT IN ('succeeded','failed','cancelled')",
                    (now, now, lid))
            return len(ids)
        if owned:
            with c:
                return _do()
        return _do()
    finally:
        _close(c, owned)


def snapshot(live_session_id: str, conn=None) -> dict | None:
    live = get_live_session(live_session_id, conn=conn)
    if not live:
        return None
    live["delegations"] = list_delegations(live_session_id, conn=conn)
    return live


def new_seed_id() -> str:
    return f"rseed_{uuid.uuid4().hex[:16]}"


def create_seed_snapshot(*, seed_id, live_session_id, source_live_session_id,
                         messages_json, message_count, estimated_tokens,
                         truncated, content_hash, unfinished_json="[]", conn=None) -> dict:
    c = _conn(conn)
    owned = conn is None
    now = now_iso()
    try:
        def _do():
            c.execute(
                """INSERT INTO realtime_session_seeds
                   (seed_id,live_session_id,source_live_session_id,messages_json,
                    message_count,estimated_tokens,truncated,content_hash,
                    unfinished_json,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (seed_id, live_session_id, source_live_session_id, messages_json,
                 message_count, estimated_tokens, 1 if truncated else 0,
                 content_hash, unfinished_json, now),
            )
        if owned:
            with c:
                _do()
        else:
            _do()
        row = c.execute(
            "SELECT * FROM realtime_session_seeds WHERE live_session_id=?",
            (live_session_id,)).fetchone()
        return dict(row) if row is not None else {}
    finally:
        _close(c, owned)


def get_seed_snapshot(live_session_id: str, conn=None) -> dict | None:
    c = _conn(conn)
    owned = conn is None
    try:
        r = c.execute(
            "SELECT * FROM realtime_session_seeds WHERE live_session_id=?",
            (live_session_id,)).fetchone()
        return _row(r)
    finally:
        _close(c, owned)
