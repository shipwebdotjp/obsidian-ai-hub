#!/usr/bin/env python3
import argparse
import logging
import sys
from datetime import date, datetime

from obsidian_ai_hub import (
    do_backup,
    make_today_target,
    notify_today_schedule,
    write_today_schedule,
    rebuild_retrieval,
    rebuild_valut,
    research_agent,
    suggest_research_theme,
    summerize_day,
    summerize_week,
    summerize_month,
    sync_knowledge,
    sync_valut,
    take_screenshot,
    scan_line_inbox,
    search_obsidian_vault,
    review_draft,
)
from obsidian_ai_hub.cli.runtime import emit_progress
from obsidian_ai_hub.coach import weekly_checkin
from obsidian_ai_hub.handler import add_research_theme

# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


def register_hitl_handlers():
    """Register all HITL feature handlers.

    Compatibility forwarder for callers of ``obsidian_ai_hub.main``; the
    composition root itself lives in ``obsidian_ai_hub.hitl.composition`` and
    registers lazy wrappers so no feature module is imported here.
    """
    from obsidian_ai_hub.hitl.composition import register_hitl_handlers as _register

    _register()


def _usage_error(message: str) -> None:
    """Report invalid argument combinations the way a parser would."""
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


def default_namespace() -> argparse.Namespace:
    """Every attribute ``dispatch`` may read, with its default value.

    Subcommands start from this namespace and overwrite what they define, so
    no argparse flag surface is needed.
    """
    return argparse.Namespace(
        merge_inbox=False,
        make_target=False,
        write_today_schedule=False,
        summerize_week=False,
        week_date=None,
        review_draft=False,
        review_week_date=None,
        summerize_month=False,
        month=None,
        summerize_day=False,
        day_date=None,
        backup=False,
        notify_today_schedule=False,
        sync_knowledge=False,
        sync_vault=False,
        sync_people=False,
        rebuild_vault=False,
        rebuild_retrieval_index=False,
        research_agent=False,
        add_research_theme=False,
        suggest_research_theme=False,
        generate_planner_proposals=False,
        materialize_planner_recurring=False,
        planner_dry_run=False,
        screenshot=False,
        display=1,
        scan_line_inbox=False,
        log_activity=False,
        vault_search=False,
        query=None,
        k=10,
        search_mode="hybrid",
        json=False,
        vault=None,
        theme=None,
        direction=None,
        context=None,
        output_style=None,
        research_mode=None,
        project_id=None,
        memory_extract=False,
        memory_interview=False,
        memory_interview_week=None,
        week=None,
        memory_review=False,
        id=None,
        approve=False,
        reject=False,
        edit=False,
        content=None,
        memory_delete=False,
        yes=False,
        memory_compile=False,
        for_purpose=None,
        render_copilot_profile=False,
        serve=False,
        serve_host=None,
        serve_port=None,
        debug=False,
        hitl_dispatch=False,
        hitl_worker=False,
        memory_maintain=False,
        system_maintenance=False,
        cleanup_line_webhooks=False,
        cleanup_execution_logs=False,
        import_apple_health=False,
        healthcare_export_dir=None,
        healthcare_batch_size=None,
        healthcare_dry_run=False,
        health_summaries=False,
        health_summaries_from=None,
        health_summaries_force=False,
        health_summaries_dry_run=False,
        gmail_authorize=False,
        agent_chat=False,
        agent_id=None,
        agent_prompt=None,
        resume_session=None,
        agent_output="text",
        coding=False,
        task_agent=None,
        workflow_import=None,
        workflow_validate=None,
        workflow_publish=None,
        workflow_run=None,
        workflow_inputs=None,
        workflow_approve=False,
        workflow_wait=False,
        workflow_execute=False,
        workflow_timeout=None,
        agent_create=None,
        vault_write=None,
        vault_content=None,
        vault_overwrite=False,
        prompt_args=[],
    )


def dispatch(args: argparse.Namespace) -> None:
    """Validate and execute one operation from a populated namespace."""
    from obsidian_ai_hub.cli.parser import wants_json
    from obsidian_ai_hub.cli.runtime import set_json_mode

    set_json_mode(wants_json(args))
    ran = False

    def run_and_log(fn, name: str, cmd_args: dict = None, job_id: str = None,
                    empty_result_predicate=None, backup_report: bool = False):
        import uuid
        from obsidian_ai_hub.utils import execution_logger

        run_id = str(uuid.uuid4())
        token = execution_logger.current_run_id.set(run_id)

        def record_backup_targets(report):
            if backup_report and isinstance(report, do_backup.BackupReport):
                execution_logger.record_backup_run_targets(run_id, report.targets)

        execution_logger.start_command_run(run_id, name, cmd_args or {})
        emit_progress(f"[START] {name} at {datetime.now().isoformat()}")
        try:
            res = fn()
            record_backup_targets(res)
            execution_logger.succeed_command_run(run_id, res)
            if job_id is not None:
                is_empty = bool(empty_result_predicate(res)) if empty_result_predicate else False
                if is_empty:
                    execution_logger.suppress_command_run(run_id)
                execution_logger.upsert_job_state(job_id, result=res if isinstance(res, dict) else None)
            return res
        except SystemExit as e:
            if e.code is not None and e.code != 0:
                emit_progress(f"[ERROR] {name}: SystemExit({e.code})")
                execution_logger.fail_command_run(run_id, e)
                if job_id is not None:
                    execution_logger.upsert_job_state(job_id, error=e)
            else:
                # A clean self-exit (code 0/None) used to leave the run
                # `running` forever; record it as succeeded instead.
                execution_logger.succeed_command_run(
                    run_id, f"Exited with code {e.code} (no result recorded)"
                )
            raise
        except Exception as e:
            emit_progress(f"[ERROR] {name}: {type(e).__name__}")
            if backup_report and isinstance(e, do_backup.BackupError) and e.report is not None:
                record_backup_targets(e.report)
                execution_logger.fail_command_run(
                    run_id, e, summary=str(e.report)
                )
            else:
                execution_logger.fail_command_run(run_id, e)
            if job_id is not None:
                execution_logger.upsert_job_state(job_id, error=e)
            raise
        except BaseException as e:
            # KeyboardInterrupt and friends bypass `except Exception`; record
            # them as failed with the real traceback instead of leaking a
            # `running` row.
            emit_progress(f"[ERROR] {name}: {type(e).__name__}")
            execution_logger.fail_command_run(run_id, e)
            raise
        finally:
            emit_progress(f"[END] {name} at {datetime.now().isoformat()}")
            # Backstop for any path that skipped finalization above.
            execution_logger.finalize_command_run_unless_terminal(run_id)
            execution_logger.current_run_id.reset(token)

    # Cross-argument rules that a single subcommand cannot express.
    if getattr(args, "coding", False):
        if args.resume_session and args.project_id is not None:
            _usage_error("--project-id と --resume は併用できません")
        if not args.resume_session and args.project_id is None:
            _usage_error(
                "coding run では新規時に --project-id、再開時に --resume が必要です"
            )

    if (
        args.research_agent
        and args.research_mode == "project"
        and args.project_id is None
    ):
        _usage_error("research run --mode project には --project-id が必要です")

    if args.workflow_timeout is not None and not args.workflow_wait:
        _usage_error("workflow run --timeout は --wait と併用してください")

    if args.agent_create is not None and not args.agent_create.strip():
        _usage_error("agent create には空でないパスが必要です")

    if args.task_agent is not None and not args.task_agent.strip():
        _usage_error("task run には空でない TEXT が必要です")

    if args.memory_review and args.edit and not args.content:
        _usage_error("memory review --edit には --content が必要です")

    for _workflow_value in (
        args.workflow_import,
        args.workflow_validate,
        args.workflow_publish,
        args.workflow_run,
    ):
        if _workflow_value is not None and not _workflow_value.strip():
            _usage_error(
                "workflow のパス / Revision には空でない値を指定してください"
            )

    if args.vault_write is not None and not args.vault_write.strip():
        _usage_error("vault write には空でない相対パスが必要です")

    health_summaries_lookback = None
    if args.health_summaries_from is not None:
        try:
            _from_year, _from_month = args.health_summaries_from.split("-")
            if len(_from_year) != 4 or len(_from_month) != 2:
                raise ValueError(args.health_summaries_from)
            _from_first = date(int(_from_year), int(_from_month), 1)
        except ValueError:
            _usage_error("health summaries --from は YYYY-MM で指定してください")
        _this_month = date.today().replace(day=1)
        health_summaries_lookback = (
            (_this_month.year - _from_first.year) * 12
            + (_this_month.month - _from_first.month)
        )
        if health_summaries_lookback <= 0:
            _usage_error("health summaries --from は今月より前を指定してください")

    research_kwargs = {}
    if args.context is not None:
        research_kwargs["context"] = args.context
    if args.output_style is not None:
        research_kwargs["output_style"] = args.output_style
    if args.research_mode is not None:
        research_kwargs["mode"] = args.research_mode
    if args.project_id is not None:
        research_kwargs["project_id"] = args.project_id

    if args.merge_inbox:
        # Imported here (not at module scope): inbox merge pulls in Whisper
        # and torch, which the Web server must never load.
        from obsidian_ai_hub import obsidian_inbox_merge

        run_and_log(
            obsidian_inbox_merge.main,
            "merge_inbox",
            {},
            job_id="merge_inbox",
            empty_result_predicate=lambda r: bool(
                r and r.get("processed", 0) == 0 and r.get("failed", 0) == 0
            ),
        )
        ran = True
    if args.write_today_schedule:
        run_and_log(write_today_schedule.main, "write_today_schedule", {})
        ran = True
    if args.make_target:
        run_and_log(make_today_target.main, "make_target", {})
        ran = True
    if args.summerize_week:
        run_and_log(lambda: summerize_week.main(args.week_date), "summerize_week", {"week_date": args.week_date})
        ran = True
    if args.review_draft:
        run_and_log(lambda: review_draft.main(args.review_week_date), "review_draft", {"review_week_date": args.review_week_date})
        run_and_log(lambda: weekly_checkin.main(args.review_week_date), "weekly_checkin", {"review_week_date": args.review_week_date})
        ran = True
    if args.summerize_month:
        run_and_log(lambda: summerize_month.main(args.month), "summerize_month", {"month": args.month})
        ran = True
    if args.summerize_day:
        run_and_log(lambda: summerize_day.main(args.day_date), "summerize_day", {"day_date": args.day_date})
        ran = True
    if args.backup:
        run_and_log(do_backup.main, "backup", {}, backup_report=True)
        ran = True
    if args.notify_today_schedule:
        run_and_log(notify_today_schedule.main, "notify_today_schedule", {})
        ran = True
    if args.sync_knowledge:
        run_and_log(sync_knowledge.main, "sync_knowledge", {})
        ran = True
    if args.sync_vault:
        run_and_log(
            lambda: sync_valut.main(args.vault), "sync_vault", {"vault": args.vault}
        )
        ran = True
    if args.sync_people:
        from obsidian_ai_hub import sync_people

        run_and_log(sync_people.main, "sync_people", {})
        ran = True
    if args.rebuild_vault:
        run_and_log(
            lambda: rebuild_valut.main(args.vault),
            "rebuild_vault",
            {"vault": args.vault},
        )
        ran = True
    if getattr(args, "rebuild_retrieval_index", False):
        run_and_log(rebuild_retrieval.main, "rebuild_retrieval_index", {})
        ran = True
    if args.research_agent:
        run_and_log(
            lambda: research_agent.main(args.theme, **research_kwargs),
            "research_agent",
            {"theme": args.theme, **research_kwargs},
        )
        ran = True
    if args.add_research_theme:
        if not args.theme:
            raise ValueError("--add-research-theme requires --theme")
        run_and_log(
            lambda: add_research_theme.main(args.theme, direction=args.direction),
            "add_research_theme",
            {"theme": args.theme, "direction": args.direction},
        )
        ran = True
    if args.suggest_research_theme:
        run_and_log(suggest_research_theme.main, "suggest_research_theme", {})
        ran = True
    if args.generate_planner_proposals:
        from obsidian_ai_hub.planner.suggest import main as planner_suggest_main

        run_and_log(planner_suggest_main, "generate_planner_proposals", {})
        ran = True
    if getattr(args, "materialize_planner_recurring", False):
        from obsidian_ai_hub.planner import time_entries as planner_time_entries

        def _materialize_planner_recurring():
            result = planner_time_entries.materialize_recurring()
            print(result)
            return result

        run_and_log(
            _materialize_planner_recurring,
            "materialize_planner_recurring",
            {},
        )
        ran = True
    if getattr(args, "planner_dry_run", False):
        from obsidian_ai_hub.planner.suggest import dry_run_main as planner_dry_run_main

        run_and_log(planner_dry_run_main, "planner_dry_run", {})
        ran = True
    if args.screenshot:
        run_and_log(lambda: take_screenshot.main(args.display), "take_screenshot", {"display": args.display})
        ran = True
    if args.scan_line_inbox:
        run_and_log(scan_line_inbox.main, "scan_line_inbox", {})
        ran = True
    if args.log_activity:
        from obsidian_ai_hub.activity.interpretation import run_incremental_cycle

        run_and_log(run_incremental_cycle, "log_activity", {})
        ran = True
    if args.vault_search:
        run_and_log(
            lambda: search_obsidian_vault.main(
                query=args.query,
                k=args.k,
                search_mode=args.search_mode,
                json_output=args.json,
                vault_ids=args.vault,
            ),
            "vault_search",
            {"query": args.query, "k": args.k, "search_mode": args.search_mode, "json": args.json, "vault": args.vault},
        )
        ran = True
    if args.memory_extract:
        from obsidian_ai_hub import memory

        run_and_log(lambda: memory.extract_memories(args.week), "memory_extract", {"week": args.week})
        ran = True
    if args.memory_interview:
        from obsidian_ai_hub import memory

        run_and_log(
            lambda: memory.generate_interview_questions(args.memory_interview_week),
            "memory_interview",
            {"week": args.memory_interview_week},
        )
        ran = True
    if args.memory_review:
        from obsidian_ai_hub import memory

        action = None
        if args.approve:
            action = "approve"
        elif args.reject:
            action = "reject"
        elif args.edit:
            action = "edit"
        run_and_log(
            lambda: memory.review_memory(args.id, action, args.content),
            "memory_review",
            {"id": args.id, "action": action, "content": args.content},
        )
        ran = True
    if args.memory_delete:
        from obsidian_ai_hub import memory

        proceed = args.yes
        if not proceed:
            ans = input(f"Memory {args.id} を完全に削除しますか? (y/N): ")
            proceed = ans.lower() == "y"
        if proceed:
            run_and_log(lambda: memory.delete_memory(args.id), "memory_delete", {"id": args.id})
        else:
            print("キャンセルしました")
        ran = True
    if args.memory_compile:
        from obsidian_ai_hub import memory
        import json

        run_and_log(
            lambda: print(json.dumps(memory.compile_context(args.for_purpose), ensure_ascii=False, indent=2)),
            "memory_compile",
            {"for": args.for_purpose},
        )
        ran = True
    if getattr(args, "render_copilot_profile", False):
        from obsidian_ai_hub import memory

        run_and_log(
            lambda: print("\n".join(f"- {p}" for p in memory.render_copilot_profile())),
            "render_copilot_profile",
            {},
        )
        ran = True
    if args.serve:
        import os as _os

        host = args.serve_host or _os.getenv("OBSIDIAN_AI_HUB_HOST", "127.0.0.1")
        port = args.serve_port or int(_os.getenv("OBSIDIAN_AI_HUB_PORT", "8765"))
        token = _os.getenv("OBSIDIAN_AI_HUB_API_TOKEN", "")
        if not token:
            raise RuntimeError(
                "OBSIDIAN_AI_HUB_API_TOKEN is required to serve the web API. "
                "All API endpoints require bearer-token authentication."
            )
        import uvicorn

        from obsidian_ai_hub.web import app as web_app

        log_config = web_app.build_uvicorn_log_config()
        if args.debug:
            _os.environ["OBSIDIAN_AI_HUB_HOST"] = host
            _os.environ["OBSIDIAN_AI_HUB_PORT"] = str(port)
            _os.environ.setdefault("OBSIDIAN_AI_HUB_API_TOKEN", token)
            uvicorn.run(
                "obsidian_ai_hub.web.app:create_app",
                host=host,
                port=port,
                log_level="debug",
                log_config=log_config,
                reload=True,
                factory=True,
            )
        else:
            web_app.HOST = host
            web_app.PORT = port
            web_app.TOKEN = token
            uvicorn.run(
                web_app.create_app(host=host, port=port, token=token),
                host=host,
                port=port,
                log_level="info",
                log_config=log_config,
            )
        ran = True
    if args.hitl_dispatch:
        from obsidian_ai_hub.hitl.dispatcher import dispatch_runs

        run_and_log(dispatch_runs, "hitl_dispatch", {})
        ran = True
    if getattr(args, "hitl_worker", False):
        from obsidian_ai_hub.hitl.worker import run_hitl_worker_cli

        exit_code = run_hitl_worker_cli()
        sys.exit(exit_code)
    if getattr(args, "memory_maintain", False):
        from obsidian_ai_hub.memory.maintenance import run_maintenance_cli

        run_and_log(run_maintenance_cli, "memory_maintain", {})
        ran = True
    if getattr(args, "system_maintenance", False):
        from obsidian_ai_hub.system_maintenance.cli import run_system_maintenance_cli

        run_and_log(run_system_maintenance_cli, "system_maintenance", {})
        ran = True
    if getattr(args, "cleanup_line_webhooks", False):
        from obsidian_ai_hub.line_webhook.store import cleanup_old_events

        run_and_log(lambda: cleanup_old_events(days=30), "cleanup_line_webhooks", {})
        ran = True
    if getattr(args, "cleanup_execution_logs", False):
        from obsidian_ai_hub.utils import execution_logger

        run_and_log(
            lambda: execution_logger.cleanup_old_logs_now(days=30),
            "cleanup_execution_logs",
            {},
        )
        ran = True
    if getattr(args, "import_apple_health", False):
        from pathlib import Path as _Path

        from obsidian_ai_hub.healthcare.importer import import_export
        from obsidian_ai_hub.utils import config as _hc_config

        export_dir = _Path(args.healthcare_export_dir).expanduser() if args.healthcare_export_dir else _Path(_hc_config.HEALTHCARE_EXPORT_DIR)
        batch_size = args.healthcare_batch_size if args.healthcare_batch_size is not None else 5000
        dry_run = bool(args.healthcare_dry_run)

        def _healthcare_main():
            return import_export(export_dir, batch_size=batch_size, dry_run=dry_run)

        run_and_log(
            _healthcare_main,
            "import_apple_health",
            {"export_dir": str(export_dir), "batch_size": batch_size, "dry_run": dry_run},
        )
        ran = True
    if getattr(args, "health_summaries", False):
        from obsidian_ai_hub.healthcare import summaries as _health_summaries

        def _health_summaries_main():
            prepared = _health_summaries.ensure_summaries(
                lookback_months=health_summaries_lookback,
                force=bool(args.health_summaries_force),
                dry_run=bool(args.health_summaries_dry_run),
            )
            if args.health_summaries_dry_run:
                import json

                for item in prepared:
                    print(
                        json.dumps(
                            {
                                "period_type": item["period_type"],
                                "period_key": item["period_key"],
                                "input": item["input"],
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                    )
            return prepared

        run_and_log(
            _health_summaries_main,
            "health_summaries",
            {
                "from": args.health_summaries_from,
                "force": bool(args.health_summaries_force),
                "dry_run": bool(args.health_summaries_dry_run),
            },
        )
        ran = True
    if getattr(args, "gmail_authorize", False):
        from obsidian_ai_hub.gmail.auth import GmailAuthError, authorize_interactive

        try:
            res = authorize_interactive()
            print("Authorized Gmail account:", res["email_address"])
            print("Token saved to:", res["token_path"])
            print("Requested scopes:", ", ".join(res["scopes"]))
        except GmailAuthError as exc:
            print(f"Error authorizing Gmail: {exc}", file=sys.stderr)
            sys.exit(1)
        except Exception as exc:
            print(f"Unexpected error during Gmail authorization: {exc}", file=sys.stderr)
            sys.exit(1)
        ran = True
    if getattr(args, "agent_chat", False):
        from obsidian_ai_hub.agents.cli import main_agent_chat

        run_and_log(
            lambda: main_agent_chat(
                agent_id=args.agent_id,
                prompt=args.agent_prompt,
                resume_session=args.resume_session,
                output_format=args.agent_output,
            ),
            "agent_chat",
            {
                "agent_id": args.agent_id,
                "resume_session": args.resume_session,
                "output_format": args.agent_output,
            },
        )
        ran = True
    if getattr(args, "coding", False):
        # Combine positional prompt_args and non-TTY stdin per spec
        pos_text = " ".join(getattr(args, "prompt_args", []) or []).strip()
        stdin_text = ""
        if not sys.stdin.isatty():
            try:
                stdin_text = sys.stdin.read() or ""
            except Exception:
                stdin_text = ""
            if stdin_text.strip() == "":
                stdin_text = ""
            else:
                stdin_text = stdin_text.strip()
        if pos_text and stdin_text:
            prompt = pos_text + "\n\n" + stdin_text
        elif pos_text:
            prompt = pos_text
        elif stdin_text:
            prompt = stdin_text
        else:
            prompt = ""
        if not prompt.strip():
            _usage_error("coding run のプロンプトが空です。位置引数か stdin で指定してください")
        # Coding has its own execution_logger handling and stdout/stderr contract,
        # so do not use run_and_log (which prints [START]/[END] to stdout).
        from obsidian_ai_hub.coding.cli import main_coding

        main_coding(
            project_id=getattr(args, "project_id", None),
            resume_session=getattr(args, "resume_session", None),
            prompt=prompt,
            json_output=bool(getattr(args, "json", False)),
        )
        ran = True
    if getattr(args, "task_agent", None) is not None:
        import os as _os

        from obsidian_ai_hub.tasks.intake import main_task_agent

        host = args.serve_host or _os.getenv("OBSIDIAN_AI_HUB_HOST", "127.0.0.1")
        port = args.serve_port or int(_os.getenv("OBSIDIAN_AI_HUB_PORT", "8765"))
        run_and_log(
            lambda: main_task_agent(
                args.task_agent,
                host=host,
                port=port,
            ),
            "task_agent",
            {"prompt_length": len(args.task_agent)},
        )
        ran = True
    if getattr(args, "workflow_import", None) is not None:
        ran = True
        from obsidian_ai_hub.workflow.cli import import_package

        sys.exit(import_package(args.workflow_import))
    if getattr(args, "workflow_validate", None) is not None:
        ran = True
        from obsidian_ai_hub.workflow.cli import validate_revision

        sys.exit(validate_revision(args.workflow_validate))
    if getattr(args, "workflow_publish", None) is not None:
        ran = True
        from obsidian_ai_hub.workflow.cli import publish_revision

        sys.exit(publish_revision(args.workflow_publish))
    if getattr(args, "workflow_run", None) is not None:
        ran = True
        from obsidian_ai_hub.workflow.cli import parse_inputs, run_revision

        try:
            workflow_inputs = parse_inputs(args.workflow_inputs)
        except ValueError as exc:
            _usage_error(str(exc))
        sys.exit(
            run_revision(
                args.workflow_run,
                workflow_inputs,
                approve=args.workflow_approve,
                wait=args.workflow_wait,
                execute=args.workflow_execute,
                timeout=(
                    args.workflow_timeout
                    if args.workflow_timeout is not None
                    else 1800.0
                ),
            )
        )
    if getattr(args, "agent_create", None) is not None:
        ran = True
        from obsidian_ai_hub.agents.cli import main_agent_create

        sys.exit(main_agent_create(args.agent_create))
    if getattr(args, "vault_write", None) is not None:
        ran = True
        from obsidian_ai_hub.vault_ops import main_vault_write

        vault_target = args.vault[0] if args.vault else None
        sys.exit(
            main_vault_write(
                args.vault_write,
                args.vault_content,
                overwrite=args.vault_overwrite,
                vault_id=vault_target,
            )
        )
    if not ran:
        _usage_error("no operation selected")


def main(argv=None) -> int | None:
    """Run the CLI (subcommands only)."""
    from obsidian_ai_hub.cli import main as cli_main

    return cli_main(argv)


if __name__ == "__main__":
    main()
