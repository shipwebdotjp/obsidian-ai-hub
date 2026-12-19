from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.realtime import store as rt_store
from obsidian_ai_hub.realtime.client import CreateFailed, CreateOutcomeUnknown, OpenAILiveClient
from obsidian_ai_hub.realtime.config import RealtimeConfig, get_realtime_config, resolve_session_settings
from obsidian_ai_hub.realtime.instructions import TASK_VOICE_NOTE, build_live_instructions
from obsidian_ai_hub.runs.instance import get_instance_id

logger = logging.getLogger(__name__)

TERMINAL_LIVE = rt_store.TERMINAL_LIVE_STATUSES
RECONNECT_WINDOW_S = 3.0
CLOSE_WAIT_S = 15.0
DEBOUNCE_S = 0.7
WATCHDOG_POLL_S = 5.0
POLLING_TIMEOUT_S = 90.0
COMMENTARY_CHUNK_CHARS = 600


class RealtimeUnavailable(Exception):
    pass


class AgentNotFound(Exception):
    pass


class ActiveSessionExists(Exception):
    def __init__(self, live_session_id: str):
        super().__init__("active_session_exists")
        self.live_session_id = live_session_id


class IdempotencyConflict(Exception):
    pass


class InvalidRequest(Exception):
    pass


def _parse_iso(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(v)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _chunk_text(text: str, limit: int = COMMENTARY_CHUNK_CHARS) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    chunks: list[str] = []
    cur = ""
    for part in text.replace("\r\n", "\n").split("\n"):
        part = part.strip()
        if not part:
            continue
        while len(part) > limit:
            cut = part.rfind("。", 0, limit)
            if cut < limit * 0.4:
                cut = limit
            else:
                cut += 1
            chunks.append(part[:cut].strip())
            part = part[cut:].strip()
        if not cur:
            cur = part
        elif len(cur) + 1 + len(part) <= limit:
            cur = f"{cur} {part}"
        else:
            chunks.append(cur)
            cur = part
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c]


class _SessionRuntime:
    def __init__(self, live_session_id: str):
        self.live_session_id = live_session_id
        self.connection: Any = None
        self.task: asyncio.Task | None = None
        self.worker_task: asyncio.Task | None = None
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.seen_event_ids: set[str] = set()
        self.last_input_at: float | None = None
        self.connected_event = asyncio.Event()
        self.closed_event = asyncio.Event()
        self.closing = False


class RealtimeManager:
    def __init__(self, client_factory=None):
        self._client_factory = client_factory or (lambda cfg: OpenAILiveClient(cfg.api_key))
        self._runtimes: dict[str, _SessionRuntime] = {}
        self._watchdog_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    # -- client -----------------------------------------------------------
    def _client(self, cfg: RealtimeConfig):
        return self._client_factory(cfg)

    # -- lifecycle --------------------------------------------------------
    async def create_session(self, *, agent_id: str, sdp_offer: str, idempotency_key: str,
                             overrides: dict | None = None) -> dict:
        cfg = get_realtime_config()
        if cfg.validation_error():
            raise InvalidRequest(cfg.validation_error() or "invalid realtime config")
        if not cfg.usable:
            raise RealtimeUnavailable("realtime is not available")

        agent = await asyncio.to_thread(agent_store.get_agent, agent_id)
        if not agent:
            raise AgentNotFound(agent_id)

        try:
            settings = resolve_session_settings(cfg, overrides)
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc
        instruction_text = build_live_instructions(
            str(agent.get("name") or ""),
            settings.instructions,
        )
        raw_instruction_overrides = (overrides or {}).get("instructions")
        instruction_overrides_json = (
            json.dumps(raw_instruction_overrides, ensure_ascii=False)
            if raw_instruction_overrides
            else None
        )

        # Serialize check+insert so two concurrent creates cannot both pass the
        # single-active-session check (the schema only uniques idempotency_key).
        async with self._lock:
            existing = await asyncio.to_thread(rt_store.get_by_idempotency, idempotency_key)
            if existing:
                if existing["agent_id"] != agent_id:
                    raise IdempotencyConflict("idempotency_key already used for another agent")
                return existing

            active = await asyncio.to_thread(rt_store.get_active_live_session)
            if active:
                raise ActiveSessionExists(active["live_session_id"])

            title = f"音声会話 {datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')}"
            live_session_id = rt_store.new_live_session_id()
            conn = await asyncio.to_thread(get_db_connection)
            try:
                def _create_rows():
                    with conn:
                        sess = agent_store.create_session(agent_id, title=title, source="realtime", conn=conn)
                        row = rt_store.create_live_session(
                            live_session_id=live_session_id, idempotency_key=idempotency_key,
                            owner_instance_id=get_instance_id(), agent_id=agent_id,
                            agent_session_id=sess["session_id"], model=cfg.model, voice=settings.voice,
                            speech_eagerness=settings.speech_eagerness,
                            idle_timeout_s=settings.idle_timeout_s,
                            instructions=instruction_text,
                            instructions_overrides_json=instruction_overrides_json,
                            conn=conn)
                    return row

                try:
                    row = await asyncio.to_thread(_create_rows)
                except Exception as exc:
                    raced = await asyncio.to_thread(rt_store.get_by_idempotency, idempotency_key)
                    if raced:
                        if raced["agent_id"] != agent_id:
                            raise IdempotencyConflict("idempotency_key already used for another agent") from exc
                        return raced
                    act = await asyncio.to_thread(rt_store.get_active_live_session)
                    if act:
                        raise ActiveSessionExists(act["live_session_id"]) from exc
                    raise
            finally:
                conn.close()

        session_config = {
            "model": cfg.model,
            "instructions": instruction_text,
            "delegation": {"type": "client"},
            "audio": {"output": {"voice": settings.voice}},
            "speech_eagerness": settings.speech_eagerness,
            "wake_policy": {"type": "speech"},
            "idle_timeout_s": settings.idle_timeout_s,
            "store": False,
            "input": [],
        }
        client = self._client(cfg)
        try:
            openai_session_id, sdp_answer = await client.create_webrtc_session(session_config, sdp_offer)
        except CreateOutcomeUnknown:
            await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                    status="failed", last_error="create_outcome_unknown")
            raise
        except CreateFailed as exc:
            await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                    status="failed", last_error="create_failed")
            raise CreateFailed(str(exc)) from exc

        await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                status="starting", openai_session_id=openai_session_id,
                                sdp_answer=sdp_answer)

        runtime = _SessionRuntime(live_session_id)
        async with self._lock:
            self._runtimes[live_session_id] = runtime
        runtime.task = asyncio.create_task(self._sideband_loop(live_session_id, openai_session_id))
        runtime.worker_task = asyncio.create_task(self._delegation_worker(live_session_id))

        try:
            await asyncio.wait_for(runtime.connected_event.wait(), timeout=RECONNECT_WINDOW_S + 1.0)
        except (asyncio.TimeoutError, TimeoutError):
            await self._fail_start(live_session_id, "sideband_connect_failed")
            raise CreateFailed("sideband connect failed")
        if runtime.task.done() and not runtime.connected_event.is_set():
            await self._fail_start(live_session_id, "sideband_connect_failed")
            raise CreateFailed("sideband connect failed")

        updated = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        return updated or row

    async def _fail_start(self, live_session_id: str, error: str) -> None:
        await asyncio.to_thread(rt_store.update_live_session, live_session_id, status="failed", last_error=error)
        self._cleanup_runtime(live_session_id)

    def _finalize_delegations_sync(self, live_session_id: str, reason: str) -> None:
        for d in rt_store.list_delegations(live_session_id):
            if d["status"] in rt_store.TERMINAL_DELEGATION_STATUSES:
                continue
            if d.get("run_id"):
                try:
                    agent_store.request_cancel_run(d["run_id"])
                except Exception:
                    pass
            rt_store.update_delegation(live_session_id, d["delegation_id"],
                                       status="cancelled", cancel_reason=reason)

    def _cleanup_runtime(self, live_session_id: str, reason: str = "session_closed") -> None:
        runtime = self._runtimes.pop(live_session_id, None)
        if runtime is None:
            return
        runtime.connection = None
        try:
            self._finalize_delegations_sync(live_session_id, reason)
        except Exception:
            logger.exception("realtime delegation finalize failed for %s", live_session_id)
        current = asyncio.current_task()
        for task in (runtime.task, runtime.worker_task):
            if task is not None and not task.done() and task is not current:
                task.cancel()

    # -- sideband ---------------------------------------------------------
    async def _sideband_loop(self, live_session_id: str, openai_session_id: str) -> None:
        cfg = get_realtime_config()
        client = self._client(cfg)
        runtime = self._runtimes[live_session_id]
        connected_once = False
        disconnected_at: float | None = None
        while True:
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if not live or live["status"] in TERMINAL_LIVE:
                self._cleanup_runtime(live_session_id)
                return
            terminal = False
            try:
                cm = client.connect_sideband(openai_session_id)
                async with cm as connection:
                    runtime.connection = connection
                    if not connected_once:
                        runtime.connected_event.set()
                    connected_once = True
                    disconnected_at = None
                    async for event in connection:
                        if await self._handle_event(live_session_id, runtime, event):
                            terminal = True
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("realtime sideband error for %s: %s", live_session_id, type(exc).__name__)
            finally:
                runtime.connection = None
            if terminal:
                self._cleanup_runtime(live_session_id)
                return
            if runtime.closing:
                return
            current = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if not current or current["status"] in TERMINAL_LIVE:
                self._cleanup_runtime(live_session_id)
                return
            # The 3s replay window is measured from the disconnect, not connect time.
            if disconnected_at is None:
                disconnected_at = time.monotonic()
            if time.monotonic() - disconnected_at > RECONNECT_WINDOW_S:
                if connected_once:
                    await self._recovery_required(live_session_id)
                self._cleanup_runtime(live_session_id)
                return
            await asyncio.sleep(0.5)

    async def _recovery_required(self, live_session_id: str) -> None:
        def _do():
            rt_store.update_live_session(live_session_id, status="recovery_required",
                                         finalization_state="unconfirmed", last_error="recovery_required",
                                         ended_at=rt_store.now_iso())
            rt_store.cancel_queued_delegations(live_session_id, "recovery_required")
            for d in rt_store.list_delegations(live_session_id):
                if d["status"] == "running" and d.get("run_id"):
                    try:
                        agent_store.request_cancel_run(d["run_id"])
                    except Exception:
                        pass
                    rt_store.update_delegation(live_session_id, d["delegation_id"], status="cancelling")
        await asyncio.to_thread(_do)
        runtime = self._runtimes.get(live_session_id)
        if runtime:
            runtime.closed_event.set()

    async def _handle_event(self, live_session_id: str, runtime: _SessionRuntime, event: Any) -> bool:
        """Return True when the session is terminal and the loop should stop."""
        etype = str(getattr(event, "type", "") or "")
        event_id = str(getattr(event, "event_id", "") or "")
        if event_id:
            if event_id in runtime.seen_event_ids:
                return False
            runtime.seen_event_ids.add(event_id)
            if len(runtime.seen_event_ids) > 5000:
                runtime.seen_event_ids = set(list(runtime.seen_event_ids)[-2000:])

        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if not live or live["status"] in TERMINAL_LIVE:
            return True

        try:
            if etype in ("session.input_transcript.delta", "session.output_transcript.delta"):
                speaker = "user" if "input" in etype else "assistant"
                inserted = await asyncio.to_thread(
                    rt_store.add_fragment, live_session_id=live_session_id, speaker=speaker,
                    delta=str(getattr(event, "delta", "") or ""),
                    start_ms=int(getattr(event, "start_ms", 0) or 0),
                    end_ms=int(getattr(event, "end_ms", 0) or 0), event_id=event_id or None)
                if inserted and speaker == "user":
                    runtime.last_input_at = time.monotonic()
            elif etype == "session.started":
                sid = str((getattr(event.session, "id", "") or "") if getattr(event, "session", None) else "")
                if sid and live.get("openai_session_id") and sid != live["openai_session_id"]:
                    logger.warning("realtime session.started id mismatch for %s", live_session_id)
                await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                        status="active", started_at=rt_store.now_iso(), last_event_at=rt_store.now_iso())
            elif etype == "session.delegation.created":
                delegation = getattr(event, "delegation", None)
                delegation_id = str(getattr(delegation, "id", "") or "")
                offset_ms = int(getattr(event, "offset_ms", 0) or 0)
                if delegation_id:
                    await self._on_delegation_created(live_session_id, runtime, delegation_id, offset_ms)
            elif etype == "session.paused":
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, inference_state="standby", last_event_at=rt_store.now_iso())
            elif etype == "session.resumed":
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, inference_state="active", last_event_at=rt_store.now_iso())
            elif etype == "session.usage.updated":
                usage = getattr(event, "usage", None)
                seconds = float(getattr(usage, "seconds", 0) or 0) if usage else 0.0
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, usage_seconds=seconds, last_event_at=rt_store.now_iso())
            elif etype == "session.closed":
                usage = getattr(event, "usage", None)
                seconds = float(getattr(usage, "seconds", 0) or 0) if usage else 0.0
                reason = str(getattr(event, "reason", "") or "") or None
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, status="closed",
                                        finalization_state="confirmed", close_reason=reason,
                                        usage_seconds=seconds, ended_at=rt_store.now_iso(), last_event_at=rt_store.now_iso())
                runtime.closed_event.set()
                return True
            elif etype == "error":
                err = getattr(event, "error", None)
                msg = str(getattr(err, "message", "") or type(err).__name__) if err is not None else "unknown_error"
                logger.warning("realtime live error for %s: %s", live_session_id, msg[:200])
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, last_error=msg[:500], last_event_at=rt_store.now_iso())
            elif etype in ("session.input_audio.append", "session.output_audio.delta"):
                pass  # reflected audio: discard, never persist/log
            else:
                await asyncio.to_thread(rt_store.update_live_session, live_session_id, last_event_at=rt_store.now_iso())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("realtime event handling failed for %s (%s)", live_session_id, etype)
        return False

    async def _on_delegation_created(self, live_session_id: str, runtime: _SessionRuntime,
                                     delegation_id: str, offset_ms: int) -> None:
        cfg = get_realtime_config()
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if not live or live["status"] in TERMINAL_LIVE or live["status"] == "closing":
            return
        _, created = await asyncio.to_thread(rt_store.create_delegation, live_session_id=live_session_id,
                                              delegation_id=delegation_id, offset_ms=offset_ms)
        if not created:
            return
        # Newest wins: supersede older queued delegations first (running ones keep
        # running), so the queue bound only rejects when no delegation may queue.
        await asyncio.to_thread(rt_store.cancel_queued_delegations, live_session_id, "superseded", delegation_id)
        if cfg.max_queued_delegations == 0:
            await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                    status="failed", error="queue_full")
            await self._append(live_session_id, "commentary", delegation_id, "少し混み合っています。順番に対応しますので、少し待ってください。")
            return
        await runtime.queue.put(delegation_id)

    # -- delegation worker --------------------------------------------------
    async def _delegation_worker(self, live_session_id: str) -> None:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None:
            return
        while True:
            try:
                delegation_id = await runtime.queue.get()
            except asyncio.CancelledError:
                return
            try:
                await self._process_delegation(live_session_id, runtime, delegation_id)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("realtime delegation processing failed for %s", delegation_id)
                try:
                    await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                            status="failed", error="internal_error")
                except Exception:
                    pass
            finally:
                runtime.queue.task_done()

    async def _snapshot(self, live_session_id: str, delegation_id: str, runtime: _SessionRuntime,
                        offset_ms: int) -> tuple[str, list[dict], list[dict], int]:
        """Debounce then build (task_text, target_fragments, context_fragments, revision)."""
        received_at = time.monotonic()
        deadline = received_at + 2.0
        while True:
            frags = await asyncio.to_thread(rt_store.list_fragments, live_session_id)
            has_target = any(f["speaker"] == "user" and f["start_ms"] < offset_ms for f in frags)
            now = time.monotonic()
            last = runtime.last_input_at
            if has_target and last is not None and now - last >= DEBOUNCE_S:
                break
            if now >= deadline:
                break
            await asyncio.sleep(0.05)

        frags = await asyncio.to_thread(rt_store.list_fragments, live_session_id)
        delegations = await asyncio.to_thread(rt_store.list_delegations, live_session_id)
        offsets = sorted({int(d["offset_ms"]) for d in delegations if int(d["offset_ms"]) < offset_ms})
        prev_offset = offsets[-1] if offsets else 0
        target = [f for f in frags if f["speaker"] == "user" and prev_offset <= f["start_ms"] < offset_ms]
        # If the boundary produced nothing but there is recent user speech before the
        # offset (e.g. out-of-order delivery), fall back to speech since previous delegation.
        if not target:
            target = [f for f in frags if f["speaker"] == "user" and f["start_ms"] < offset_ms][-8:]
            # Only use fallback when it is not already consumed by an earlier delegation.
            if offsets:
                consumed = {f["id"] for f in frags if f["speaker"] == "user" and f["start_ms"] < prev_offset}
                target = [f for f in target if f["id"] not in consumed]
        context = [f for f in frags if f["start_ms"] < prev_offset][-6:]
        target_text = "".join(f["delta"] for f in target).strip()
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        revision = int((live or {}).get("conversation_revision") or 0)

        parts: list[str] = []
        if context:
            ctx_lines = []
            for f in context:
                who = "ユーザー" if f["speaker"] == "user" else "アシスタント"
                txt = f["delta"][:2000]
                ctx_lines.append(f"{who}: {txt}")
            parts.append("参考: 以前の会話（文字起こしは不正確な場合がある）\n" + "\n".join(ctx_lines))
        parts.append(f"ユーザーの依頼（音声文字起こし）:\n{target_text}" if target_text else "")
        parts.append(TASK_VOICE_NOTE)
        task_text = "\n\n".join(p for p in parts if p)
        return task_text, target, context, revision

    async def _process_delegation(self, live_session_id: str, runtime: _SessionRuntime, delegation_id: str) -> None:
        delegation = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        if not delegation or delegation["status"] != "queued":
            return
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if not live or live["status"] in TERMINAL_LIVE:
            return
        offset_ms = int(delegation["offset_ms"])
        task_text, target, _ctx, revision = await self._snapshot(live_session_id, delegation_id, runtime, offset_ms)
        # The user may have cancelled during the debounce window; never resurrect it.
        refreshed = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        if not refreshed or refreshed["status"] != "queued":
            return
        if not "".join(f["delta"] for f in target).strip():
            await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                    status="failed", error="no_transcript",
                                    source_fragments_json="[]", conversation_revision=revision)
            await self._append(live_session_id, "commentary", delegation_id,
                               "聞き取りができませんでした。もう一度、ゆっくりお話しください。")
            return

        agent_session_id = await self._resolve_agent_session(live)
        source_json = json.dumps(
            [{"event_id": f.get("event_id"), "start_ms": f["start_ms"], "end_ms": f["end_ms"]} for f in target],
            ensure_ascii=False)
        await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                status="running", started_at=rt_store.now_iso(), task_text=task_text,
                                source_fragments_json=source_json, conversation_revision=revision,
                                agent_session_id=agent_session_id)
        await self._append(live_session_id, "thinking", delegation_id, "依頼を確認しました。処理中です。")

        idem = f"live:{live_session_id}:{delegation_id}"

        async def _start(sid: str):
            return await asyncio.to_thread(
                agent_store.start_queued_run, sid, task_text,
                idempotency_key=idem, created_instance_id=get_instance_id())

        try:
            user_msg, run = await _start(agent_session_id)
        except ValueError as exc:
            if "conflict" in str(exc):
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                        status="failed", error="idempotency_conflict")
                await self._append(live_session_id, "commentary", delegation_id, "処理に失敗しました。画面で内容を確認してください。")
                return
            if "already has an active run" in str(exc):
                # Previous run became active again (e.g. HITL answered on screen);
                # rotate to a fresh agent session and retry once.
                fresh = await self._force_new_agent_session(live)
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                        agent_session_id=fresh)
                try:
                    user_msg, run = await _start(fresh)
                    agent_session_id = fresh
                except ValueError:
                    await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                            status="failed", error="active_run")
                    await self._append(live_session_id, "commentary", delegation_id, "処理に失敗しました。画面で内容を確認してください。")
                    return
            else:
                raise
        await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id, run_id=run["run_id"])

        try:
            from obsidian_ai_hub.runs.manager import notify_agent_run_queued

            notify_agent_run_queued()
        except Exception:
            pass

        # Poll run to terminal.
        while True:
            current = await asyncio.to_thread(agent_store.get_run, run["run_id"])
            if current is None:
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                        status="failed", error="run_not_found")
                return
            status = str(current.get("status"))
            deleg = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
            deleg_status = str((deleg or {}).get("status") or "")
            if status == "waiting_user":
                hitl_ids = _hitl_ids(current)
                fields: dict[str, Any] = {"status": "waiting_user"}
                if hitl_ids:
                    fields["hitl_run_id"] = hitl_ids[0]
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id, **fields)
                await self._append(live_session_id, "commentary", delegation_id,
                                   "確認が必要な項目があります。画面で内容を確認して回答してください。")
                return
            if status in agent_store.AGENT_TERMINAL_STATUSES:
                if deleg_status == "cancelling" or status == "cancelled":
                    await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                            status="cancelled", cancel_reason=(deleg or {}).get("cancel_reason") or "manual")
                    return
                if status == "succeeded":
                    await self._finish_succeeded(live_session_id, delegation_id, current)
                    return
                if status == "interrupted":
                    await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                            status="failed", error="interrupted")
                    await self._append(live_session_id, "commentary", delegation_id, "処理が中断されました。画面で状態を確認してください。")
                    return
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                        status="failed", error=str(current.get("error_message") or "run_failed")[:500])
                await self._append(live_session_id, "commentary", delegation_id, "処理に失敗しました。画面で内容を確認してください。")
                return
            if status == "cancelling" and deleg_status != "cancelling":
                await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id, status="cancelling")
            await asyncio.sleep(0.5)

    async def _force_new_agent_session(self, live: dict) -> str:
        title = f"音声会話 {datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')}"
        sess = await asyncio.to_thread(agent_store.create_session, live["agent_id"],
                                       title=title, source="realtime")
        await asyncio.to_thread(rt_store.update_live_session, live["live_session_id"],
                                agent_session_id=sess["session_id"])
        return sess["session_id"]

    async def _resolve_agent_session(self, live: dict) -> str:
        current_id = live["agent_session_id"]
        active = await asyncio.to_thread(agent_store.get_active_run_for_session, current_id)
        if active and str(active.get("status")) == "waiting_user":
            title = f"音声会話 {datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')}"
            sess = await asyncio.to_thread(agent_store.create_session, live["agent_id"],
                                           title=title, source="realtime")
            await asyncio.to_thread(rt_store.update_live_session, live["live_session_id"],
                                    agent_session_id=sess["session_id"])
            return sess["session_id"]
        return current_id

    async def _finish_succeeded(self, live_session_id: str, delegation_id: str, run: dict) -> None:
        text = ""
        msg_id = run.get("assistant_message_id")
        if msg_id:
            msg = await asyncio.to_thread(agent_store.get_message, msg_id)
            text = str((msg or {}).get("content") or "")
        hitl_ids = _hitl_ids(run)
        fields: dict[str, Any] = {"status": "succeeded"}
        if hitl_ids:
            fields["hitl_run_id"] = hitl_ids[0]
        await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id, **fields)
        if hitl_ids:
            await self._append(live_session_id, "commentary", delegation_id,
                               "提案を作成しました。承認が必要なため、画面で内容を確認してください。")
            if text:
                for chunk in _chunk_text(text):
                    await self._append(live_session_id, "commentary", delegation_id, chunk)
        else:
            chunks = _chunk_text(text) or ["処理が完了しました。詳細は画面で確認してください。"]
            for chunk in chunks:
                await self._append(live_session_id, "commentary", delegation_id, chunk)

    async def _append(self, live_session_id: str, kind: str, delegation_id: str | None, content: str) -> None:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None or runtime.connection is None:
            return
        seq = abs(hash((live_session_id, delegation_id, kind, content))) % 10_000_000
        event_id = f"delegation:{delegation_id}:{kind}:{seq}:{int(time.time()*1000) % 100000}"
        try:
            resource = runtime.connection.session.thinking if kind == "thinking" else runtime.connection.session.commentary
            await resource.append(content=content, delegation_id=delegation_id, event_id=event_id)
        except Exception as exc:
            logger.warning("realtime %s.append failed for %s: %s", kind, delegation_id, type(exc).__name__)

    # -- API operations -----------------------------------------------------
    async def cancel_delegation(self, live_session_id: str, delegation_id: str) -> dict:
        delegation = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        if delegation is None:
            raise AgentNotFound(delegation_id)
        status = delegation["status"]
        if status in rt_store.TERMINAL_DELEGATION_STATUSES:
            return delegation
        if status == "queued":
            await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                    status="cancelled", cancel_reason="manual")
        elif status in ("running", "waiting_user", "cancelling"):
            if delegation.get("run_id"):
                try:
                    await asyncio.to_thread(agent_store.request_cancel_run, delegation["run_id"])
                except Exception:
                    pass
            # Also drop any still-queued copy from the in-memory queue is handled by
            # the worker's status check.
            await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                    status="cancelling", cancel_reason="manual")
        updated = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        return updated or delegation

    async def close_session(self, live_session_id: str) -> dict:
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if live is None:
            raise AgentNotFound(live_session_id)
        if live["status"] in TERMINAL_LIVE:
            return live
        runtime = self._runtimes.get(live_session_id)
        if runtime is not None:
            runtime.closing = True
        await asyncio.to_thread(rt_store.update_live_session, live_session_id, status="closing")
        await asyncio.to_thread(rt_store.cancel_queued_delegations, live_session_id, "close")

        def _cancel_running():
            for d in rt_store.list_delegations(live_session_id):
                if d["status"] == "running" and d.get("run_id"):
                    try:
                        agent_store.request_cancel_run(d["run_id"])
                    except Exception:
                        pass
                    rt_store.update_delegation(live_session_id, d["delegation_id"],
                                               status="cancelling", cancel_reason="close")

        await asyncio.to_thread(_cancel_running)

        if runtime is not None and runtime.connection is not None:
            try:
                await runtime.connection.session.close(event_id=f"close:{live_session_id}")
            except Exception:
                pass
            try:
                await asyncio.wait_for(runtime.closed_event.wait(), timeout=CLOSE_WAIT_S)
            except (asyncio.TimeoutError, TimeoutError):
                await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                        status="failed", finalization_state="unconfirmed",
                                        last_error="close_unconfirmed", ended_at=rt_store.now_iso())
        else:
            await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                    status="failed", finalization_state="unconfirmed",
                                    last_error="close_unconfirmed", ended_at=rt_store.now_iso())

        if runtime is not None:
            self._cleanup_runtime(live_session_id, reason="close")
        updated = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        return updated or live

    # -- watchdog / sweep ---------------------------------------------------
    def ensure_watchdog(self) -> None:
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(self._watchdog_loop())

    async def _watchdog_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(WATCHDOG_POLL_S)
                cfg = get_realtime_config()
                sessions = await asyncio.to_thread(rt_store.list_non_terminal)
                now = datetime.now(timezone.utc)
                for s in sessions:
                    created = _parse_iso(s.get("created_at"))
                    last_seen = _parse_iso(s.get("last_client_seen_at")) or created
                    over_max = created is not None and (now - created).total_seconds() > cfg.max_session_minutes * 60
                    stale = last_seen is not None and (now - last_seen).total_seconds() > POLLING_TIMEOUT_S
                    # creating/starting sessions have no polling yet; only stale-close
                    # sessions that have been seen by a client at least once.
                    if over_max or (stale and s.get("last_client_seen_at")):
                        await self.close_session(s["live_session_id"])
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("realtime watchdog failed")

def _hitl_ids(run: dict) -> list[str]:
    raw = run.get("created_hitl_run_ids")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return []
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    return []


_manager: RealtimeManager | None = None


def get_manager() -> RealtimeManager:
    global _manager
    if _manager is None:
        _manager = RealtimeManager()
    return _manager


def set_manager(manager: RealtimeManager | None) -> None:
    global _manager
    _manager = manager
