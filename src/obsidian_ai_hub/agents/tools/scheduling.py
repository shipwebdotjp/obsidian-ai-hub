"""Planner and Scheduler Job / Workflow registration agent tools."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from langchain_core.tools import BaseTool, tool

from obsidian_ai_hub.planner import categories as planner_categories
from obsidian_ai_hub.planner import time_entries as planner_time_entries

from .common import _sanitize_unexpected_error
from .schemas import (
    ListPublishedWorkflowsInput,
    PlannerAddTimeEntryInput,
    PlannerListCategoriesInput,
    RegisterOneShotJobInput,
    RegisterOneShotWorkflowJobInput,
    RegisterRecurringJobInput,
    RegisterRecurringWorkflowJobInput,
    SetRecurringJobEnabledInput,
)

logger = logging.getLogger(__name__)

def _make_planner_add_time_entry_tool() -> BaseTool:
    """Build the ``planner_add_time_entry`` tool.

    Records are local and reversible, so this intentionally creates the record
    directly (source='manual') instead of going through HITL. The shared
    planner validation still enforces duration and future-time limits.
    """

    @tool("planner_add_time_entry", args_schema=PlannerAddTimeEntryInput)
    def planner_add_time_entry(
        title: str,
        start_at: str,
        end_at: str,
        category_id: Optional[str] = None,
        note: Optional[str] = None,
    ) -> str:
        """プランナーの時間ログに実績を1件追加します。

        ユーザーが記録の追加を依頼したときだけ呼び出してください。5分以上24時間以内の
        時間帯で、終了は現在時刻+5分以内に限ります。未来の予定は記録できないため、
        そのような依頼にはこのツールを使わず、その旨をユーザーに伝えてください。
        カテゴリを付ける場合は、先に planner_list_categories で一覧を取得し、
        内容に最も近い category_id を選んでください。どれにも合わない場合は
        is_fallback が true のカテゴリを使うか、省略してください。
        呼び出しごとに1件作成します。同じ時間帯に既存記録がある場合は overlaps に返る
        ので、必要ならユーザーに確認してください。
        """
        try:
            entry, overlaps = planner_time_entries.create_manual_entry(
                title=title,
                start_at=start_at,
                end_at=end_at,
                category_id=category_id,
                note=note,
            )
            return json.dumps(
                {"status": "created", "entry": entry, "overlaps": overlaps},
                ensure_ascii=False,
            )
        except ValueError as exc:
            logger.warning("planner_add_time_entry validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("planner_add_time_entry failed")
            return json.dumps(
                {"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False
            )

    return planner_add_time_entry


def _make_planner_list_categories_tool() -> BaseTool:
    """Build the ``planner_list_categories`` tool.

    Categories are user-managed rows, so the catalog is read at call time
    instead of being embedded in ``planner_add_time_entry``'s description.
    """

    @tool("planner_list_categories", args_schema=PlannerListCategoriesInput)
    def planner_list_categories() -> str:
        """プランナーの記録に付けられるカテゴリを一覧取得します。

        planner_add_time_entry でカテゴリを付ける前に呼び出し、返った
        category_id を指定してください。非表示のカテゴリは含まれません。
        is_fallback が true のカテゴリは、どれにも当てはまらない記録用です。
        """
        try:
            items = planner_categories.list_selectable_categories()
            return json.dumps(
                {"status": "ok", "count": len(items), "categories": items},
                ensure_ascii=False,
            )
        except Exception as exc:
            logger.exception("planner_list_categories failed")
            return json.dumps(
                {"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False
            )

    return planner_list_categories


def _make_register_one_shot_job_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a register_one_shot_job tool bound to a trusted execution context.

    The registration source (agent/session/run IDs) is injected from the
    trusted context so the LLM cannot spoof it via tool inputs.
    """

    @tool(args_schema=RegisterOneShotJobInput)
    def register_one_shot_job(command: str, run_at: Optional[str] = None) -> str:
        """任意コマンドをワンショット実行ジョブとして登録し、次回job_runner起動時または指定日時以降に一度だけ実行します。"""
        try:
            from obsidian_ai_hub.scheduler_jobs import one_shot as _one_shot

            ctx = trusted_ctx if isinstance(trusted_ctx, dict) else {}
            res = _one_shot.register_one_shot_job(
                command,
                run_at,
                agent_id=str(ctx.get("agent_id")) if ctx.get("agent_id") else None,
                session_id=str(ctx.get("session_id")) if ctx.get("session_id") else None,
                run_id=str(ctx.get("run_id")) if ctx.get("run_id") else None,
            )
            return json.dumps(
                {
                    "job_id": res["job_id"],
                    "status": res["status"],
                    "run_at_utc": res["run_at_utc"],
                },
                ensure_ascii=False,
            )
        except ValueError as exc:
            logger.warning("register_one_shot_job validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("register_one_shot_job failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    register_one_shot_job.name = "register_one_shot_job"  # type: ignore[attr-defined]
    return register_one_shot_job


def _recurring_trusted_ids(trusted_ctx: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    ctx = trusted_ctx if isinstance(trusted_ctx, dict) else {}
    return {
        "agent_id": str(ctx.get("agent_id")) if ctx.get("agent_id") else None,
        "session_id": str(ctx.get("session_id")) if ctx.get("session_id") else None,
        "run_id": str(ctx.get("run_id")) if ctx.get("run_id") else None,
    }


def _make_register_recurring_job_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a register_recurring_job tool bound to a trusted execution context.

    The registration source (agent/session/run IDs) is injected from the
    trusted context so the LLM cannot spoof ownership via tool inputs.
    """

    @tool(args_schema=RegisterRecurringJobInput)
    def register_recurring_job(job_id: str, command: str, schedule: dict) -> str:
        """定期実行ジョブを新規登録し、指定スケジュールの次回枠から実行します。登録したAgentだけが後で有効／無効を切り替えられます。"""
        try:
            from obsidian_ai_hub.scheduler_jobs import recurring as _recurring

            ids = _recurring_trusted_ids(trusted_ctx)
            res = _recurring.register_recurring_job(
                job_id,
                command,
                schedule,
                agent_id=ids["agent_id"],
                session_id=ids["session_id"],
                run_id=ids["run_id"],
            )
            return json.dumps(res, ensure_ascii=False)
        except ValueError as exc:
            logger.warning("register_recurring_job validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("register_recurring_job failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    register_recurring_job.name = "register_recurring_job"  # type: ignore[attr-defined]
    return register_recurring_job


def _make_set_recurring_job_enabled_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a set_recurring_job_enabled tool bound to a trusted context.

    Ownership is enforced from the trusted agent_id, so the LLM cannot toggle
    jobs registered by a human or by another Agent.
    """

    @tool(args_schema=SetRecurringJobEnabledInput)
    def set_recurring_job_enabled(job_id: str, enabled: bool) -> str:
        """自身が登録し人間に編集されていない定期ジョブだけを有効／無効にします。"""
        try:
            from obsidian_ai_hub.scheduler_jobs import recurring as _recurring

            ids = _recurring_trusted_ids(trusted_ctx)
            res = _recurring.set_recurring_job_enabled(
                job_id,
                enabled,
                agent_id=ids["agent_id"],
            )
            return json.dumps(res, ensure_ascii=False)
        except ValueError as exc:
            logger.warning("set_recurring_job_enabled validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("set_recurring_job_enabled failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    set_recurring_job_enabled.name = "set_recurring_job_enabled"  # type: ignore[attr-defined]
    return set_recurring_job_enabled


def _make_list_published_workflows_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a read-only tool listing workflows runnable by Scheduler Jobs."""

    @tool(args_schema=ListPublishedWorkflowsInput)
    def list_published_workflows() -> str:
        """Scheduler Job の対象にできる公開 Workflow（公開済み Revision と inputs_schema）を一覧します。"""
        try:
            from obsidian_ai_hub.workflow.store import list_schedulable_workflows

            return json.dumps(
                {"items": list_schedulable_workflows()}, ensure_ascii=False
            )
        except Exception as exc:
            logger.exception("list_published_workflows failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    list_published_workflows.name = "list_published_workflows"  # type: ignore[attr-defined]
    return list_published_workflows


def _make_register_one_shot_workflow_job_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a one-shot Workflow job registration tool bound to a trusted context."""

    @tool(args_schema=RegisterOneShotWorkflowJobInput)
    def register_one_shot_workflow_job(
        workflow_id: str,
        inputs: Optional[Dict[str, Any]] = None,
        run_at: Optional[str] = None,
    ) -> str:
        """公開 Workflow をワンショット実行ジョブとして登録し、次回job_runner起動時または指定日時以降に一度だけRunを作成します。"""
        try:
            from obsidian_ai_hub.scheduler_jobs import one_shot as _one_shot

            ctx = trusted_ctx if isinstance(trusted_ctx, dict) else {}
            res = _one_shot.register_one_shot_workflow_job(
                workflow_id,
                inputs or {},
                run_at,
                agent_id=str(ctx.get("agent_id")) if ctx.get("agent_id") else None,
                session_id=str(ctx.get("session_id")) if ctx.get("session_id") else None,
                run_id=str(ctx.get("run_id")) if ctx.get("run_id") else None,
            )
            return json.dumps(
                {
                    "job_id": res["job_id"],
                    "status": res["status"],
                    "target_kind": res.get("target_kind"),
                    "workflow_id": res.get("workflow_id"),
                    "run_at_utc": res["run_at_utc"],
                },
                ensure_ascii=False,
            )
        except ValueError as exc:
            logger.warning("register_one_shot_workflow_job validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("register_one_shot_workflow_job failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    register_one_shot_workflow_job.name = "register_one_shot_workflow_job"  # type: ignore[attr-defined]
    return register_one_shot_workflow_job


def _make_register_recurring_workflow_job_tool(
    trusted_ctx: Optional[Dict[str, Any]] = None,
) -> BaseTool:
    """Create a recurring Workflow job registration tool bound to a trusted context."""

    @tool(args_schema=RegisterRecurringWorkflowJobInput)
    def register_recurring_workflow_job(
        job_id: str,
        workflow_id: str,
        inputs: Optional[Dict[str, Any]] = None,
        schedule: Optional[Dict[str, Any]] = None,
    ) -> str:
        """公開 Workflow を定期実行ジョブとして登録します。発火のたびに最新の公開Revisionを使います。登録したAgentだけが後で有効／無効を切り替えられます。"""
        try:
            from obsidian_ai_hub.scheduler_jobs import recurring as _recurring

            ids = _recurring_trusted_ids(trusted_ctx)
            res = _recurring.register_recurring_job(
                job_id,
                schedule=schedule,
                workflow={"workflow_id": workflow_id, "inputs": inputs or {}},
                agent_id=ids["agent_id"],
                session_id=ids["session_id"],
                run_id=ids["run_id"],
            )
            return json.dumps(res, ensure_ascii=False)
        except ValueError as exc:
            logger.warning("register_recurring_workflow_job validation failed: %s", exc)
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        except Exception as exc:
            logger.exception("register_recurring_workflow_job failed")
            return json.dumps({"error": _sanitize_unexpected_error(exc)}, ensure_ascii=False)

    register_recurring_workflow_job.name = "register_recurring_workflow_job"  # type: ignore[attr-defined]
    return register_recurring_workflow_job
