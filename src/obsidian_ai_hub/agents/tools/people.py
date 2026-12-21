"""People lookup and relation agent tools."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from langchain_core.tools import BaseTool, tool

from .common import EXPECTED_TOOL_EXCEPTIONS, _sanitize_unexpected_error
from .schemas import (
    PeopleRelationsWalkInput,
    PeopleSearchInput,
    PersonGetInput,
)

logger = logging.getLogger(__name__)

def _resolve_person_vault_note(vault_id: str) -> Optional[Dict[str, Any]]:
    """Resolve vault_id (frontmatter id) to a Vault person note's content.

    Uses a lightweight single-note lookup (stops at first matching ``id``) to
    avoid re-parsing every person note on each ``people_get`` invocation.
    Returns ``{\"relative_path\": str, \"content\": str}`` or ``None`` if not
    found. Gracefully skips on any I/O or loader failure.
    """
    try:
        from obsidian_ai_hub.utils import config as app_config
        from obsidian_ai_hub.utils.people_loader import find_person_note_path_by_vault_id

        target_path = find_person_note_path_by_vault_id(vault_id)
        if target_path is None or not target_path.is_file():
            return None
        # Verify containment before reading to avoid disclosing arbitrary files via symlink.
        try:
            resolved = target_path.resolve()
            vault_root = Path(app_config.PRIMARY_VAULT_PATH).resolve()
            rel = str(resolved.relative_to(vault_root))
        except ValueError:
            logger.warning("people_get: vault note %s is outside PRIMARY_VAULT_PATH; skipping", target_path)
            return None
        try:
            content = resolved.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("people_get: failed to read vault note %s: %s", resolved, exc)
            return None
        return {"relative_path": rel, "content": content}
    except Exception as exc:
        logger.warning("people_get: vault note resolution failed for vault_id=%s: %s", vault_id, exc)
        return None


@tool(args_schema=PeopleSearchInput)
def people_search(query: str, limit: int = 10) -> str:
    """確定済み人物（people + person_aliases）を名前・別名の部分一致で検索します。未解決候補は除外。"""
    try:
        from obsidian_ai_hub.web.services.people import search_people

        res = search_people(query=query, limit=limit)
        return json.dumps(res, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("people_search failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("people_search failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)


def _make_people_get_tool(trusted_ctx: Optional[Dict[str, Any]] = None) -> BaseTool:
    @tool(args_schema=PersonGetInput)
    def people_get(person_id: str) -> str:
        """人物IDから詳細（別名、全属性値・履歴、直接接続リレーション、本人との直接関係、人物メモリ、関連サマリ、件数）を取得します。特定人物メッセージを個人化する際は people_search → people_get を使用し、relationship_to_principal が空/nullの場合は本人との関係を推測・言及しないでください。"""
        try:
            from obsidian_ai_hub.web.services.people import get_person_detail
            from obsidian_ai_hub.web.services.person_properties import get_person_properties_for_ai
            from obsidian_ai_hub.web.services.person_relations import (
                get_person_relations_for_ai,
                get_relationship_to_principal_for_ai,
            )

            detail = get_person_detail(person_id)
            if detail is None:
                return json.dumps({"error": "人物が見つかりません"}, ensure_ascii=False)
            vault_id = detail.get("vault_id")
            if vault_id:
                vault_note = _resolve_person_vault_note(str(vault_id))
                if vault_note is not None:
                    detail["vault_note"] = vault_note

            try:
                detail["properties"] = get_person_properties_for_ai(person_id)
            except Exception as p_exc:
                logger.warning("people_get: failed to fetch properties for person_id=%s: %s", person_id, p_exc)
                detail["properties"] = []

            try:
                detail["related_people"] = get_person_relations_for_ai(person_id)
            except Exception as r_exc:
                logger.warning("people_get: failed to fetch related_people for person_id=%s: %s", person_id, r_exc)
                detail["related_people"] = []

            principal_id = trusted_ctx.get("principal_person_id") if trusted_ctx else None
            principal_name = trusted_ctx.get("principal_display_name") if trusted_ctx else None
            now_dt = trusted_ctx.get("now") if trusted_ctx else None
            today_str = now_dt.strftime("%Y-%m-%d") if hasattr(now_dt, "strftime") else None

            try:
                detail["relationship_to_principal"] = get_relationship_to_principal_for_ai(
                    target_person_id=person_id,
                    principal_person_id=principal_id,
                    principal_display_name=principal_name,
                    today_str=today_str,
                )
            except Exception as rel_exc:
                logger.warning("people_get: failed to fetch relationship_to_principal for person_id=%s: %s", person_id, rel_exc)
                detail["relationship_to_principal"] = None

            try:
                from obsidian_ai_hub.memory.context import _check_memory_validity
                from obsidian_ai_hub.database import get_db_connection
                from obsidian_ai_hub.memory.models import deserialize_memory
                from datetime import datetime, timezone

                ref_now = now_dt if hasattr(now_dt, "date") else datetime.now(timezone.utc)
                conn = get_db_connection()
                person_memories = []
                try:
                    cur = conn.cursor()
                    cur.execute(
                        """
                        SELECT m.* FROM memories m
                        JOIN memory_people mp ON m.memory_id = mp.memory_id
                        WHERE mp.person_id = ? AND m.scope = 'person' AND m.status = 'approved'
                        ORDER BY m.updated_at DESC
                        """,
                        (person_id,),
                    )
                    for row in cur:
                        m = deserialize_memory(dict(row))
                        is_active, _ = _check_memory_validity(m, ref_now)
                        if not is_active:
                            continue
                        content = m.get("content") or ""
                        if len(content) > 1000:
                            content = content[:1000] + "…"
                        person_memories.append({
                            "kind": m.get("kind"),
                            "content": content,
                            "valid_from": m.get("valid_from"),
                            "valid_until": m.get("valid_until"),
                        })
                        if len(person_memories) >= 20:
                            break
                finally:
                    conn.close()
                detail["person_memories"] = person_memories
            except Exception as pm_exc:
                logger.warning("people_get: failed to fetch person_memories for person_id=%s: %s", person_id, pm_exc)
                detail["person_memories"] = []

            return json.dumps(detail, ensure_ascii=False)
        except EXPECTED_TOOL_EXCEPTIONS as exc:
            logger.warning("people_get failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("people_get failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    people_get.name = "people_get"  # type: ignore[attr-defined]
    return people_get


people_get = _make_people_get_tool(None)


@tool(args_schema=PeopleRelationsWalkInput)
def people_relations_walk(
    person_id: str,
    max_hops: int = 2,
    relation_type_slugs: Optional[List[str]] = None,
    statuses: Optional[List[str]] = None,
    direction: str = "both",
    max_nodes: int = 50,
    max_edges: int = 200,
) -> str:
    """起点人物から人物間リレーションを最大3ホップまで辿り、到達人物(nodes)と辺(edges)のグラフを返します。直接接続だけでは分からない間接的なつながりを調べる際に使用してください。既定2ホップ・双方向探索・件数上限つき。note/evidence/内部IDは返しません。"""
    try:
        from obsidian_ai_hub.web.services.person_relations import (
            walk_person_relations_for_ai,
        )

        result = walk_person_relations_for_ai(
            person_id=person_id,
            max_hops=max_hops,
            relation_type_slugs=relation_type_slugs,
            statuses=statuses,
            direction=direction,  # type: ignore[arg-type]
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
        return json.dumps(result, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("people_relations_walk failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("people_relations_walk failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)
