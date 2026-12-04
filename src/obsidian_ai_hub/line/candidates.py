"""Extract person property / relation candidates from LINE bundles.

The candidate shape and the HITL application path are shared with the daily
summary flow. The differences are the input (a conversation bundle instead of a
day summary), the evidence (message keys inside the bundle) and the
``source_ref`` namespace (``line://...``).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any, Optional

from obsidian_ai_hub.database import get_db_connection
from obsidian_ai_hub.hitl.service import register_run_and_questions
from obsidian_ai_hub.hitl.store import get_run
from obsidian_ai_hub.line import bundles as bundle_store
from obsidian_ai_hub.line.ingest import load_bundle_messages
from obsidian_ai_hub.line.identity import confirmed_people_in_room
from obsidian_ai_hub.summary.person_candidates import (
    _validate_and_build_property_candidates,
    _validate_and_build_relation_candidates,
    build_candidate_prompt_payload,
    filter_relations_within_confirmed_people,
)
from obsidian_ai_hub.utils import config, llm_client, prompt
from obsidian_ai_hub.web.services import person_properties, person_relations

logger = logging.getLogger(__name__)

PROMPT_PATH = config.BASE_DIR / "config" / "prompts" / "line_person_candidates.md"
HANDLER_NAME = "line.apply_person_candidates"
DISPLAY_TYPE = "line_person_changes"
MAX_MESSAGES = 500
MAX_PROPERTY_CANDIDATES = 15
MAX_RELATION_CANDIDATES = 15


def line_ref(room_key: str, message_key: str) -> str:
    return f"line://{room_key}/{message_key}"


def get_deterministic_run_id(bundle_id: str, stage_key: str) -> str:
    """One HITL run per room bundle stage snapshot.

    The stage key covers both the message content and the confirmed people in
    the room. A new export or a newly confirmed person therefore gets a new
    review run instead of silently reusing an old one.
    """
    return f"hitl_run_line_person_{bundle_id}_{stage_key[:10]}"


def format_conversation(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for m in messages[:MAX_MESSAGES]:
        stamp = (m.get("sent_at") or "")[:16].replace("T", " ")
        body = (m.get("body") or "").replace("\n", " / ")
        lines.append(
            f"[mk={m['message_key']}] {stamp} {m.get('sender_name') or '不明'} "
            f"({m.get('side')}): {body}"
        )
    if len(messages) > MAX_MESSAGES:
        lines.append(f"... 以降 {len(messages) - MAX_MESSAGES} 件を省略 ...")
    return "\n".join(lines)


def _normalize(text: Optional[str]) -> str:
    import re

    return re.sub(r"\s+", "", text or "")


def validate_evidence(
    raw_evidence: Any, messages_by_key: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Keep evidence items whose key is in the bundle and whose quote is verbatim."""
    if not isinstance(raw_evidence, list):
        return []
    valid: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_evidence:
        if not isinstance(item, dict):
            continue
        key = item.get("message_key")
        quote = item.get("quote")
        if not isinstance(key, str) or not isinstance(quote, str) or not quote.strip():
            continue
        message = messages_by_key.get(key)
        if message is None:
            continue
        if _normalize(quote) not in _normalize(message.get("body")):
            continue
        if key in seen:
            continue
        seen.add(key)
        valid.append(
            {
                "message_key": key,
                "quote": quote.strip()[:500],
                "sent_at": message.get("sent_at"),
                "sender_name": message.get("sender_name"),
                "side": message.get("side"),
            }
        )
    return valid


def _with_line_evidence(
    raw_candidates: list[dict[str, Any]],
    messages_by_key: dict[str, dict[str, Any]],
    room_key: str,
) -> list[dict[str, Any]]:
    """Attach validated LINE evidence to raw candidates before shared validation."""
    enriched: list[dict[str, Any]] = []
    for raw in raw_candidates:
        evidence = validate_evidence(raw.get("evidence"), messages_by_key)
        if not evidence:
            continue
        primary = evidence[0]
        item = dict(raw)
        item["line_evidence"] = evidence
        item["source_ref"] = line_ref(room_key, primary["message_key"])
        item["observed_at"] = primary.get("sent_at")
        item["quote"] = primary["quote"]
        enriched.append(item)
    return enriched


def extract_candidates_for_bundle(
    bundle_id: str,
    *,
    conn: Optional[sqlite3.Connection] = None,
    dry_run: bool = False,
) -> Optional[dict[str, Any]]:
    """Extract property/relation candidates for one bundle and register a HITL run."""
    close_conn = False
    if conn is None:
        conn = get_db_connection()
        close_conn = True

    try:
        bundle = bundle_store.get_bundle(bundle_id, conn=conn)
        messages = load_bundle_messages(bundle_id, conn=conn)
        if not messages:
            if not dry_run:
                bundle_store.mark_incomplete(bundle_id, conn=conn)
            return {"bundle_id": bundle_id, "skipped": "no_messages"}

        room_people = confirmed_people_in_room(bundle["room_key"], conn=conn)
        confirmed_person_ids = {p["person_id"] for p in room_people}
        if not confirmed_person_ids:
            if not dry_run:
                bundle_store.mark_incomplete(bundle_id, conn=conn)
            return {"bundle_id": bundle_id, "skipped": "no_confirmed_people"}
        if bundle_store.make_person_set_hash(
            confirmed_person_ids
        ) != bundle["person_set_hash"]:
            if dry_run:
                return {"bundle_id": bundle_id, "skipped": "people_changed"}
            bundle = bundle_store.update_bundle_people(
                bundle_id, room_people, conn=conn
            )

        run_id = get_deterministic_run_id(bundle_id, bundle["stage_key"])
        existing_run = get_run(run_id, conn=conn)
        if existing_run is not None:
            if not dry_run:
                bundle_store.mark_candidates_processed(
                    bundle_id, run_id=run_id, conn=conn
                )
            return {"bundle_id": bundle_id, "run_id": run_id, "skipped": "existing_run"}

        people_map = {p["person_id"]: p["display_name"] for p in room_people}

        all_defs = person_properties.list_property_definitions()
        db_defs = [d for d in all_defs if d.get("source_type") == "database"]
        active_rel_types = [
            t for t in person_relations.list_person_relation_types() if t.get("is_active")
        ]
        if not db_defs and not active_rel_types:
            return {"bundle_id": bundle_id, "skipped": "no_definitions"}

        existing_properties: list[dict[str, Any]] = []
        for pid in confirmed_person_ids:
            existing_properties.extend(
                p
                for p in person_properties.list_person_properties(pid)
                if p.get("source_type") == "database"
            )

        existing_relations: list[dict[str, Any]] = []
        seen_rel: set[str] = set()
        for pid in confirmed_person_ids:
            for rel in person_relations.list_person_relations_for_person(pid):
                rid = rel.get("relation_id")
                if rid and rid not in seen_rel:
                    seen_rel.add(rid)
                    existing_relations.append(rel)

        # 両端が確定人物のリレーションのみに絞る（他は候補になり得ない）
        existing_relations = filter_relations_within_confirmed_people(
            existing_relations, confirmed_person_ids
        )

        coverage_note = _coverage_note(bundle)

        rendered = prompt.render_prompt(
            PROMPT_PATH,
            {
                **build_candidate_prompt_payload(
                    db_defs=db_defs,
                    active_rel_types=active_rel_types,
                    existing_properties=existing_properties,
                    existing_relations=existing_relations,
                ),
                "CONFIRMED_PEOPLE": json.dumps(room_people, ensure_ascii=False, indent=2),
                "ROOM_NAME": bundle["room_display_name"],
                "PERIOD_START": bundle["period_start"],
                "PERIOD_END": bundle["period_end"],
                "COVERAGE_NOTE": coverage_note,
                "MAX_PROPERTY_CANDIDATES": str(MAX_PROPERTY_CANDIDATES),
                "MAX_RELATION_CANDIDATES": str(MAX_RELATION_CANDIDATES),
                "CONVERSATION": format_conversation(messages),
            },
        )

        response = llm_client.generate_llm_response(
            provider=config.MAKE_TODAY_TARGET_PROVIDER,
            model=config.MAKE_TODAY_TARGET_MODEL,
            prompt=rendered,
            temperature=0.1,
            max_tokens=32768,
        )
        data = _parse_json_object(response)
        messages_by_key = {m["message_key"]: m for m in messages}

        raw_props = _with_line_evidence(
            [c for c in (data.get("property_candidates") or []) if isinstance(c, dict)],
            messages_by_key,
            bundle["room_key"],
        )
        raw_rels = _with_line_evidence(
            [c for c in (data.get("relation_candidates") or []) if isinstance(c, dict)],
            messages_by_key,
            bundle["room_key"],
        )

        valid_props = _validate_and_build_property_candidates(
            raw_props, "", confirmed_person_ids, people_map, db_defs, existing_properties
        )
        valid_rels = _validate_and_build_relation_candidates(
            raw_rels,
            "",
            confirmed_person_ids,
            people_map,
            active_rel_types,
            existing_relations,
        )

        valid_props = valid_props[:MAX_PROPERTY_CANDIDATES]
        valid_rels = valid_rels[:MAX_RELATION_CANDIDATES]

        questions_data = _build_questions(valid_props, valid_rels)

        if dry_run:
            return {
                "bundle_id": bundle_id,
                "run_id": run_id,
                "property_candidates": valid_props,
                "relation_candidates": valid_rels,
            }

        if not questions_data:
            bundle_store.mark_candidates_processed(bundle_id, run_id=None, conn=conn)
            return {"bundle_id": bundle_id, "created": 0}

        register_run_and_questions(
            run_id=run_id,
            handler=HANDLER_NAME,
            checkpoint=json.dumps(
                {
                    "bundle_id": bundle_id,
                    "room_key": bundle["room_key"],
                    "period_start": bundle["period_start"],
                    "period_end": bundle["period_end"],
                    "person_ids": sorted(confirmed_person_ids),
                    "applied_candidate_keys": [],
                    "skipped_candidate_keys": [],
                },
                ensure_ascii=False,
            ),
            question_set_id="set_1",
            questions_data=questions_data,
            conn=conn,
            title=f"{bundle['room_display_name']} {bundle['period_start']}〜{bundle['period_end']} 人物変更候補",
            description=(
                f"LINE会話（{bundle['room_display_name']} / "
                f"確定人物 {len(confirmed_person_ids)}名）から抽出された"
                "人物属性・関係の変更候補です。"
            ),
            display_type=DISPLAY_TYPE,
        )

        bundle_store.mark_candidates_processed(bundle_id, run_id=run_id, conn=conn)
        return {
            "bundle_id": bundle_id,
            "run_id": run_id,
            "created": len(questions_data),
        }
    finally:
        if close_conn:
            conn.close()


def _build_questions(
    valid_props: list[dict[str, Any]], valid_rels: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    seq = 0
    for cand in valid_props:
        op = cand["operation"]
        op_label = {"create": "新規作成", "update": "更新", "delete": "削除"}.get(op, op)
        questions.append(
            {
                "question_key": cand["candidate_key"],
                "question_type": "select",
                "display_text": (
                    f"【LINE属性{op_label}】{cand['person_name']} の"
                    f"「{cand['property_display_name']}」"
                ),
                "title": f"LINE属性{op_label}: {cand['person_name']}（{cand['property_display_name']}）",
                "prompt": f"{cand['person_name']} の属性「{cand['property_display_name']}」を{op_label}しますか？",
                "choices": [
                    {"value": "apply", "label": "適用"},
                    {"value": "skip", "label": "見送り"},
                ],
                "is_required": 1,
                "sequence": seq,
                "context_json": cand,
            }
        )
        seq += 1

    for cand in valid_rels:
        op = cand["operation"]
        op_label = {"create": "新規作成", "update": "更新", "delete": "削除"}.get(op, op)
        questions.append(
            {
                "question_key": cand["candidate_key"],
                "question_type": "select",
                "display_text": (
                    f"【LINE関係{op_label}】{cand['subject_person_name']} → "
                    f"{cand['object_person_name']}（{cand['relation_type_forward_label']}）"
                ),
                "title": (
                    f"LINE関係{op_label}: {cand['subject_person_name']} → "
                    f"{cand['object_person_name']}"
                ),
                "prompt": (
                    f"{cand['subject_person_name']} と {cand['object_person_name']} の"
                    f"関係「{cand['relation_type_forward_label']}」を{op_label}しますか？"
                ),
                "choices": [
                    {"value": "apply", "label": "適用"},
                    {"value": "skip", "label": "見送り"},
                ],
                "is_required": 1,
                "sequence": seq,
                "context_json": cand,
            }
        )
        seq += 1
    return questions


def _coverage_note(bundle: dict[str, Any]) -> str:
    start = bundle.get("covered_start") or "不明"
    end = bundle.get("covered_end") or "不明"
    return (
        f"この部屋のエクスポートが実際に覆っている範囲は {start} 〜 {end} です。"
        "範囲外の期間について『発言が無かった』と解釈しないでください。"
    )


def _parse_json_object(response: str) -> dict[str, Any]:
    cleaned = response.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2 and lines[-1].strip().startswith("```"):
            cleaned = "\n".join(lines[1:-1])
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        logger.error("Failed to decode LINE candidate JSON: %s", exc)
        raise ValueError(f"Invalid JSON response from LINE candidate extraction: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("LINE candidate extraction must return a JSON object")
    return data
