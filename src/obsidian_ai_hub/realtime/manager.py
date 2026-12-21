from __future__ import annotations

import asyncio
import json
import logging
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl import service as hitl_service
from obsidian_ai_hub.hitl import store as hitl_store
from obsidian_ai_hub.realtime import seed as seed_mod
from obsidian_ai_hub.realtime import store as rt_store
from obsidian_ai_hub.realtime import voice_hitl as voice_hitl
from obsidian_ai_hub.realtime.client import CreateFailed, CreateOutcomeUnknown, OpenAILiveClient
from obsidian_ai_hub.realtime.config import RealtimeConfig, get_realtime_config, resolve_session_settings
from obsidian_ai_hub.realtime.instructions import (
    TASK_VOICE_NOTE,
    build_live_instructions,
    video_state_instruction,
)
from obsidian_ai_hub.realtime.sdp import answer_accepts_video, parse_video_offer
from obsidian_ai_hub.runs.instance import get_instance_id

logger = logging.getLogger(__name__)

TERMINAL_LIVE = rt_store.TERMINAL_LIVE_STATUSES
RECONNECT_WINDOW_S = 3.0
CLOSE_WAIT_S = 15.0
DEBOUNCE_S = 0.7
WATCHDOG_POLL_S = 5.0
POLLING_TIMEOUT_S = 90.0
COMMENTARY_CHUNK_CHARS = 600
TYPED_INPUT_MAX_CHARS = 400
TYPED_INPUT_APPEND_PREFIX = "画面から入力されたテキスト:\n"
VIDEO_STATES = ("off", "camera", "screen")

# Voice ask_user / HITL notification timings (tests may monkeypatch).
VOICE_POLL_S = 0.1
VOICE_READ_SETTLE_S = 0.6
VOICE_READ_FALLBACK_S = 4.0
VOICE_READ_MAX_WAIT_S = 15.0
VOICE_ANSWER_DEBOUNCE_S = 0.7
VOICE_ANSWER_TIMEOUT_S = 60.0
VOICE_MAX_REASKS = 2
HITL_WATCH_POLL_S = 0.5
RUN_WATCH_POLL_S = 0.5
VOICE_HITL_STATE_POLL_S = 0.5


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


class InvalidResumeSource(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class InvalidTypedInput(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class SessionNotActive(Exception):
    def __init__(self, status: str):
        super().__init__("session_not_active")
        self.status = status


class VideoNotEnabled(Exception):
    pass


class VideoStateConflict(Exception):
    pass


class InvalidVideoState(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def normalize_typed_text(raw: str) -> str:
    """Validate and trim a typed input while preserving its inner text exactly."""
    text = (raw or "").strip()
    if not text:
        raise InvalidTypedInput("invalid_text_empty")
    if len(text) > TYPED_INPUT_MAX_CHARS:
        raise InvalidTypedInput("invalid_text_too_long")
    for ch in text:
        if unicodedata.category(ch) == "Cc" and ch not in ("\n", "\t"):
            raise InvalidTypedInput("invalid_text_control")
    return text


def _session_elapsed_ms(live: dict) -> int:
    started = _parse_iso(live.get("started_at"))
    if started is None:
        return 0
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    return max(0, int(elapsed * 1000))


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


class _VoiceSlot:
    def __init__(self, *, live_session_id: str, delegation_id: str, hitl_run_id: str,
                 question_set_id: str):
        self.live_session_id = live_session_id
        self.delegation_id = delegation_id
        self.hitl_run_id = hitl_run_id
        self.question_set_id = question_set_id
        self.task: asyncio.Task | None = None


class _SessionRuntime:
    def __init__(self, live_session_id: str):
        self.live_session_id = live_session_id
        self.connection: Any = None
        self.task: asyncio.Task | None = None
        self.worker_task: asyncio.Task | None = None
        self.tasks: set[asyncio.Task] = set()
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.seen_event_ids: set[str] = set()
        self.last_input_at: float | None = None
        self.last_assistant_at: float | None = None
        self.connected_event = asyncio.Event()
        self.closed_event = asyncio.Event()
        self.closing = False
        self.voice_slot: _VoiceSlot | None = None
        self.watched_hitl_ids: set[str] = set()
        self.enqueued_hitl_result_ids: set[str] = set()


class RealtimeManager:
    def __init__(self, client_factory=None, interpreter_factory=None):
        self._client_factory = client_factory or (lambda cfg: OpenAILiveClient(cfg.api_key))
        self._interpreter_factory = interpreter_factory or (
            lambda provider, model: voice_hitl.LLMVoiceInterpreter(provider, model)
        )
        self._runtimes: dict[str, _SessionRuntime] = {}
        self._watchdog_task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._typed_lock = asyncio.Lock()
        self._video_lock = asyncio.Lock()

    # -- client -----------------------------------------------------------
    def _client(self, cfg: RealtimeConfig):
        return self._client_factory(cfg)

    # -- lifecycle --------------------------------------------------------
    async def create_session(self, *, agent_id: str, sdp_offer: str, idempotency_key: str,
                             overrides: dict | None = None,
                             resume_from_live_session_id: str | None = None) -> dict:
        cfg = get_realtime_config()
        if cfg.validation_error():
            raise InvalidRequest(cfg.validation_error() or "invalid realtime config")
        if not cfg.usable:
            raise RealtimeUnavailable("realtime is not available")

        existing_early = await asyncio.to_thread(rt_store.get_by_idempotency, idempotency_key)
        if existing_early:
            if existing_early["agent_id"] != agent_id:
                raise IdempotencyConflict("idempotency_key already used for another agent")
            if (existing_early.get("resumed_from_live_session_id") or None) != (
                    resume_from_live_session_id or None):
                raise IdempotencyConflict("idempotency_key already used for another resume source")
            return existing_early

        video_offer = parse_video_offer(sdp_offer)
        if video_offer.has_video:
            if not cfg.video_available:
                raise InvalidRequest("video offers are not supported")
            if not video_offer.valid:
                raise InvalidRequest("invalid_video_offer")
        requested_video = video_offer.has_video and video_offer.valid

        agent = await asyncio.to_thread(agent_store.get_agent, agent_id)

        try:
            settings = resolve_session_settings(cfg, overrides)
        except ValueError as exc:
            raise InvalidRequest(str(exc)) from exc

        resume_seed = None
        if resume_from_live_session_id:
            resume_seed = await asyncio.to_thread(
                seed_mod.build_resume_seed, resume_from_live_session_id)
            if resume_seed is None:
                raise InvalidResumeSource("resume_source_not_found")
            source_agent_id = str(resume_seed.get("agent_id") or "")
            if source_agent_id != agent_id:
                source_agent = await asyncio.to_thread(agent_store.get_agent, source_agent_id)
                if source_agent is None:
                    raise InvalidResumeSource(seed_mod.RESUME_REASON_AGENT_NOT_FOUND)
                raise InvalidResumeSource("resume_agent_mismatch")
            if agent is None:
                raise InvalidResumeSource(seed_mod.RESUME_REASON_AGENT_NOT_FOUND)
            if not resume_seed.get("eligible"):
                raise InvalidResumeSource(
                    str(resume_seed.get("reason") or "resume_source_unavailable"))
        if not agent:
            raise AgentNotFound(agent_id)

        instruction_text = build_live_instructions(
            str(agent.get("name") or ""),
            settings.instructions,
            video_enabled=cfg.video_available,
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
                existing_resume = existing.get("resumed_from_live_session_id") or None
                if existing_resume != (resume_from_live_session_id or None):
                    raise IdempotencyConflict("idempotency_key already used for another resume source")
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
                            resumed_from_live_session_id=resume_from_live_session_id or None,
                            video_enabled=False,
                            conn=conn)
                        if resume_seed is not None:
                            rt_store.create_seed_snapshot(
                                seed_id=rt_store.new_seed_id(),
                                live_session_id=live_session_id,
                                source_live_session_id=str(resume_from_live_session_id),
                                messages_json=json.dumps(
                                    resume_seed["messages"], ensure_ascii=False),
                                message_count=int(resume_seed["message_count"]),
                                estimated_tokens=int(resume_seed["estimated_tokens"]),
                                truncated=bool(resume_seed["truncated"]),
                                content_hash=str(resume_seed["content_hash"]),
                                unfinished_json=json.dumps(
                                    resume_seed["unfinished"], ensure_ascii=False),
                                conn=conn,
                            )
                    return row

                try:
                    row = await asyncio.to_thread(_create_rows)
                except Exception as exc:
                    raced = await asyncio.to_thread(rt_store.get_by_idempotency, idempotency_key)
                    if raced:
                        if raced["agent_id"] != agent_id:
                            raise IdempotencyConflict("idempotency_key already used for another agent") from exc
                        if (raced.get("resumed_from_live_session_id") or None) != (
                                resume_from_live_session_id or None):
                            raise IdempotencyConflict(
                                "idempotency_key already used for another resume source") from exc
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
            "input": (
                seed_mod.seed_to_openai_input(resume_seed["messages"])
                if resume_seed is not None else []
            ),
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

        negotiated_video = requested_video and answer_accepts_video(sdp_answer)
        await asyncio.to_thread(rt_store.update_live_session, live_session_id,
                                status="starting", openai_session_id=openai_session_id,
                                sdp_answer=sdp_answer,
                                video_enabled=1 if negotiated_video else 0)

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

    def _stop_voice_slot(self, live_session_id: str, reason: str = "stopped") -> None:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None:
            return
        slot = runtime.voice_slot
        runtime.voice_slot = None
        if slot is None:
            return
        task = slot.task
        if task is not None and not task.done():
            current = asyncio.current_task()
            if task is not current:
                task.cancel()
        logger.debug("realtime voice slot stopped for %s (%s)", live_session_id, reason)

    def _track_task(self, runtime: _SessionRuntime, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        runtime.tasks.add(task)

        def _done(t: asyncio.Task) -> None:
            runtime.tasks.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                logger.error(
                    "realtime background task failed for %s: %s",
                    runtime.live_session_id,
                    type(exc).__name__,
                )

        task.add_done_callback(_done)
        return task

    def _cleanup_runtime(self, live_session_id: str, reason: str = "session_closed") -> None:
        runtime = self._runtimes.pop(live_session_id, None)
        if runtime is None:
            return
        runtime.connection = None
        runtime.voice_slot = None
        try:
            self._finalize_delegations_sync(live_session_id, reason)
        except Exception:
            logger.exception("realtime delegation finalize failed for %s", live_session_id)
        current = asyncio.current_task()
        tasks = [runtime.task, runtime.worker_task, *list(runtime.tasks)]
        for task in tasks:
            if task is not None and not task.done() and task is not current:
                task.cancel()
        runtime.tasks.clear()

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
        self._stop_voice_slot(live_session_id, "recovery_required")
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
                if inserted:
                    if speaker == "user":
                        runtime.last_input_at = time.monotonic()
                    else:
                        runtime.last_assistant_at = time.monotonic()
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
                await self._reassert_video_state(live_session_id)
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
        # A new request supersedes any pending voice-answer collection for an
        # older question. The HITL question itself stays pending in the UI.
        self._stop_voice_slot(live_session_id, "superseded")
        # Newest wins: supersede older queued delegations first (running ones keep
        # running), so the queue bound only rejects when no delegation may queue.
        await asyncio.to_thread(rt_store.cancel_queued_delegations, live_session_id, "superseded", delegation_id)
        if cfg.max_queued_delegations == 0:
            await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                    status="failed", error="queue_full")
            await self._append(live_session_id, "commentary", delegation_id, "少し混み合っています。順番に対応しますので、少し待ってください。")
            return
        await runtime.queue.put(("delegation", delegation_id))

    # -- delegation worker --------------------------------------------------
    async def _delegation_worker(self, live_session_id: str) -> None:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None:
            return
        while True:
            try:
                item = await runtime.queue.get()
            except asyncio.CancelledError:
                return
            kind = "delegation"
            payload: Any = item
            if isinstance(item, tuple) and len(item) == 2:
                kind, payload = item
            try:
                if kind == "hitl_result":
                    await self._deliver_hitl_result(live_session_id, runtime, payload)
                else:
                    await self._process_delegation(live_session_id, runtime, str(payload))
            except asyncio.CancelledError:
                return
            except Exception:
                logger.exception("realtime delegation processing failed for %s", payload)
                if kind == "delegation":
                    try:
                        await asyncio.to_thread(rt_store.update_delegation, live_session_id, str(payload),
                                                status="failed", error="internal_error")
                    except Exception:
                        pass
            finally:
                runtime.queue.task_done()

    async def _snapshot(self, live_session_id: str, delegation_id: str, runtime: _SessionRuntime,
                        offset_ms: int) -> tuple[str, list[dict], list[dict], int, str | None]:
        """Debounce then build (task_text, target, context, revision, seed_snapshot_id)."""
        delegation_row = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        delegation_created = _parse_iso((delegation_row or {}).get("created_at"))
        delegations = await asyncio.to_thread(rt_store.list_delegations, live_session_id)
        current_index = next(
            (i for i, d in enumerate(delegations) if d["delegation_id"] == delegation_id),
            None,
        )
        prev_delegation = (
            delegations[current_index - 1]
            if current_index is not None and current_index > 0
            else None
        )
        prev_delegation_created = _parse_iso((prev_delegation or {}).get("created_at"))

        def _source(fragment: dict) -> str:
            return str(fragment.get("source") or "voice")

        def _typed_in_this_interval(fragment: dict) -> bool:
            # Typed inputs are assigned once by server receive order: after the previous
            # delegation row and up to this delegation row. This avoids mixing the OpenAI
            # session timeline (offset_ms) with our receive wall-clock.
            created = _parse_iso(fragment.get("created_at"))
            if created is None:
                return True
            if delegation_created is not None and created > delegation_created:
                return False
            if prev_delegation_created is not None and created <= prev_delegation_created:
                return False
            return True

        received_at = time.monotonic()
        deadline = received_at + 2.0
        while True:
            frags = await asyncio.to_thread(rt_store.list_fragments, live_session_id)
            has_target = False
            for f in frags:
                if f["speaker"] != "user":
                    continue
                if _source(f) == "typed":
                    if _typed_in_this_interval(f):
                        has_target = True
                        break
                elif f["start_ms"] < offset_ms:
                    has_target = True
                    break
            now = time.monotonic()
            last = runtime.last_input_at
            if has_target and last is not None and now - last >= DEBOUNCE_S:
                break
            if now >= deadline:
                break
            await asyncio.sleep(0.05)

        frags = await asyncio.to_thread(rt_store.list_fragments, live_session_id)
        offsets = sorted({int(d["offset_ms"]) for d in delegations if int(d["offset_ms"]) < offset_ms})
        prev_offset = offsets[-1] if offsets else 0

        speech_all = [
            f for f in frags if f["speaker"] == "user" and _source(f) != "typed"
        ]
        typed_all = [
            f for f in frags
            if f["speaker"] == "user" and _source(f) == "typed"
            and _typed_in_this_interval(f)
        ]
        target_speech = [
            f for f in speech_all if prev_offset <= f["start_ms"] < offset_ms
        ]
        target_typed = list(typed_all)
        if not target_speech and not target_typed:
            # If the boundary produced nothing but there is recent user speech before the
            # offset (e.g. out-of-order delivery), fall back to speech since the previous
            # delegation.
            recent = [f for f in speech_all if f["start_ms"] < offset_ms][-8:]
            if offsets:
                consumed = {
                    f["id"] for f in frags
                    if f["speaker"] == "user" and f["start_ms"] < prev_offset
                }
                recent = [f for f in recent if f["id"] not in consumed]
            target_speech = recent

        # Remove only exact duplicates (ignoring whitespace) between typed and speech
        # in the same interval; near matches stay for the Agent model to judge.
        def _norm(text: str) -> str:
            return "".join((text or "").split())

        if target_typed and target_speech:
            typed_joined = _norm("".join(f["delta"] for f in target_typed))
            speech_joined = _norm("".join(f["delta"] for f in target_speech))
            if typed_joined and typed_joined == speech_joined:
                target_speech = []
            else:
                typed_norms = {_norm(f["delta"]) for f in target_typed if _norm(f["delta"])}
                target_speech = [
                    f for f in target_speech if _norm(f["delta"]) not in typed_norms
                ]

        target_speech.sort(key=lambda f: (f["start_ms"], f["id"]))
        target_typed.sort(key=lambda f: (f["start_ms"], f["id"]))
        target = sorted(target_typed + target_speech, key=lambda f: (f["start_ms"], f["id"]))
        target_ids = {f["id"] for f in target}
        context = [
            f for f in frags
            if f["start_ms"] < prev_offset and f["id"] not in target_ids
        ][-6:]
        speech_text = "".join(f["delta"] for f in target_speech).strip()
        typed_text = "\n".join(f["delta"] for f in target_typed)
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        revision = int((live or {}).get("conversation_revision") or 0)
        seed_snapshot = await asyncio.to_thread(rt_store.get_seed_snapshot, live_session_id)
        seed_snapshot_id = (seed_snapshot or {}).get("seed_id")
        seed_context = (
            seed_mod.build_backend_seed_context(
                seed_mod.parse_seed_snapshot(seed_snapshot),
                has_unfinished=seed_mod.snapshot_has_unfinished(seed_snapshot),
            )
            if seed_snapshot else ""
        )

        parts: list[str] = []
        if seed_context:
            parts.append(
                "参考: 前回のライブセッションから引き継いだ会話と確定結果"
                "（開始時点の記録で、古い状態や誤りを含み得る）\n"
                + seed_context
            )
        if context:
            ctx_lines = []
            for f in context:
                if f["speaker"] == "user":
                    who = "ユーザー（テキスト入力）" if _source(f) == "typed" else "ユーザー"
                else:
                    who = "アシスタント"
                txt = f["delta"][:2000]
                ctx_lines.append(f"{who}: {txt}")
            parts.append(
                "参考: 以前の会話（音声文字起こしは聞き取り誤り、テキスト入力はタイプミスを含み得る）\n"
                + "\n".join(ctx_lines)
            )
        if typed_text:
            parts.append(f"画面からのテキスト入力:\n{typed_text}")
        if speech_text:
            parts.append(f"音声文字起こし:\n{speech_text}")
        parts.append(TASK_VOICE_NOTE)
        task_text = "\n\n".join(p for p in parts if p)
        return task_text, target, context, revision, seed_snapshot_id

    async def _process_delegation(self, live_session_id: str, runtime: _SessionRuntime, delegation_id: str) -> None:
        delegation = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        if not delegation or delegation["status"] != "queued":
            return
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if not live or live["status"] in TERMINAL_LIVE:
            return
        offset_ms = int(delegation["offset_ms"])
        task_text, target, _ctx, revision, seed_snapshot_id = await self._snapshot(
            live_session_id, delegation_id, runtime, offset_ms)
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
            [{"event_id": f.get("event_id"), "start_ms": f["start_ms"], "end_ms": f["end_ms"],
              "source": str(f.get("source") or "voice")} for f in target],
            ensure_ascii=False)
        await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                status="running", started_at=rt_store.now_iso(), task_text=task_text,
                                source_fragments_json=source_json, conversation_revision=revision,
                                agent_session_id=agent_session_id,
                                seed_snapshot_id=seed_snapshot_id)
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
                hitl_id = str(current.get("hitl_run_id") or "")
                if not hitl_id and _hitl_ids(current):
                    hitl_id = _hitl_ids(current)[0]
                hitl_ids = [hitl_id] if hitl_id else _hitl_ids(current)
                await self._persist_delegation_hitl_ids(
                    live_session_id, delegation_id, hitl_ids)
                fields: dict[str, Any] = {"status": "waiting_user"}
                if hitl_id:
                    fields["hitl_run_id"] = hitl_id
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, delegation_id, **fields)
                # Keep the delegation worker free for newer requests (which use
                # a fresh Agent session), while following this run/HITL in the
                # background so answers and results still reach the call.
                self._track_task(
                    runtime,
                    self._resume_watch_task(
                        live_session_id, runtime, delegation_id, run["run_id"]),
                )
                return
            if status in agent_store.AGENT_TERMINAL_STATUSES:
                if deleg_status == "cancelling" or status == "cancelled":
                    await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id,
                                            status="cancelled", cancel_reason=(deleg or {}).get("cancel_reason") or "manual")
                    return
                if status == "succeeded":
                    await self._finish_succeeded(
                        live_session_id, runtime, delegation_id, current)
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

    async def _persist_delegation_hitl_ids(
        self, live_session_id: str, delegation_id: str, new_ids: list[str]
    ) -> list[str]:
        row = await asyncio.to_thread(rt_store.get_delegation, live_session_id, delegation_id)
        existing: list[str] = []
        raw = (row or {}).get("hitl_run_ids_json")
        if isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    existing = [str(x) for x in parsed if x]
            except (TypeError, json.JSONDecodeError):
                existing = []
        merged = list(existing)
        for hid in new_ids:
            if hid and hid not in merged:
                merged.append(str(hid))
        if merged and merged != existing:
            await asyncio.to_thread(
                rt_store.update_delegation, live_session_id, delegation_id,
                hitl_run_ids_json=json.dumps(merged, ensure_ascii=False))
        return merged

    async def _hitl_questions(self, hitl_run: dict) -> list[dict]:
        qset = hitl_run.get("active_question_set_id")
        if not qset:
            return []
        return await asyncio.to_thread(
            hitl_store.get_questions_by_set, hitl_run["run_id"], qset)

    async def _resume_watch_task(self, live_session_id: str, runtime: _SessionRuntime,
                                 delegation_id: str, run_id: str) -> None:
        """Follow a run after its delegation worker returned on waiting_user."""
        handled_waiting_hitl_id: str | None = None
        while True:
            if runtime.closing or self._runtimes.get(live_session_id) is not runtime:
                return
            current = await asyncio.to_thread(agent_store.get_run, run_id)
            if current is None:
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, delegation_id,
                    status="failed", error="run_not_found")
                return
            status = str(current.get("status"))
            deleg = await asyncio.to_thread(
                rt_store.get_delegation, live_session_id, delegation_id)
            if deleg is None:
                return
            deleg_status = str(deleg.get("status") or "")
            if deleg_status in rt_store.TERMINAL_DELEGATION_STATUSES:
                return
            # Voice/manual cancellation owns the transition; do not overwrite it
            # while the agent run is still non-terminal. Terminal runs must be
            # finalized below.
            if deleg_status == "cancelling" and status not in agent_store.AGENT_TERMINAL_STATUSES:
                await asyncio.sleep(RUN_WATCH_POLL_S)
                continue
            if status == "waiting_user":
                hitl_id = str(current.get("hitl_run_id") or "")
                if not hitl_id and _hitl_ids(current):
                    hitl_id = _hitl_ids(current)[0]
                hitl_ids = [hitl_id] if hitl_id else _hitl_ids(current)
                await self._persist_delegation_hitl_ids(
                    live_session_id, delegation_id, hitl_ids)
                # Re-check after the async write: voice cancellation or a manual
                # cancel may have finalized the delegation in the meantime.
                fresh = await asyncio.to_thread(
                    rt_store.get_delegation, live_session_id, delegation_id)
                fresh_status = str((fresh or {}).get("status") or "")
                if not fresh or fresh_status in rt_store.TERMINAL_DELEGATION_STATUSES or fresh_status == "cancelling":
                    if not fresh or fresh_status in rt_store.TERMINAL_DELEGATION_STATUSES:
                        return
                    await asyncio.sleep(RUN_WATCH_POLL_S)
                    continue
                if fresh_status == "waiting_user":
                    # Status is already correct; only fill a newly observed HITL link.
                    if hitl_id and fresh.get("hitl_run_id") != hitl_id:
                        await asyncio.to_thread(
                            rt_store.update_delegation, live_session_id, delegation_id,
                            hitl_run_id=hitl_id)
                else:
                    fields: dict[str, Any] = {"status": "waiting_user"}
                    if hitl_id:
                        fields["hitl_run_id"] = hitl_id
                    await asyncio.to_thread(
                        rt_store.update_delegation, live_session_id, delegation_id, **fields)
                if hitl_id and hitl_id != handled_waiting_hitl_id:
                    handled_waiting_hitl_id = hitl_id
                    await self._handle_waiting_user(
                        live_session_id, runtime, delegation_id, current, hitl_id)
                await asyncio.sleep(RUN_WATCH_POLL_S)
                continue
            if status in agent_store.AGENT_TERMINAL_STATUSES:
                if deleg_status == "cancelling" or status == "cancelled":
                    row = await asyncio.to_thread(
                        rt_store.get_delegation, live_session_id, delegation_id)
                    reason = (row or {}).get("cancel_reason") or "manual"
                    await asyncio.to_thread(
                        rt_store.update_delegation, live_session_id, delegation_id,
                        status="cancelled", cancel_reason=reason)
                    return
                if status == "succeeded":
                    await self._finish_succeeded(
                        live_session_id, runtime, delegation_id, current)
                    return
                if status == "interrupted":
                    await asyncio.to_thread(
                        rt_store.update_delegation, live_session_id, delegation_id,
                        status="failed", error="interrupted")
                    await self._append(
                        live_session_id, "commentary", delegation_id,
                        "処理が中断されました。画面で状態を確認してください。")
                    return
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, delegation_id,
                    status="failed",
                    error=str(current.get("error_message") or "run_failed")[:500])
                await self._append(
                    live_session_id, "commentary", delegation_id,
                    "処理に失敗しました。画面で内容を確認してください。")
                return
            if status == "cancelling" and deleg_status != "cancelling":
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, delegation_id,
                    status="cancelling")
            await asyncio.sleep(RUN_WATCH_POLL_S)

    async def _handle_waiting_user(self, live_session_id: str, runtime: _SessionRuntime,
                                   delegation_id: str, run: dict, hitl_id: str) -> None:
        # Proposals created earlier in the same run may not have been announced yet.
        await self._notify_new_hitl_proposals(
            live_session_id, runtime, delegation_id, run)
        hitl_run = await asyncio.to_thread(hitl_store.get_run, hitl_id)
        if hitl_run is None or hitl_run.get("status") != "pending_user":
            return
        cfg = get_realtime_config()
        qset = str(hitl_run.get("active_question_set_id") or "")
        if hitl_run.get("handler") == "agents.ask_user":
            if cfg.ask_user_enabled and qset:
                self._start_voice_slot(
                    live_session_id, runtime, delegation_id, hitl_id, qset)
                return
            await self._append(
                live_session_id, "commentary", delegation_id,
                "確認が必要な項目があります。画面の確認パネルで確認して回答してください。")
            return
        questions = await self._hitl_questions(hitl_run)
        text = voice_hitl.hitl_notification_text(hitl_run, questions)
        await self._append(live_session_id, "commentary", delegation_id, text)

    def _start_voice_slot(self, live_session_id: str, runtime: _SessionRuntime,
                          delegation_id: str, hitl_run_id: str, question_set_id: str) -> None:
        self._stop_voice_slot(live_session_id, "replaced")
        slot = _VoiceSlot(
            live_session_id=live_session_id,
            delegation_id=delegation_id,
            hitl_run_id=hitl_run_id,
            question_set_id=question_set_id,
        )
        runtime.voice_slot = slot
        slot.task = self._track_task(
            runtime, self._run_voice_slot(live_session_id, runtime, slot))

    async def _get_voice_interpreter(self, live: dict):
        agent = await asyncio.to_thread(agent_store.get_agent, live.get("agent_id") or "")
        provider, model = voice_hitl.agent_provider_model(agent)
        return self._interpreter_factory(provider, model)

    async def _run_voice_slot(self, live_session_id: str, runtime: _SessionRuntime,
                              slot: _VoiceSlot) -> None:
        try:
            await self._voice_slot_loop(live_session_id, runtime, slot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("realtime voice answer slot failed for %s", live_session_id)
        finally:
            if runtime.voice_slot is slot:
                runtime.voice_slot = None

    async def _slot_stopped(self, runtime: _SessionRuntime, slot: _VoiceSlot) -> bool:
        if runtime.closing or runtime.voice_slot is not slot:
            return True
        if self._runtimes.get(slot.live_session_id) is not runtime:
            return True
        return False

    async def _wait_reading_settled(self, runtime: _SessionRuntime, slot: _VoiceSlot,
                                    prompt_sent_at: float) -> bool:
        """Wait for assistant output transcript to settle after reading a prompt."""
        while True:
            if await self._slot_stopped(runtime, slot):
                return False
            now = time.monotonic()
            elapsed = now - prompt_sent_at
            last = runtime.last_assistant_at
            if last is not None and last >= prompt_sent_at:
                if now - last >= VOICE_READ_SETTLE_S:
                    return True
            elif elapsed >= VOICE_READ_FALLBACK_S:
                return True
            if elapsed >= VOICE_READ_MAX_WAIT_S:
                return True
            await asyncio.sleep(VOICE_POLL_S)

    async def _listen_for_utterance(
        self,
        live_session_id: str,
        runtime: _SessionRuntime,
        slot: _VoiceSlot,
        *,
        cursor: int,
        deadline: float,
        hitl_run_id: str,
        question_set_id: str,
        question_key: str | None,
        check_question: bool = True,
    ) -> tuple[str, str | None, list[int] | None, int]:
        collected_ids: list[int] = []
        collected_deltas: list[str] = []
        last_new_at: float | None = None
        next_state_check = 0.0
        while True:
            if await self._slot_stopped(runtime, slot):
                return "stopped", None, None, cursor
            now = time.monotonic()
            if now >= deadline:
                return "timeout", None, None, cursor
            if now >= next_state_check:
                next_state_check = now + VOICE_HITL_STATE_POLL_S
                hitl_run = await asyncio.to_thread(hitl_store.get_run, hitl_run_id)
                if not hitl_run or hitl_run.get("status") != "pending_user":
                    return "resolved", None, None, cursor
                if check_question and question_key:
                    q = await asyncio.to_thread(
                        hitl_store.get_question, hitl_run_id, question_set_id, question_key)
                    if not q or q.get("status") != "pending":
                        return "resolved", None, None, cursor
            new_frags = await asyncio.to_thread(
                rt_store.list_fragments_after, live_session_id, cursor,
                speaker="user", source="voice")
            if new_frags:
                for frag in new_frags:
                    fid = int(frag["id"])
                    if fid <= cursor:
                        continue
                    collected_ids.append(fid)
                    collected_deltas.append(str(frag.get("delta") or ""))
                    cursor = fid
                last_new_at = now
            elif collected_ids and last_new_at is not None and (
                now - last_new_at >= VOICE_ANSWER_DEBOUNCE_S
            ):
                utterance = "".join(collected_deltas).strip()
                ids = list(collected_ids)
                collected_ids = []
                collected_deltas = []
                last_new_at = None
                if not utterance:
                    continue
                return "utterance", utterance, ids, cursor
            await asyncio.sleep(VOICE_POLL_S)

    async def _handle_cancel_confirmation(
        self, live_session_id: str, runtime: _SessionRuntime, slot: _VoiceSlot,
        hitl_run_id: str,
    ) -> str:
        """Ask for explicit confirmation, then cancel the HITL/runs if affirmed."""
        prompt_at = time.monotonic()
        ok = await self._append(
            live_session_id, "commentary", slot.delegation_id,
            voice_hitl.cancel_confirmation_text())
        if not ok:
            return "stopped"
        if not await self._wait_reading_settled(runtime, slot, prompt_at):
            return "stopped"
        cursor = await asyncio.to_thread(
            rt_store.get_latest_fragment_id, live_session_id,
            speaker="user", source="voice")
        deadline = time.monotonic() + VOICE_ANSWER_TIMEOUT_S
        attempts = 0
        while True:
            kind, utterance, _ids, cursor = await self._listen_for_utterance(
                live_session_id, runtime, slot,
                cursor=cursor, deadline=deadline,
                hitl_run_id=hitl_run_id,
                question_set_id=slot.question_set_id,
                question_key=None,
                check_question=False,
            )
            if kind in ("stopped", "resolved"):
                return kind
            if kind == "timeout":
                await self._append(
                    live_session_id, "commentary", slot.delegation_id,
                    voice_hitl.fallback_to_ui_text())
                return "timeout"
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if not live:
                return "stopped"
            try:
                interp = await self._get_voice_interpreter(live)
                verdict = await asyncio.to_thread(
                    interp.interpret_confirmation, utterance or "")
            except Exception as exc:
                logger.warning(
                    "realtime cancel confirmation interpretation failed: %s",
                    type(exc).__name__)
                verdict = "unclear"
            if verdict == "yes":
                hitl_now = await asyncio.to_thread(hitl_store.get_run, hitl_run_id)
                if not hitl_now or hitl_now.get("status") != "pending_user":
                    # Resolved elsewhere while confirming; keep that result.
                    return "resolved"
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, slot.delegation_id,
                    cancel_reason="voice_cancel")
                try:
                    await asyncio.to_thread(hitl_service.cancel_run, hitl_run_id)
                except ValueError:
                    return "resolved"
                except Exception:
                    logger.exception("realtime voice cancel failed for %s", hitl_run_id)
                    return "stopped"
                await asyncio.to_thread(
                    rt_store.update_delegation, live_session_id, slot.delegation_id,
                    status="cancelled", cancel_reason="voice_cancel")
                await self._append(
                    live_session_id, "commentary", slot.delegation_id,
                    voice_hitl.cancel_done_text())
                return "cancelled"
            if verdict == "no":
                return "no"
            attempts += 1
            if attempts > VOICE_MAX_REASKS:
                await self._append(
                    live_session_id, "commentary", slot.delegation_id,
                    voice_hitl.fallback_to_ui_text())
                return "timeout"
            prompt_at = time.monotonic()
            if not await self._append(
                live_session_id, "commentary", slot.delegation_id,
                voice_hitl.cancel_confirmation_text(),
            ):
                return "stopped"
            if not await self._wait_reading_settled(runtime, slot, prompt_at):
                return "stopped"
            cursor = await asyncio.to_thread(
                rt_store.get_latest_fragment_id, live_session_id,
                speaker="user", source="voice")

    async def _voice_slot_loop(self, live_session_id: str, runtime: _SessionRuntime,
                               slot: _VoiceSlot) -> None:
        announced_sensitive: set[str] = set()
        attempts: dict[str, int] = {}
        while True:
            if await self._slot_stopped(runtime, slot):
                return
            hitl_run = await asyncio.to_thread(hitl_store.get_run, slot.hitl_run_id)
            if not hitl_run:
                return
            if hitl_run.get("status") != "pending_user":
                return
            if hitl_run.get("active_question_set_id") != slot.question_set_id:
                return
            issues = await self._hitl_questions(hitl_run)
            pending = [q for q in issues if q.get("status") == "pending"]
            if not pending:
                await asyncio.sleep(VOICE_POLL_S)
                continue
            question = pending[0]
            qkey = str(question.get("question_key") or "")
            if not qkey:
                return
            if voice_hitl.question_is_sensitive(question):
                if qkey not in announced_sensitive:
                    announced_sensitive.add(qkey)
                    await self._append(
                        live_session_id, "commentary", slot.delegation_id,
                        voice_hitl.sensitive_question_text())
                await asyncio.sleep(HITL_WATCH_POLL_S)
                continue

            answered = False
            while not answered:
                if await self._slot_stopped(runtime, slot):
                    return
                live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
                if not live or live.get("status") in TERMINAL_LIVE:
                    return
                # Re-read current question state before asking again.
                hitl_now = await asyncio.to_thread(hitl_store.get_run, slot.hitl_run_id)
                if not hitl_now or hitl_now.get("status") != "pending_user":
                    return
                q_now = await asyncio.to_thread(
                    hitl_store.get_question, slot.hitl_run_id,
                    slot.question_set_id, qkey)
                if not q_now or q_now.get("status") != "pending":
                    break
                prompt_at = time.monotonic()
                ok = await self._append(
                    live_session_id, "commentary", slot.delegation_id,
                    voice_hitl.question_reading_text(q_now))
                if not ok:
                    return
                if not await self._wait_reading_settled(runtime, slot, prompt_at):
                    return
                cursor = await asyncio.to_thread(
                    rt_store.get_latest_fragment_id, live_session_id,
                    speaker="user", source="voice")
                deadline = time.monotonic() + VOICE_ANSWER_TIMEOUT_S
                action = ""
                while True:
                    kind, utterance, fragment_ids, cursor = await self._listen_for_utterance(
                        live_session_id, runtime, slot,
                        cursor=cursor, deadline=deadline,
                        hitl_run_id=slot.hitl_run_id,
                        question_set_id=slot.question_set_id,
                        question_key=qkey,
                    )
                    if kind == "stopped":
                        return
                    if kind == "resolved":
                        break
                    if kind == "timeout":
                        await self._append(
                            live_session_id, "commentary", slot.delegation_id,
                            voice_hitl.fallback_to_ui_text())
                        return
                    if kind != "utterance" or not utterance:
                        continue
                    choices = voice_hitl.structured_choices(q_now)
                    exact = voice_hitl.match_choice_exact(utterance, choices)
                    outcome: str
                    payload: dict[str, Any] | None = None
                    if exact is not None:
                        outcome = "answer"
                        payload = {"value": exact["value"], "comment": None}
                    else:
                        interpretation = None
                        try:
                            interp = await self._get_voice_interpreter(live)
                            interpretation = await asyncio.to_thread(
                                interp.interpret_answer, q_now, utterance)
                        except Exception as exc:
                            logger.warning(
                                "realtime voice interpreter failed: %s",
                                type(exc).__name__)
                        if interpretation is None:
                            outcome = "ambiguous"
                        else:
                            outcome, payload = voice_hitl.validate_interpretation(
                                q_now, interpretation, utterance)
                    if outcome == "not_answer":
                        # Unrelated/new request: leave the question pending and
                        # keep listening for an actual answer.
                        continue
                    if outcome == "ambiguous":
                        attempts[qkey] = attempts.get(qkey, 0) + 1
                        if attempts[qkey] > VOICE_MAX_REASKS:
                            await self._append(
                                live_session_id, "commentary", slot.delegation_id,
                                voice_hitl.fallback_to_ui_text())
                            return
                        action = "retry"
                        break
                    if outcome == "answer" and payload is not None:
                        try:
                            await asyncio.to_thread(
                                hitl_service.submit_answer,
                                slot.hitl_run_id, slot.question_set_id, qkey, payload)
                        except ValueError:
                            # Answered/cancelled concurrently by the inline UI;
                            # re-evaluate remaining pending questions.
                            action = "resolved"
                            break
                        except Exception:
                            logger.exception(
                                "realtime voice answer submit failed for %s",
                                slot.hitl_run_id)
                            return
                        try:
                            await asyncio.to_thread(
                                rt_store.record_voice_answer,
                                live_session_id=live_session_id,
                                hitl_run_id=slot.hitl_run_id,
                                question_key=qkey,
                                delegation_id=slot.delegation_id,
                                fragment_ids=fragment_ids or [],
                            )
                        except Exception:
                            logger.warning(
                                "realtime voice answer provenance write failed for %s",
                                slot.hitl_run_id)
                        label = ""
                        value = payload.get("value")
                        if str(value) != voice_hitl.OTHER_CHOICE_VALUE:
                            for c in choices:
                                if c.get("value") == value:
                                    label = str(c.get("label") or "")
                                    break
                        if label:
                            safe_label = voice_hitl.clean_inline(label, limit=60)
                            ack = f"「{safe_label}」として回答を受け付けました。"
                        else:
                            ack = "回答を受け付けました。"
                        await self._append(
                            live_session_id, "commentary", slot.delegation_id, ack)
                        action = "answered"
                        break
                    if outcome in ("cancel", "skip"):
                        action = "confirm_cancel"
                        break
                    if outcome == "stop_voice":
                        await self._append(
                            live_session_id, "commentary", slot.delegation_id,
                            voice_hitl.stop_voice_text())
                        return
                    action = "retry"
                    break
                if action == "answered":
                    answered = True
                    break
                if action == "retry":
                    continue
                if action == "confirm_cancel":
                    verdict = await self._handle_cancel_confirmation(
                        live_session_id, runtime, slot, slot.hitl_run_id)
                    if verdict == "cancelled":
                        return
                    if verdict in ("stopped", "resolved", "timeout"):
                        return
                    # "no": re-read the question and continue collecting.
                    continue
                # kind == "resolved" (inline UI answered/cancelled) or empty action
                break
            if not answered:
                # HITL question was resolved outside voice; exit if no more work.
                hitl_now = await asyncio.to_thread(hitl_store.get_run, slot.hitl_run_id)
                if not hitl_now or hitl_now.get("status") != "pending_user":
                    return
                # Otherwise loop and handle the next pending question.

    async def _notify_new_hitl_proposals(
        self, live_session_id: str, runtime: _SessionRuntime,
        delegation_id: str, run: dict,
    ) -> None:
        for hid in _hitl_ids(run):
            if hid in runtime.watched_hitl_ids:
                continue
            hitl_run = await asyncio.to_thread(hitl_store.get_run, hid)
            if not hitl_run:
                continue
            if hitl_run.get("handler") == "agents.ask_user":
                continue
            runtime.watched_hitl_ids.add(hid)
            questions = await self._hitl_questions(hitl_run)
            await self._persist_delegation_hitl_ids(
                live_session_id, delegation_id, [hid])
            hitl_status = str(hitl_run.get("status") or "")
            if hitl_status == "cancelled":
                continue
            if hitl_status == "pending_user":
                await self._append(
                    live_session_id, "commentary", delegation_id,
                    voice_hitl.hitl_notification_text(hitl_run, questions))
            self._track_task(
                runtime,
                self._watch_hitl_run(live_session_id, runtime, delegation_id, hid),
            )

    async def _watch_hitl_run(self, live_session_id: str, runtime: _SessionRuntime,
                              delegation_id: str, hitl_run_id: str) -> None:
        while True:
            if runtime.closing or self._runtimes.get(live_session_id) is not runtime:
                return
            hitl_run = await asyncio.to_thread(hitl_store.get_run, hitl_run_id)
            if not hitl_run:
                return
            status = str(hitl_run.get("status") or "")
            if status == "cancelled":
                return
            if status in ("completed", "failed"):
                live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
                if not live or live.get("status") in TERMINAL_LIVE or live.get("status") == "closing":
                    return
                if hitl_run_id not in runtime.enqueued_hitl_result_ids:
                    runtime.enqueued_hitl_result_ids.add(hitl_run_id)
                    questions = await self._hitl_questions(hitl_run)
                    if status == "completed" and voice_hitl.hitl_result_was_declined(
                        hitl_run, questions
                    ):
                        return
                    payload = {
                        "delegation_id": delegation_id,
                        "hitl_run_id": hitl_run_id,
                        "status": status,
                        "text": voice_hitl.hitl_result_text(
                            hitl_run, questions, status=status),
                    }
                    await runtime.queue.put(("hitl_result", payload))
                return
            await asyncio.sleep(HITL_WATCH_POLL_S)

    async def _deliver_hitl_result(self, live_session_id: str, runtime: _SessionRuntime,
                                   payload: dict[str, Any]) -> None:
        if runtime.closing or self._runtimes.get(live_session_id) is not runtime:
            return
        live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
        if not live or live.get("status") in TERMINAL_LIVE or live.get("status") == "closing":
            return
        await self._append(
            live_session_id, "commentary",
            str(payload.get("delegation_id") or ""),
            str(payload.get("text") or ""),
        )

    async def _finish_succeeded(self, live_session_id: str, runtime: _SessionRuntime,
                                delegation_id: str, run: dict) -> None:
        text = ""
        msg_id = run.get("assistant_message_id")
        if msg_id:
            msg = await asyncio.to_thread(agent_store.get_message, msg_id)
            text = str((msg or {}).get("content") or "")
        hitl_ids = _hitl_ids(run)
        await self._persist_delegation_hitl_ids(
            live_session_id, delegation_id, hitl_ids)
        fields: dict[str, Any] = {"status": "succeeded"}
        if hitl_ids:
            fields["hitl_run_id"] = hitl_ids[0]
        await asyncio.to_thread(rt_store.update_delegation, live_session_id, delegation_id, **fields)
        await self._notify_new_hitl_proposals(
            live_session_id, runtime, delegation_id, run)
        if hitl_ids:
            if text:
                for chunk in _chunk_text(text):
                    await self._append(live_session_id, "commentary", delegation_id, chunk)
        else:
            chunks = _chunk_text(text) or ["処理が完了しました。詳細は画面で確認してください。"]
            for chunk in chunks:
                await self._append(live_session_id, "commentary", delegation_id, chunk)

    async def _append(self, live_session_id: str, kind: str, delegation_id: str | None,
                      content: str, *, event_id: str | None = None) -> bool:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None or runtime.connection is None:
            return False
        if event_id is None:
            seq = abs(hash((live_session_id, delegation_id, kind, content))) % 10_000_000
            event_id = f"delegation:{delegation_id}:{kind}:{seq}:{int(time.time()*1000) % 100000}"
        try:
            resource = runtime.connection.session.thinking if kind == "thinking" else runtime.connection.session.commentary
            await resource.append(content=content, delegation_id=delegation_id, event_id=event_id)
            return True
        except Exception as exc:
            logger.warning("realtime %s.append failed for %s: %s", kind, delegation_id, type(exc).__name__)
            return False

    # -- video state ---------------------------------------------------------
    async def _append_instructions(self, live_session_id: str, content: str, *,
                                   event_id: str) -> bool:
        runtime = self._runtimes.get(live_session_id)
        if runtime is None or runtime.connection is None:
            return False
        try:
            await runtime.connection.session.instructions.append(
                content=content, delegation_id=None, event_id=event_id)
            return True
        except Exception as exc:
            logger.warning("realtime instructions.append failed for %s: %s",
                           live_session_id, type(exc).__name__)
            return False

    async def notify_video_state(self, live_session_id: str, *, state: str,
                                 client_event_id: str) -> tuple[dict | None, str]:
        if state not in VIDEO_STATES:
            raise InvalidVideoState("invalid_video_state")
        if not client_event_id or len(client_event_id) > 128:
            raise InvalidVideoState("invalid_client_event_id")
        async with self._video_lock:
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if live is None:
                raise AgentNotFound(live_session_id)
            if live["status"] != "active":
                raise SessionNotActive(live["status"])
            if not bool(live.get("video_enabled")):
                raise VideoNotEnabled()
            existing = await asyncio.to_thread(
                rt_store.get_video_event_by_client_event, live_session_id, client_event_id)
            if existing is not None:
                if existing["state"] != state:
                    raise VideoStateConflict()
                event = existing
            else:
                latest = await asyncio.to_thread(rt_store.get_latest_video_event, live_session_id)
                previous_state = latest["state"] if latest is not None else "off"
                if previous_state == state:
                    return None, "unchanged"
                start_ms = _session_elapsed_ms(live)
                event = await asyncio.to_thread(
                    rt_store.create_video_event, live_session_id=live_session_id,
                    client_event_id=client_event_id, state=state, start_ms=start_ms)
            if event["append_state"] in ("sent", "deferred"):
                return event, event["append_state"]
            if live.get("inference_state") == "standby":
                await asyncio.to_thread(rt_store.update_video_event_append_state,
                                        live_session_id, event["id"], "deferred")
                updated = await asyncio.to_thread(
                    rt_store.get_video_event, live_session_id, event["id"])
                return updated or event, "deferred"
            ok = await self._append_instructions(
                live_session_id, video_state_instruction(state),
                event_id=f"video:{live_session_id}:{event['id']}")
            append_state = "sent" if ok else "failed"
            await asyncio.to_thread(rt_store.update_video_event_append_state,
                                    live_session_id, event["id"], append_state)
            updated = await asyncio.to_thread(
                rt_store.get_video_event, live_session_id, event["id"])
            return updated or event, append_state

    async def _reassert_video_state(self, live_session_id: str) -> None:
        async with self._video_lock:
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if (not live or live["status"] != "active"
                    or live.get("inference_state") != "active"
                    or not bool(live.get("video_enabled"))):
                return
            latest = await asyncio.to_thread(rt_store.get_latest_video_event, live_session_id)
            if latest is None:
                return
            last_sent = await asyncio.to_thread(
                rt_store.get_last_sent_video_event, live_session_id)
            last_sent_state = last_sent["state"] if last_sent else "off"
            if latest["state"] == last_sent_state:
                return
            ok = await self._append_instructions(
                live_session_id, video_state_instruction(latest["state"]),
                event_id=f"video:{live_session_id}:{latest['id']}")
            await asyncio.to_thread(
                rt_store.update_video_event_append_state, live_session_id,
                latest["id"], "sent" if ok else "failed")

    # -- typed input ----------------------------------------------------------
    async def _append_typed_fragment(self, live_session_id: str, fragment: dict) -> tuple[dict, str]:
        if fragment.get("append_state") == "sent":
            return fragment, "sent"
        content = TYPED_INPUT_APPEND_PREFIX + str(fragment["delta"])
        append_event_id = f"typed:{live_session_id}:{fragment['id']}:thinking"
        ok = await self._append(live_session_id, "thinking", None, content, event_id=append_event_id)
        state = "sent" if ok else "failed"
        await asyncio.to_thread(
            rt_store.update_fragment_append_state, live_session_id, fragment["id"], state)
        updated = await asyncio.to_thread(rt_store.get_fragment, live_session_id, fragment["id"])
        return (updated or {**fragment, "append_state": state}), state

    async def submit_typed_input(self, live_session_id: str, *, text: str,
                                 client_event_id: str) -> tuple[dict, str]:
        cleaned = normalize_typed_text(text)
        if not client_event_id or len(client_event_id) > 128:
            raise InvalidTypedInput("invalid_client_event_id")
        async with self._typed_lock:
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if live is None:
                raise AgentNotFound(live_session_id)
            if live["status"] != "active":
                raise SessionNotActive(live["status"])
            event_id = f"typed:{client_event_id}"
            existing = await asyncio.to_thread(
                rt_store.get_fragment_by_event, live_session_id, event_id)
            if existing is not None:
                if (existing.get("source") != "typed"
                        or existing.get("speaker") != "user"):
                    raise IdempotencyConflict("client_event_id already used")
                if existing["delta"] != cleaned:
                    raise IdempotencyConflict("client_event_id already used with different text")
                fragment = existing
            else:
                start_ms = _session_elapsed_ms(live)
                await asyncio.to_thread(
                    rt_store.add_fragment, live_session_id=live_session_id, speaker="user",
                    delta=cleaned, start_ms=start_ms, end_ms=start_ms, event_id=event_id,
                    source="typed", append_state="pending")
                fragment = await asyncio.to_thread(
                    rt_store.get_fragment_by_event, live_session_id, event_id)
                if fragment is None:
                    raise RuntimeError("typed fragment was not persisted")
                runtime = self._runtimes.get(live_session_id)
                if runtime is not None:
                    runtime.last_input_at = time.monotonic()
            return await self._append_typed_fragment(live_session_id, fragment)

    async def retry_typed_append(self, live_session_id: str,
                                 fragment_id: int) -> tuple[dict, str]:
        async with self._typed_lock:
            live = await asyncio.to_thread(rt_store.get_live_session, live_session_id)
            if live is None:
                raise AgentNotFound(live_session_id)
            fragment = await asyncio.to_thread(
                rt_store.get_fragment, live_session_id, fragment_id)
            if (fragment is None or fragment.get("source") != "typed"
                    or fragment.get("speaker") != "user"):
                raise AgentNotFound(str(fragment_id))
            if live["status"] != "active":
                raise SessionNotActive(live["status"])
            if fragment.get("append_state") == "sent":
                return fragment, "sent"
            return await self._append_typed_fragment(live_session_id, fragment)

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
            self._stop_voice_slot(live_session_id, "cancelled")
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
        self._stop_voice_slot(live_session_id, "close")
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
