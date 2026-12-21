"""Project lookup agent tools."""

from __future__ import annotations

import json
import logging
from typing import Literal, Optional

from langchain_core.tools import tool

from .common import EXPECTED_TOOL_EXCEPTIONS, _sanitize_unexpected_error
from .schemas import ProjectGetInput, ProjectSearchInput

logger = logging.getLogger(__name__)

@tool(args_schema=ProjectSearchInput)
def project_search(
    query: str = "",
    domain: Optional[Literal["work", "personal"]] = None,
    status: Optional[Literal[
        "inquiry",
        "active",
        "paused",
        "completed",
        "cancelled",
    ]] = None,
    limit: int = 10,
) -> str:
    """確定済みプロジェクトを名前の部分一致で検索します。未解決候補は含みません。空クエリでは全件を対象に domain/status で絞り込みます。project_get と組み合わせて詳細を取得できます。"""
    try:
        from obsidian_ai_hub.web.services.projects import search_projects

        res = search_projects(query=query, domain=domain, status=status, limit=limit)
        return json.dumps(res, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("project_search failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("project_search failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)


@tool(args_schema=ProjectGetInput)
def project_get(project_id: int) -> str:
    """プロジェクトIDから詳細（サマリ紐付け、件数、project_path 等）を取得します。サマリは最新20件に制限して返します。"""
    try:
        from obsidian_ai_hub.web.services.projects import get_project_detail

        detail = get_project_detail(project_id)
        if detail is None:
            return json.dumps({"error": "プロジェクトが見つかりません"}, ensure_ascii=False)
        # Truncate summaries to latest 20 (get_project_detail already sorted newest first)
        summaries = detail.get("summaries") or []
        detail["summaries"] = summaries
        total = detail.get("summary_count", len(summaries))
        if len(summaries) > 20:
            detail["summaries"] = summaries[:20]
            detail["summaries_truncated"] = True
        else:
            detail["summaries_truncated"] = False
        detail["summary_count"] = total
        return json.dumps(detail, ensure_ascii=False)
    except EXPECTED_TOOL_EXCEPTIONS as exc:
        logger.warning("project_get failed: %s", exc)
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        logger.exception("project_get failed")
        return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)
