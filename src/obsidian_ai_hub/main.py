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
from obsidian_ai_hub.cli.args import validate_date, validate_month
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


def build_parser() -> argparse.ArgumentParser:
    """Build the legacy flat-flag parser.

    Kept as the single definition of every flag: subcommands
    (``obsidian_ai_hub.cli``) reuse it to seed a full default namespace and
    then dispatch through the same code path.
    """
    parser = argparse.ArgumentParser(description="Obsidian Daily Merge Tool")
    parser.add_argument(
        "--merge-inbox",
        action="store_true",
        help="Obsidian の Inbox を DailyNote にマージ",
    )
    parser.add_argument(
        "--make-target",
        action="store_true",
        help="過去のDailyNoteから今日の目標を作成し書き込み",
    )
    parser.add_argument(
        "--write-today-schedule",
        action="store_true",
        help="Apple Calendar/Reminders から取得した予定・タスクを今日のノートに書き込む",
    )
    parser.add_argument(
        "--summerize-week", action="store_true", help="週次レビューを生成"
    )
    parser.add_argument(
        "--review-draft",
        action="store_true",
        help="空の result:: を持つ週次ノートにレビュー下書きを保存し、週次チェックインをHITLに登録",
    )

    parser.add_argument(
        "--week-date",
        type=validate_date,
        help="--summerize-week で対象とする週の日付 (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--review-week-date",
        type=validate_date,
        help="--review-draft で対象とする週の日付 (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--summerize-month", action="store_true", help="月次レビューを生成"
    )
    parser.add_argument(
        "--summerize-day", action="store_true", help="日次レビューを生成"
    )
    parser.add_argument(
        "--day-date",
        type=validate_date,
        help="--summerize-day で指定する対象日 (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--backup",
        action="store_true",
        help="指定されたフォルダをバックアップ（rsync）",
    )
    parser.add_argument(
        "--notify-today-schedule", action="store_true", help="今日の予定をLINEに通知"
    )
    parser.add_argument(
        "--sync-knowledge",
        action="store_true",
        help="Obsidian VaultをOpen Web UIの知識ベースと同期",
    )
    parser.add_argument(
        "--sync-vault",
        action="store_true",
        help="Obsidian Vaultをmd-hybrid-searchのインデックスと同期",
    )
    parser.add_argument(
        "--sync-people",
        action="store_true",
        help="人物ノート（aliases）に基づいて未解決の人物候補を既知人物へ統合",
    )
    parser.add_argument(
        "--rebuild-vault",
        action="store_true",
        help="Obsidian Vaultのmd-hybrid-searchインデックスを再構築",
    )
    parser.add_argument(
        "--rebuild-retrieval-index",
        action="store_true",
        help="長期記憶のRetrieval検索インデックスを再構築（初回・埋め込みモデル変更後）",
    )
    parser.add_argument(
        "--research-agent",
        action="store_true",
        help="リサーチ候補テーマリストの未調査テーマを調査して保存",
    )
    parser.add_argument(
        "--add-research-theme",
        action="store_true",
        help="リサーチ候補テーマリストにテーマを追記して即時調査し、成功時に Vault へ保存・承認",
    )
    parser.add_argument(
        "--suggest-research-theme",
        action="store_true",
        help="Task Agentに最適リサーチテーマの選定・HITL候補登録タスクを投入",
    )
    parser.add_argument(
        "--generate-planner-proposals",
        action="store_true",
        help="AIプランナー提案を生成して planner_proposals に保存",
    )
    parser.add_argument(
        "--materialize-planner-recurring",
        action="store_true",
        help="終了済みの定期予定を時間ログへ自動記録（通常は job_runner が実行）",
    )
    parser.add_argument(
        "--planner-dry-run",
        action="store_true",
        help="AIプランナー提案を生成して検証結果だけ表示（保存・通知しない）",
    )
    parser.add_argument(
        "--screenshot",
        action="store_true",
        help="macOSのスクリーンショットを撮影してInboxに保存",
    )
    parser.add_argument(
        "--scan-line-inbox",
        action="store_true",
        help="LINE の前面ウィンドウをスキャンして未読候補を抽出",
    )
    parser.add_argument(
        "--log-activity",
        action="store_true",
        help="アクティビティログを記録（ウィンドウ情報、スクリーンショット、OCR、要約）",
    )
    parser.add_argument(
        "--vault-search", action="store_true", help="Obsidian Vault を検索"
    )
    parser.add_argument("--query", type=str, help="--vault-search で使用する検索クエリ")
    parser.add_argument(
        "--k",
        type=int,
        default=10,
        help="--vault-search の検索結果件数 (デフォルト: 10)",
    )
    parser.add_argument(
        "--search-mode",
        choices=("similarity", "keyword", "hybrid"),
        default="hybrid",
        help="--vault-search の検索モード (デフォルト: hybrid)",
    )
    parser.add_argument("--json", action="store_true", help="結果を JSON 形式で出力")
    parser.add_argument(
        "--display",
        type=int,
        default=1,
        help="--screenshot で使用するディスプレイ番号（デフォルト: 1）",
    )
    parser.add_argument(
        "--theme",
        type=str,
        help="--research-agent で即時調査するテーマ名、または --add-research-theme に付けるテーマ名",
    )
    parser.add_argument(
        "--direction", type=str, help="--add-research-theme に付ける調査方向（任意）"
    )
    parser.add_argument(
        "--context",
        type=str,
        help="--research-agent に渡す補足文脈。自分の前提知識や調べたい理由を入れる",
    )
    parser.add_argument(
        "--output-style",
        choices=("short", "medium", "long"),
        help="--research-agent の出力長を切り替える",
    )
    parser.add_argument(
        "--research-mode",
        choices=("auto", "internal", "web", "deep", "project"),
        default=None,
        help="--research-agent の調査モード（既定: auto）。project は --project-id 必須",
    )

    parser.add_argument(
        "--month",
        type=validate_month,
        help="--summerize-month で指定する対象月 (YYYY-MM)",
    )
    # Memory commands
    parser.add_argument(
        "--memory-extract", action="store_true", help="対象週のデイリーノートと人物メモ、Webチャット会話から長期記憶候補を抽出"
    )
    parser.add_argument(
        "--memory-interview", action="store_true", help="対象週のデイリーノートからインタビュー質問を生成しHITLへ登録"
    )
    parser.add_argument(
        "--memory-interview-week",
        type=validate_date,
        help="--memory-interview の対象週に含まれる日付 (YYYY-MM-DD)。省略時は直近の完了週",
    )
    parser.add_argument(
        "--week",
        type=validate_date,
        help="--memory-extract の対象週に含まれる日付 (YYYY-MM-DD)。省略時は直近の完了週",
    )
    parser.add_argument(
        "--memory-review", action="store_true", help="長期記憶候補をレビュー"
    )
    parser.add_argument("--id", type=str, help="レビュー対象の記憶ID (e.g. mem_...)")
    parser.add_argument("--approve", action="store_true", help="記憶候補を承認")
    parser.add_argument("--reject", action="store_true", help="記憶候補を却下")
    parser.add_argument("--edit", action="store_true", help="記憶候補を編集して承認")
    parser.add_argument("--content", type=str, help="編集時の新しい記憶の本文")
    parser.add_argument(
        "--memory-delete",
        action="store_true",
        help="長期記憶をデータベースから完全に削除",
    )
    parser.add_argument(
        "--yes", action="store_true", help="--memory-delete の確認プロンプトをスキップ"
    )
    parser.add_argument(
        "--memory-compile",
        action="store_true",
        help="長期記憶コンテキストをコンパイル（診断用）",
    )
    parser.add_argument(
        "--render-copilot-profile",
        action="store_true",
        help="承認済み長期記憶からCopilot説明書（7ファイル）を生成・更新",
    )
    parser.add_argument(
        "--for",
        dest="for_purpose",
        type=str,
        help="長期記憶コンパイルの目的 (e.g. make-target)",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Memory Review Web UI (FastAPI + React) を起動",
    )
    parser.add_argument(
        "--serve-host",
        type=str,
        default=None,
        help="Web UI のバインドアドレス (既定: 127.0.0.1; 非ループバック時は OBSIDIAN_AI_HUB_API_TOKEN 必須)",
    )
    parser.add_argument(
        "--serve-port",
        type=int,
        default=None,
        help="Web UI の待ち受けポート (既定: 8765)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="開発用デバッグモード。--serve と併用時は自動リロード + 詳細ログ",
    )
    parser.add_argument(
        "--hitl-dispatch",
        action="store_true",
        help="Atomically claim and execute eligible HITL runs",
    )
    parser.add_argument(
        "--hitl-worker",
        action="store_true",
        help="Run resident HITL worker loop with heartbeat renewal and graceful draining",
    )
    parser.add_argument(
        "--memory-maintain",
        action="store_true",
        help="手動で承認済み長期記憶の保守・診断メンテナンスを実行",
    )
    parser.add_argument(
        "--system-maintenance",
        dest="system_maintenance",
        action="store_true",
        help="CLI実行ログとLLMコール履歴から失敗を診断し、改善提案をHITLに登録",
    )
    parser.add_argument(
        "--cleanup-line-webhooks",
        action="store_true",
        help="30日経過したLINE Webhook受信記録をクリーンアップ",
    )
    parser.add_argument(
        "--cleanup-execution-logs",
        action="store_true",
        help="30日経過した実行ログ（command_runs / llm_call_logs）と、前日以前に作成され、メッセージがない「新しい会話」のWeb chatセッション、最終更新から24時間経過した一時会話セッションをクリーンアップ",
    )
    parser.add_argument(
        "--import-apple-health",
        action="store_true",
        help="Apple Health exportをhealthcare.sqlite3にインポート（分離DB・全種raw・ECGファイル参照）",
    )
    parser.add_argument(
        "--health-summaries",
        action="store_true",
        help="ヘルスケアの期間要約（暦月・四半期・年）のうち未生成のものを作成",
    )
    parser.add_argument(
        "--health-summaries-from",
        help="遡及開始月を YYYY-MM で指定（既定: config の summary_lookback_months）",
    )
    # AI Agent Chat command
    parser.add_argument(
        "--gmail-authorize",
        action="store_true",
        help="Gmail OAuth 認証を行いローカルにトークンを保存（単独実行専用）",
    )
    parser.add_argument(
        "--agent-chat",
        action="store_true",
        help="AI エージェントへ1ターンメッセージを送信し会話・実行記録を永続化",
    )
    parser.add_argument(
        "--agent-id",
        type=str,
        help="--agent-chat で使用する対象エージェントID (必須)",
    )
    parser.add_argument(
        "--agent-prompt",
        type=str,
        help="--agent-chat で送信するメッセージ本文。未指定時は標準入力全文を使用",
    )
    parser.add_argument(
        "--resume-session",
        type=str,
        help="--agent-chat / --coding で再開する既存セッションID (任意)",
    )
    parser.add_argument(
        "--agent-output",
        choices=("text", "json"),
        default="text",
        help="--agent-chat の出力形式 (既定: text)",
    )
    parser.add_argument(
        "--healthcare-export-dir",
        type=str,
        default=None,
        help="--import-apple-healthで使用するexportディレクトリ（既定: config healthcare.export_dir）",
    )
    parser.add_argument(
        "--healthcare-batch-size",
        type=int,
        default=None,
        help="--import-apple-healthのコミットバッチ件数（既定: 5000）",
    )
    parser.add_argument(
        "--healthcare-dry-run",
        action="store_true",
        help="--import-apple-healthでDB書き込みせず件数カウントのみ",
    )
    parser.add_argument(
        "--health-summaries-dry-run",
        action="store_true",
        help="--health-summariesでLLMを呼ばず入力だけ表示",
    )
    parser.add_argument(
        "--health-summaries-force",
        action="store_true",
        help="--health-summariesで既存の要約も再生成",
    )
    parser.add_argument(
        "--coding",
        action="store_true",
        help="Coding Orchestratorを単発CLIで実行（新規は --project-id 必須、再開は --resume-session）",
    )
    parser.add_argument(
        "--task-agent",
        type=str,
        default=None,
        help="Task Agentへ自由文の依頼を投入し、Task ID・状態・詳細URLを即時表示して終了",
    )
    parser.add_argument(
        "--project-id",
        type=int,
        dest="project_id",
        default=None,
        help="--coding 新規セッション、または --research-agent --research-mode project で使用するプロジェクトID",
    )
    parser.add_argument(
        "--workflow-import",
        dest="workflow_import",
        type=str,
        help="Workflow 定義 package (JSON/YAML) を新規 Workflow + draft として取り込み、結果 JSON を表示",
    )
    parser.add_argument(
        "--workflow-validate",
        dest="workflow_validate",
        type=str,
        help="Revision の静的検証を実行し、errors / warnings を JSON で表示",
    )
    parser.add_argument(
        "--workflow-publish",
        dest="workflow_publish",
        type=str,
        help="検証済み draft Revision を公開",
    )
    parser.add_argument(
        "--workflow-run",
        dest="workflow_run",
        type=str,
        help="published Revision から Run を作成し、結果 JSON を表示",
    )
    parser.add_argument(
        "--workflow-input",
        dest="workflow_inputs",
        action="append",
        default=None,
        help="--workflow-run の入力 NAME=VALUE（複数可。値は JSON として解釈）",
    )
    parser.add_argument(
        "--workflow-approve",
        dest="workflow_approve",
        action="store_true",
        help="--workflow-run 直後に承認して queued にする",
    )
    parser.add_argument(
        "--workflow-wait",
        dest="workflow_wait",
        action="store_true",
        help="--workflow-run が終端または人間待ちになるまでポーリングする",
    )
    parser.add_argument(
        "--workflow-execute",
        dest="workflow_execute",
        action="store_true",
        help="--workflow-run の Run をこのプロセスで実行する（隔離環境向け）",
    )
    parser.add_argument(
        "--workflow-timeout",
        dest="workflow_timeout",
        type=float,
        default=None,
        help="--workflow-wait の最大待機秒 (既定: 1800)",
    )
    parser.add_argument(
        "--agent-create",
        dest="agent_create",
        type=str,
        help="Agent を JSON ファイルから作成し、結果 JSON を表示",
    )
    parser.add_argument(
        "--vault-write",
        dest="vault_write",
        type=str,
        help="Vault 内の Markdown 相対パスへ書き込む",
    )
    parser.add_argument(
        "--vault-content",
        dest="vault_content",
        type=str,
        default=None,
        help="--vault-write の内容ファイル ('-' または未指定で stdin)",
    )
    parser.add_argument(
        "--vault-overwrite",
        dest="vault_overwrite",
        action="store_true",
        help="--vault-write で既存ファイルを上書きする",
    )
    parser.add_argument(
        "--vault",
        dest="vault",
        action="append",
        default=None,
        help="対象 Vault ID（反復可）。--sync-vault / --rebuild-vault / "
        "--vault-search で使用。未指定なら全 Vault（ID 順）。",
    )
    parser.add_argument(
        "prompt_args",
        nargs="*",
        help="プロンプト本文（複数可、 --coding で使用。空白で結合、stdin併用時は \\n\\nで連結）",
    )
    return parser


def dispatch(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Validate and execute one operation from a fully populated namespace."""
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

    if getattr(args, "gmail_authorize", False):
        other_action_flags = [
            args.merge_inbox,
            args.make_target,
            args.write_today_schedule,
            args.summerize_week,
            args.review_draft,
            args.summerize_month,
            args.summerize_day,
            args.backup,
            args.notify_today_schedule,
            args.sync_knowledge,
            args.sync_vault,
            args.sync_people,
            args.rebuild_vault,
            args.research_agent,
            args.add_research_theme,
            args.suggest_research_theme,
            args.generate_planner_proposals,
            getattr(args, "planner_dry_run", False),
            getattr(args, "materialize_planner_recurring", False),
            args.screenshot,
            args.scan_line_inbox,
            args.log_activity,
            args.vault_search,
            args.memory_extract,
            args.memory_interview,
            args.memory_review,
            args.memory_delete,
            args.memory_compile,
            getattr(args, "render_copilot_profile", False),
            args.serve,
            args.hitl_dispatch,
            getattr(args, "hitl_worker", False),
            getattr(args, "memory_maintain", False),
            getattr(args, "system_maintenance", False),
            getattr(args, "cleanup_line_webhooks", False),
            getattr(args, "cleanup_execution_logs", False),
            getattr(args, "import_apple_health", False),
            getattr(args, "workflow_import", None) is not None,
            getattr(args, "workflow_validate", None) is not None,
            getattr(args, "workflow_publish", None) is not None,
            getattr(args, "workflow_run", None) is not None,
            getattr(args, "agent_create", None) is not None,
            getattr(args, "vault_write", None) is not None,
            getattr(args, "agent_chat", False),
            getattr(args, "coding", False),
            getattr(args, "task_agent", None) is not None,
        ]
        if any(other_action_flags) or getattr(args, "prompt_args", None):
            parser.error("--gmail-authorize cannot be combined with other execution flags or positional prompts")

    if getattr(args, "agent_chat", False):
        if not args.agent_id:
            parser.error("--agent-chat requires --agent-id AGENT_ID")

        other_action_flags = [
            getattr(args, "gmail_authorize", False),
            args.merge_inbox,
            args.make_target,
            args.write_today_schedule,
            args.summerize_week,
            args.review_draft,
            args.summerize_month,
            args.summerize_day,
            args.backup,
            args.notify_today_schedule,
            args.sync_knowledge,
            args.sync_vault,
            args.sync_people,
            args.rebuild_vault,
            args.research_agent,
            args.add_research_theme,
            args.suggest_research_theme,
            args.generate_planner_proposals,
            getattr(args, "planner_dry_run", False),
            getattr(args, "materialize_planner_recurring", False),
            args.screenshot,
            args.scan_line_inbox,
            args.log_activity,
            args.vault_search,
            args.memory_extract,
            args.memory_interview,
            args.memory_review,
            args.memory_delete,
            args.memory_compile,
            getattr(args, "render_copilot_profile", False),
            args.serve,
            args.hitl_dispatch,
            getattr(args, "hitl_worker", False),
            getattr(args, "memory_maintain", False),
            getattr(args, "system_maintenance", False),
            getattr(args, "cleanup_line_webhooks", False),
            getattr(args, "cleanup_execution_logs", False),
            getattr(args, "import_apple_health", False),
            getattr(args, "workflow_import", None) is not None,
            getattr(args, "workflow_validate", None) is not None,
            getattr(args, "workflow_publish", None) is not None,
            getattr(args, "workflow_run", None) is not None,
            getattr(args, "agent_create", None) is not None,
            getattr(args, "vault_write", None) is not None,
        ]
        if any(other_action_flags):
            parser.error("--agent-chat cannot be combined with other execution flags")

    if getattr(args, "task_agent", None) is not None:
        if not args.task_agent.strip():
            parser.error("--task-agent requires non-blank TEXT")

        other_action_flags = [
            args.merge_inbox,
            args.make_target,
            args.write_today_schedule,
            args.summerize_week,
            args.review_draft,
            args.summerize_month,
            args.summerize_day,
            args.backup,
            args.notify_today_schedule,
            args.sync_knowledge,
            args.sync_vault,
            args.sync_people,
            args.rebuild_vault,
            args.research_agent,
            args.add_research_theme,
            args.suggest_research_theme,
            args.generate_planner_proposals,
            getattr(args, "planner_dry_run", False),
            getattr(args, "materialize_planner_recurring", False),
            args.screenshot,
            args.scan_line_inbox,
            args.log_activity,
            args.vault_search,
            args.memory_extract,
            args.memory_interview,
            args.memory_review,
            args.memory_delete,
            args.memory_compile,
            getattr(args, "render_copilot_profile", False),
            args.serve,
            args.hitl_dispatch,
            getattr(args, "hitl_worker", False),
            getattr(args, "memory_maintain", False),
            getattr(args, "system_maintenance", False),
            getattr(args, "cleanup_line_webhooks", False),
            getattr(args, "cleanup_execution_logs", False),
            getattr(args, "import_apple_health", False),
            getattr(args, "workflow_import", None) is not None,
            getattr(args, "workflow_validate", None) is not None,
            getattr(args, "workflow_publish", None) is not None,
            getattr(args, "workflow_run", None) is not None,
            getattr(args, "agent_create", None) is not None,
            getattr(args, "vault_write", None) is not None,
            getattr(args, "agent_chat", False),
            getattr(args, "coding", False),
        ]
        if any(other_action_flags):
            parser.error("--task-agent cannot be combined with other execution flags")

    if args.research_agent and args.add_research_theme:
        parser.error("--research-agent and --add-research-theme cannot be combined")
    if args.suggest_research_theme and (args.research_agent or args.add_research_theme):
        parser.error(
            "--suggest-research-theme cannot be combined with other research modes"
        )
    if args.theme and not (args.research_agent or args.add_research_theme):
        parser.error("--theme requires --research-agent or --add-research-theme")
    if args.context and not args.research_agent:
        parser.error("--context requires --research-agent")
    if args.output_style and not args.research_agent:
        parser.error("--output-style requires --research-agent")
    if args.research_mode and not args.research_agent:
        parser.error("--research-mode requires --research-agent")
    if args.project_id is not None and not (args.coding or args.research_agent):
        parser.error("--project-id requires --coding or --research-agent")
    if args.research_agent and not args.theme:
        parser.error(
            "--research-agent requires --theme (queue mode removed; use --suggest-research-theme instead)"
        )
    if args.vault_search and not args.query:
        parser.error("--vault-search requires --query")
    if args.query and not args.vault_search:
        parser.error("--query requires --vault-search")

    # Memory validations
    if args.week and not args.memory_extract:
        parser.error("--week requires --memory-extract")
    if args.memory_interview_week and not args.memory_interview:
        parser.error("--memory-interview-week requires --memory-interview")
    if args.memory_review:
        if not args.id:
            parser.error("--memory-review requires --id ID")
        actions_count = sum([args.approve, args.reject, args.edit])
        if actions_count != 1:
            parser.error(
                "--memory-review requires exactly one action: --approve, --reject, or --edit"
            )
        if args.edit and not args.content:
            parser.error("--edit action requires --content")
    if args.memory_delete:
        if not args.id:
            parser.error("--memory-delete requires --id ID")
        if args.memory_review:
            parser.error("--memory-delete cannot be combined with --memory-review")
    if args.memory_compile and not args.for_purpose:
        parser.error("--memory-compile requires --for PURPOSE")
    if args.for_purpose and not args.memory_compile:
        parser.error("--for requires --memory-compile")
    if (args.healthcare_export_dir or args.healthcare_batch_size is not None or args.healthcare_dry_run) and not args.import_apple_health:
        parser.error("--healthcare-* requires --import-apple-health")
    if args.healthcare_batch_size is not None and args.healthcare_batch_size <= 0:
        parser.error("--healthcare-batch-size must be a positive integer")
    if (
        args.health_summaries_from is not None
        or args.health_summaries_dry_run
        or args.health_summaries_force
    ) and not args.health_summaries:
        parser.error("--health-summaries-* requires --health-summaries")

    health_summaries_lookback = None
    if args.health_summaries_from is not None:
        try:
            _from_year, _from_month = args.health_summaries_from.split("-")
            if len(_from_year) != 4 or len(_from_month) != 2:
                raise ValueError(args.health_summaries_from)
            _from_first = date(int(_from_year), int(_from_month), 1)
        except ValueError:
            parser.error("--health-summaries-from must be YYYY-MM")
        _this_month = date.today().replace(day=1)
        health_summaries_lookback = (
            (_this_month.year - _from_first.year) * 12
            + (_this_month.month - _from_first.month)
        )
        if health_summaries_lookback <= 0:
            parser.error("--health-summaries-from must be before this month")

    if getattr(args, "coding", False):
        if getattr(args, "resume_session", None) and getattr(args, "project_id", None) is not None:
            parser.error("--project-id と --resume-session は併用できません")
        if not getattr(args, "resume_session", None) and getattr(args, "project_id", None) is None:
            parser.error("--coding では新規セッション時に --project-id が必要です")

    if getattr(args, "prompt_args", None) and not getattr(args, "coding", False):
        parser.error(f"unexpected positional arguments: {' '.join(args.prompt_args)}")

    workflow_ops = [
        args.workflow_import,
        args.workflow_validate,
        args.workflow_publish,
        args.workflow_run,
    ]
    specified_ops = [op for op in workflow_ops if op is not None]
    if any(not op.strip() for op in specified_ops):
        parser.error(
            "--workflow-import/validate/publish/run には空でない値が必要です"
        )
    if len(specified_ops) > 1:
        parser.error(
            "--workflow-import/validate/publish/run は同時に指定できません"
        )
    has_workflow_op = bool(specified_ops)
    if (
        args.workflow_inputs
        or args.workflow_approve
        or args.workflow_wait
        or args.workflow_execute
    ) and args.workflow_run is None:
        parser.error(
            "--workflow-input / --workflow-approve / --workflow-wait / "
            "--workflow-execute requires --workflow-run"
        )
    if args.workflow_timeout is not None and not args.workflow_wait:
        parser.error("--workflow-timeout requires --workflow-wait")
    if (args.vault_content is not None or args.vault_overwrite) and args.vault_write is None:
        parser.error("--vault-content / --vault-overwrite requires --vault-write")
    if args.vault_write is not None and not args.vault_write.strip():
        parser.error("--vault-write には空でない相対パスが必要です")
    if args.vault_write is not None and has_workflow_op:
        parser.error("--vault-write は --workflow-* と併用できません")
    if args.vault_write is not None and args.vault is not None and len(args.vault) > 1:
        parser.error("--vault-write には --vault を最大1件までしか指定できません")
    if args.agent_create is not None and not args.agent_create.strip():
        parser.error("--agent-create には空でないパスが必要です")
    if args.agent_create is not None and (
        has_workflow_op or args.vault_write is not None
    ):
        parser.error("--agent-create は他の操作フラグと併用できません")

    if (
        args.research_agent
        and args.research_mode == "project"
        and args.project_id is None
    ):
        parser.error(
            "--research-agent --research-mode project では --project-id が必要です"
        )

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
        from obsidian_ai_hub import logging_activity

        run_and_log(logging_activity.main, "log_activity", {})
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
            parser.error("--coding プロンプトが空です。位置引数またはstdinでプロンプトを指定してください")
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
        from obsidian_ai_hub.workflow.cli import import_package

        sys.exit(import_package(args.workflow_import))
    if getattr(args, "workflow_validate", None) is not None:
        from obsidian_ai_hub.workflow.cli import validate_revision

        sys.exit(validate_revision(args.workflow_validate))
    if getattr(args, "workflow_publish", None) is not None:
        from obsidian_ai_hub.workflow.cli import publish_revision

        sys.exit(publish_revision(args.workflow_publish))
    if getattr(args, "workflow_run", None) is not None:
        from obsidian_ai_hub.workflow.cli import parse_inputs, run_revision

        try:
            workflow_inputs = parse_inputs(args.workflow_inputs)
        except ValueError as exc:
            parser.error(str(exc))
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
        from obsidian_ai_hub.agents.cli import main_agent_create

        sys.exit(main_agent_create(args.agent_create))
    if getattr(args, "vault_write", None) is not None:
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
        parser.print_help()


def main(argv=None) -> None:
    """Run the legacy flat-flag CLI.

    ``argv`` defaults to ``sys.argv[1:]`` so existing callers and tests keep
    working unchanged.
    """
    register_hitl_handlers()
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch(parser, args)


if __name__ == "__main__":
    main()
