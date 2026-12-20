from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.realtime import store as rt_store
from obsidian_ai_hub.realtime.client import CreateFailed, CreateOutcomeUnknown
from obsidian_ai_hub.realtime.config import get_realtime_config
from obsidian_ai_hub.realtime.defaults import SUPPORTED_VOICES
from obsidian_ai_hub.realtime.manager import (
    ActiveSessionExists,
    AgentNotFound,
    IdempotencyConflict,
    InvalidRequest,
    InvalidTypedInput,
    RealtimeUnavailable,
    SessionNotActive,
    TYPED_INPUT_MAX_CHARS,
    get_manager,
)
from obsidian_ai_hub.web.routes.deps import require_bearer_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/live", tags=["realtime"], dependencies=[Depends(require_bearer_token)])

MAX_SDP_BYTES = 256 * 1024


class LiveInstructionOverrides(BaseModel):
    assistant_name: str | None = None
    user_name: str | None = None
    tone: str | None = None
    speech_pace: str | None = None
    backchannel_policy: str | None = None
    interruption_policy: str | None = None
    patience: str | None = None
    in_progress_speech: str | None = None
    extra: str | None = None


class CreateLiveSessionRequest(BaseModel):
    agent_id: str
    sdp_offer: str
    idempotency_key: str = Field(min_length=1, max_length=128)
    voice: str | None = None
    speech_eagerness: str | None = None
    idle_timeout_s: int | None = None
    instructions: LiveInstructionOverrides | None = None


class TypedInputRequest(BaseModel):
    text: str
    client_event_id: str = Field(min_length=1, max_length=128)


def _typed_fragment(row: dict) -> dict:
    return {
        "id": row["id"],
        "speaker": row["speaker"],
        "source": row.get("source") or "voice",
        "delta": row["delta"],
        "start_ms": row["start_ms"],
        "end_ms": row["end_ms"],
        "created_at": row.get("created_at"),
    }


def _typed_input_response(fragment: dict, append_status: str, *, success_status: int):
    body = {"fragment": _typed_fragment(fragment), "append_status": append_status}
    if append_status == "failed":
        return JSONResponse(status_code=502, content={
            **body, "detail": "append_failed", "error": "append_failed"})
    return JSONResponse(status_code=success_status, content=body)


def _public_snapshot(row: dict) -> dict:
    delegations = []
    for d in row.get("delegations") or []:
        delegations.append({
            "delegation_id": d["delegation_id"],
            "status": d["status"],
            "task_text": d.get("task_text"),
            "run_id": d.get("run_id"),
            "agent_session_id": d.get("agent_session_id"),
            "hitl_run_id": d.get("hitl_run_id"),
            "cancel_reason": d.get("cancel_reason"),
            "error": d.get("error"),
            "created_at": d.get("created_at"),
            "started_at": d.get("started_at"),
            "completed_at": d.get("completed_at"),
        })
    return {
        "live_session_id": row["live_session_id"],
        "agent_id": row["agent_id"],
        "agent_session_id": row["agent_session_id"],
        "status": row["status"],
        "inference_state": row.get("inference_state"),
        "finalization_state": row.get("finalization_state"),
        "usage_seconds": row.get("usage_seconds"),
        "close_reason": row.get("close_reason"),
        "error": row.get("last_error"),
        "conversation_revision": row.get("conversation_revision"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
        "delegations": delegations,
    }


def _history_summary(row: dict, *, agent_name: str | None, delegation_count: int) -> dict:
    return {
        "live_session_id": row["live_session_id"],
        "agent_id": row["agent_id"],
        "agent_name": agent_name,
        "status": row["status"],
        "inference_state": row.get("inference_state"),
        "finalization_state": row.get("finalization_state"),
        "usage_seconds": row.get("usage_seconds"),
        "close_reason": row.get("close_reason"),
        "error": row.get("last_error"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
        "delegation_count": delegation_count,
    }


def _history_delegation(row: dict) -> dict:
    return {
        "delegation_id": row["delegation_id"],
        "status": row["status"],
        "offset_ms": row.get("offset_ms"),
        "task_text": row.get("task_text"),
        "run_id": row.get("run_id"),
        "agent_session_id": row.get("agent_session_id"),
        "hitl_run_id": row.get("hitl_run_id"),
        "cancel_reason": row.get("cancel_reason"),
        "error": row.get("error"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }


@router.get("/status")
async def live_status():
    cfg = get_realtime_config()
    return {
        "enabled": cfg.enabled,
        "model": cfg.model,
        "voice": cfg.voice,
        "speech_eagerness": cfg.speech_eagerness,
        "idle_timeout_s": cfg.idle_timeout_s,
        "max_session_minutes": cfg.max_session_minutes,
        "max_queued_delegations": cfg.max_queued_delegations,
        "typed_input_max_chars": TYPED_INPUT_MAX_CHARS,
        "api_key_configured": cfg.api_key_configured,
        "voices": list(SUPPORTED_VOICES),
        "instructions": cfg.instructions.to_dict(),
    }


@router.get("/sessions")
async def list_live_history(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    rows = await asyncio.to_thread(rt_store.list_live_sessions, limit=limit, offset=offset)
    total = await asyncio.to_thread(rt_store.count_live_sessions)
    names: dict[str, str | None] = {}
    if rows:
        agents = await asyncio.to_thread(agent_store.list_agents)
        names = {a["agent_id"]: a.get("name") for a in agents}
    sessions = [
        _history_summary(
            row,
            agent_name=names.get(row["agent_id"]),
            delegation_count=int(row.get("delegation_count") or 0),
        )
        for row in rows
    ]
    return {"sessions": sessions, "total": total, "limit": limit, "offset": offset}


@router.post("/sessions")
async def create_live_session(payload: CreateLiveSessionRequest):
    cfg = get_realtime_config()
    if cfg.validation_error():
        raise HTTPException(status_code=400, detail=cfg.validation_error())
    if not cfg.usable:
        raise HTTPException(status_code=503, detail="realtime is not available")
    if len(payload.sdp_offer.encode("utf-8")) > MAX_SDP_BYTES:
        raise HTTPException(status_code=400, detail="sdp_offer too large")
    if "m=video" in payload.sdp_offer:
        raise HTTPException(status_code=400, detail="video offers are not supported in v1")
    if await asyncio.to_thread(agent_store.get_agent, payload.agent_id) is None:
        raise HTTPException(status_code=404, detail="agent not found")

    overrides: dict = {}
    if payload.voice is not None:
        overrides["voice"] = payload.voice
    if payload.speech_eagerness is not None:
        overrides["speech_eagerness"] = payload.speech_eagerness
    if payload.idle_timeout_s is not None:
        overrides["idle_timeout_s"] = payload.idle_timeout_s
    if payload.instructions is not None:
        instr_overrides = payload.instructions.model_dump(exclude_none=True)
        if instr_overrides:
            overrides["instructions"] = instr_overrides

    manager = get_manager()
    manager.ensure_watchdog()
    try:
        row = await manager.create_session(
            agent_id=payload.agent_id, sdp_offer=payload.sdp_offer,
            idempotency_key=payload.idempotency_key, overrides=overrides or None)
    except ActiveSessionExists as exc:
        return JSONResponse(status_code=409, content={
            "detail": "active_session_exists",
            "error": "active_session_exists",
            "live_session_id": exc.live_session_id,
        })
    except IdempotencyConflict:
        raise HTTPException(status_code=409, detail="idempotency_key conflict")
    except AgentNotFound:
        raise HTTPException(status_code=404, detail="agent not found")
    except RealtimeUnavailable:
        raise HTTPException(status_code=503, detail="realtime is not available")
    except InvalidRequest as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except CreateOutcomeUnknown:
        return JSONResponse(status_code=502, content={"detail": "create_outcome_unknown", "error": "create_outcome_unknown"})
    except CreateFailed as exc:
        logger.warning("realtime live session create failed: %s", exc)
        return JSONResponse(status_code=502, content={"detail": "create_failed", "error": "create_failed"})

    # Idempotent replay of an in-flight creation: no SDP answer yet.
    if row.get("status") == "creating":
        return JSONResponse(status_code=202, content={
            "live_session_id": row["live_session_id"], "agent_id": row["agent_id"],
            "agent_session_id": row["agent_session_id"], "status": row["status"],
            "openai_session_id": row.get("openai_session_id"), "sdp_answer": row.get("sdp_answer"),
        })
    if row.get("status") == "failed":
        return JSONResponse(status_code=502, content={
            "detail": row.get("last_error") or "create_failed", "error": row.get("last_error") or "create_failed",
            "live_session_id": row["live_session_id"]})
    return JSONResponse(status_code=201, content={
        "live_session_id": row["live_session_id"],
        "agent_id": row["agent_id"],
        "agent_session_id": row["agent_session_id"],
        "openai_session_id": row.get("openai_session_id"),
        "sdp_answer": row.get("sdp_answer"),
        "status": row["status"],
    })


@router.get("/sessions/{live_session_id}/record")
async def get_live_history_record(live_session_id: str):
    row = await asyncio.to_thread(rt_store.snapshot, live_session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="live session not found")
    agent = await asyncio.to_thread(agent_store.get_agent, row["agent_id"])
    fragments = await asyncio.to_thread(rt_store.list_fragments, live_session_id)
    delegations = row.get("delegations") or []
    raw_overrides = row.get("instructions_overrides_json")
    overrides = json.loads(raw_overrides) if raw_overrides else None
    record = _history_summary(
        row,
        agent_name=agent.get("name") if agent else None,
        delegation_count=len(delegations),
    )
    record.update({
        "conversation_revision": row.get("conversation_revision"),
        "fragments": [
            {
                "id": f["id"],
                "speaker": f["speaker"],
                "source": f.get("source") or "voice",
                "delta": f["delta"],
                "start_ms": f["start_ms"],
                "end_ms": f["end_ms"],
                "created_at": f.get("created_at"),
            }
            for f in fragments
        ],
        "delegations": [_history_delegation(d) for d in delegations],
        "settings": {
            "model": row.get("model"),
            "voice": row.get("voice"),
            "speech_eagerness": row.get("speech_eagerness"),
            "idle_timeout_s": row.get("idle_timeout_s"),
            "instructions": row.get("instructions"),
            "instructions_overrides": overrides,
        },
    })
    return record


@router.get("/sessions/{live_session_id}")
async def get_live_session(live_session_id: str):
    await asyncio.to_thread(rt_store.touch_client_seen, live_session_id)
    row = await asyncio.to_thread(rt_store.snapshot, live_session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="live session not found")
    return _public_snapshot(row)


@router.post("/sessions/{live_session_id}/typed-input")
async def submit_live_typed_input(live_session_id: str, payload: TypedInputRequest):
    manager = get_manager()
    try:
        fragment, append_status = await manager.submit_typed_input(
            live_session_id, text=payload.text, client_event_id=payload.client_event_id)
    except AgentNotFound:
        raise HTTPException(status_code=404, detail="live session not found")
    except SessionNotActive:
        return JSONResponse(status_code=409, content={
            "detail": "session_not_active", "error": "session_not_active"})
    except InvalidTypedInput as exc:
        return JSONResponse(status_code=400, content={
            "detail": exc.code, "error": exc.code})
    except IdempotencyConflict:
        return JSONResponse(status_code=409, content={
            "detail": "client_event_id_conflict", "error": "client_event_id_conflict"})
    return _typed_input_response(fragment, append_status, success_status=201)


@router.post("/sessions/{live_session_id}/typed-input/{fragment_id}/append")
async def retry_live_typed_input_append(live_session_id: str, fragment_id: int):
    manager = get_manager()
    try:
        fragment, append_status = await manager.retry_typed_append(
            live_session_id, fragment_id)
    except AgentNotFound:
        raise HTTPException(status_code=404, detail="typed input not found")
    except SessionNotActive:
        return JSONResponse(status_code=409, content={
            "detail": "session_not_active", "error": "session_not_active"})
    return _typed_input_response(fragment, append_status, success_status=200)


@router.post("/sessions/{live_session_id}/delegations/{delegation_id}/cancel")
async def cancel_delegation(live_session_id: str, delegation_id: str):
    manager = get_manager()
    try:
        await manager.cancel_delegation(live_session_id, delegation_id)
    except AgentNotFound:
        raise HTTPException(status_code=404, detail="delegation not found")
    row = await asyncio.to_thread(rt_store.snapshot, live_session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="live session not found")
    return _public_snapshot(row)


@router.post("/sessions/{live_session_id}/close")
async def close_live_session(live_session_id: str):
    manager = get_manager()
    try:
        await manager.close_session(live_session_id)
    except AgentNotFound:
        raise HTTPException(status_code=404, detail="live session not found")
    row = await asyncio.to_thread(rt_store.snapshot, live_session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="live session not found")
    snap = _public_snapshot(row)
    code = 200 if snap["status"] in rt_store.TERMINAL_LIVE_STATUSES else 202
    return JSONResponse(status_code=code, content=snap)
