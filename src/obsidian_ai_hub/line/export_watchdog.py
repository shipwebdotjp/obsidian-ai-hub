"""LINE エクスポート（linebridge daily）の失敗監視。

linebridge が書く `data/last_run.json` と `data/last_invocation.json` を読み、
「再実行で直る失敗」は通知せず、「再実行しても直らない／対処が必要な失敗」だけを
obsidian-ai-hub の通知基盤で知らせる。

呼び出し例:
    uv run -m obsidian_ai_hub.line.export_watchdog
    uv run -m obsidian_ai_hub.line.export_watchdog --dry-run
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

STATUS_FILENAME = "last_run.json"
INVOCATION_FILENAME = "last_invocation.json"
STATE_FILENAME = "line_export_watchdog_state.json"

MAX_SUCCESS_AGE = timedelta(hours=48)
RUNNING_TIMEOUT = timedelta(hours=3)
# スリープや長時間ジョブでリトライが遅れることがあるため、2時間ではなく6時間待つ。
RETRY_GRACE = timedelta(hours=6)
DEDUPE_WINDOW = timedelta(hours=24)


@dataclass(frozen=True)
class Decision:
    kind: str
    title: str
    body: str
    category: str
    key: str


def _load_json(path: Path) -> Optional[dict[str, Any]]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception as exc:
        logger.info(
            "line export watchdog: cannot read %s (%s)", path, type(exc).__name__
        )
        return None
    return value if isinstance(value, dict) else None


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _parse_time(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()[:80]


def _same_run(run: Optional[dict], inv: Optional[dict]) -> bool:
    if not run or not inv:
        return False
    run_id = run.get("run_id")
    inv_id = inv.get("run_id")
    if run_id and inv_id:
        return str(run_id) == str(inv_id)
    run_finished = _parse_time(run.get("finished_at"))
    inv_finished = _parse_time(inv.get("finished_at"))
    if run_finished and inv_finished:
        return abs((inv_finished - run_finished).total_seconds()) < 300
    return False


def _latest_success(run: Optional[dict], state: dict[str, Any]) -> Optional[datetime]:
    candidates = []
    stored = _parse_time(state.get("last_success_at"))
    if stored:
        candidates.append(stored)
    if run and run.get("status") == "success":
        current = _parse_time(run.get("finished_at"))
        if current:
            candidates.append(current)
    return max(candidates) if candidates else None


def _slot_at(value: Any) -> str:
    started = _parse_time(value)
    if not started:
        return "直近"
    return started.astimezone().strftime("%H:%M")


def _version_note(run: Optional[dict], state: dict[str, Any]) -> str:
    if not run:
        return ""
    version = run.get("line_version")
    previous = state.get("last_success_line_version")
    if version and previous and version != previous:
        return f"（LINE {previous}→{version}）"
    if version:
        return f"（LINE {version}）"
    return ""


def _skip_note(run: Optional[dict]) -> str:
    """直近の実行が見送りなら、その理由を添える（在席・ロックなど）。"""
    if not run or run.get("status") != "skipped":
        return ""
    reason = " ".join(str(run.get("reason") or "").split())[:40]
    return f" / 直近は見送り（{reason}）" if reason else ""


def _short_reason(reason: Any) -> str:
    text = " ".join(str(reason or "").split())
    normalized = text.lower().replace("_", " ")
    if "timed out" in normalized or "timeout" in normalized:
        return "axhelper timeout" if "axhelper" in normalized else "timeout"
    if "自分の名前が未設定" in text:
        return "自分の名前が未設定"
    if "LINE.app" in text and "ありません" in text:
        return "LINE.app が見つかりません"
    if "ウィンドウを準備できませんでした" in text:
        return "LINEを起動できません"
    if "ウィンドウが見つかりません" in text or "line not running" in normalized:
        return "LINEが起動していません"
    if any(
        key in normalized
        for key in ("permission", "not permitted", "not trusted", "permission denied")
    ) or any(key in text for key in ("権限", "画面収録", "アクセシビリティ")):
        return "権限エラー"
    if "not found" in normalized or "見つかりません" in text:
        return "LINEのUIが見つかりません"
    if "database" in normalized or "db is locked" in normalized:
        return "DBエラー"
    return text[:50] or "原因不明"


def _summary(run: Optional[dict], failure: dict[str, Any]) -> str:
    failed = _as_int((run or {}).get("failed_rooms"))
    done = _as_int((run or {}).get("done_rooms"))
    details = (run or {}).get("failed_room_details") or []
    parts = []
    if failed:
        failed_text = f"失敗{failed}部屋"
        if failed == 1 and details and details[0].get("room"):
            failed_text += f"（{str(details[0]['room'])[:16]}）"
        parts.append(failed_text)
    if done:
        parts.append(f"完了{done}部屋")
    parts.append(_short_reason(failure.get("reason")))
    return " / ".join(parts)


def _current_failure(
    run: Optional[dict], inv: Optional[dict]
) -> Optional[dict[str, Any]]:
    inv_code: Optional[int] = None
    if inv:
        try:
            inv_code = int(inv.get("exit_code"))
        except (TypeError, ValueError):
            inv_code = None

    same = _same_run(run, inv)
    if inv and inv_code not in (0, None):
        if same and run and run.get("status") in ("failed", "partial"):
            return {
                "attempt": _as_int(run.get("attempt"), _as_int(inv.get("attempt"), 1)),
                "failure_class": run.get("failure_class") or "unknown",
                "started_at": _parse_time(run.get("started_at")),
                "finished_at": _parse_time(run.get("finished_at"))
                or _parse_time(inv.get("finished_at")),
                "reason": run.get("reason") or f"異常終了 (exit {inv_code})",
                "run": run,
            }
        return {
            "attempt": _as_int(inv.get("attempt"), 1),
            "failure_class": "unknown",
            "started_at": _parse_time(inv.get("started_at")),
            "finished_at": _parse_time(inv.get("finished_at")),
            "reason": f"異常終了 (exit {inv_code})",
            "run": None,
        }

    if run and run.get("status") in ("failed", "partial"):
        return {
            "attempt": _as_int(run.get("attempt"), 1),
            "failure_class": run.get("failure_class") or "unknown",
            "started_at": _parse_time(run.get("started_at")),
            "finished_at": _parse_time(run.get("finished_at")),
            "reason": run.get("reason") or "原因不明",
            "run": run,
        }
    return None


def _stale_decision(
    now: datetime,
    run: Optional[dict],
    state: dict[str, Any],
    max_success_age: timedelta,
) -> Optional[Decision]:
    hours = int(max_success_age.total_seconds() // 3600)
    last_success = _latest_success(run, state)
    if last_success is None:
        first_seen = _parse_time(state.get("first_seen_at"))
        if first_seen and now - first_seen > max_success_age:
            return Decision(
                kind="stale",
                title=f"【停止】LINEエクスポートが{hours}時間成功していません",
                body=f"成功した実行の記録がありません / {hours}時間以上経過しています",
                category="failure",
                key="stale:no-success",
            )
        return None

    if now - last_success > max_success_age:
        note = _version_note(run, state)
        skip = _skip_note(run)
        return Decision(
            kind="stale",
            title=f"【停止】LINEエクスポートが{hours}時間成功していません",
            body=(
                f"最終成功 {last_success.astimezone():%m/%d %H:%M} / "
                f"{hours}時間以上成功していません{skip}{note}"
            ),
            category="failure",
            key="stale:no-success",
        )
    return None


def evaluate(
    now: datetime,
    run: Optional[dict],
    inv: Optional[dict],
    state: dict[str, Any],
    *,
    max_success_age: timedelta = MAX_SUCCESS_AGE,
    running_timeout: timedelta = RUNNING_TIMEOUT,
    retry_grace: timedelta = RETRY_GRACE,
) -> Optional[Decision]:
    # Python が last_run を書いた直後、shell が last_invocation を書く前の
    # わずかな間に、前回の invocation を今回のものと誤認しないようにする。
    if run and inv:
        run_finished = _parse_time(run.get("finished_at"))
        inv_finished = _parse_time(inv.get("finished_at"))
        if run_finished and inv_finished and run_finished > inv_finished + timedelta(seconds=5):
            inv = None

    if run and run.get("status") == "running":
        started = _parse_time(run.get("started_at"))
        if started and now - started > running_timeout:
            return Decision(
                kind="stuck",
                title="【停止】LINEエクスポートが3時間以上実行中です",
                body=(
                    f"{started.astimezone():%m/%d %H:%M}開始 / "
                    f"終了していません{_version_note(run, state)}"
                ),
                category="failure",
                key=f"stuck:{_norm(run.get('run_id') or started.isoformat())}",
            )
        return None

    failure = _current_failure(run, inv)
    if failure:
        message_run = failure.get("run")
        slot = _slot_at(failure.get("started_at"))
        failure_class = failure.get("failure_class") or "unknown"
        reason = failure.get("reason") or "原因不明"
        summary = _summary(message_run, failure)
        note = _version_note(message_run, state)

        short_reason = _short_reason(reason)
        if failure_class == "action_required":
            return Decision(
                kind="action_required",
                title="【要対応】LINEエクスポートが止まっています",
                body=(
                    f"{slot}回 / {short_reason} / "
                    f"権限や設定を確認してください{note}"
                ),
                category="action_required",
                key=f"action_required:{_norm(short_reason)}",
            )

        if failure.get("attempt", 1) >= 2:
            return Decision(
                kind="retry_exhausted",
                title="【失敗】LINEエクスポートが再実行でも失敗しました",
                body=f"{slot}回を再実行しても失敗 / {summary}{note}",
                category="failure",
                key=f"retry_exhausted:{_norm(short_reason)}",
            )

        finished = failure.get("finished_at")
        if finished and now - finished < retry_grace:
            return None

        stale = _stale_decision(now, run, state, max_success_age)
        if stale is not None:
            return stale

        grace_hours = max(1, int(retry_grace.total_seconds() // 3600))
        return Decision(
            kind="retry_missing",
            title="【失敗】LINEエクスポートが失敗したままです",
            body=(
                f"{slot}回の失敗から{grace_hours}時間、"
                f"再実行されていません / {summary}{note}"
            ),
            category="failure",
            key=f"retry_missing:{_norm(short_reason)}",
        )

    return _stale_decision(now, run, state, max_success_age)


def update_success_state(run: Optional[dict], state: dict[str, Any]) -> None:
    """成功した実行を state に反映する。

    通知済みの後に成功した場合だけ重複抑制を解除する。古い success が
    残っているだけで毎回解除すると、26時間停止の通知が毎時飛んでしまう。
    """
    if not run or run.get("status") != "success":
        return

    finished = _parse_time(run.get("finished_at"))
    if finished:
        previous = _parse_time(state.get("last_success_at"))
        if previous is None or finished > previous:
            state["last_success_at"] = finished.isoformat()

    if run.get("line_version"):
        state["last_success_line_version"] = run.get("line_version")

    last_notified = _parse_time(state.get("last_notified_at"))
    if last_notified is None or (finished and finished > last_notified):
        state["last_notified_key"] = None
        state["last_notified_at"] = None


def should_notify(
    decision: Decision,
    state: dict[str, Any],
    now: datetime,
    *,
    force: bool = False,
) -> bool:
    if force:
        return True
    if decision.kind == "stale" and "last_stale_for" in state:
        # 同じ停滞（同じ最終成功）では一度だけ。他の種類の通知が割り込んでも
        # last_notified_key は上書きされるため、専用のマーカーで抑止する。
        if state.get("last_stale_for") == (state.get("last_success_at") or ""):
            return False
    last_key = state.get("last_notified_key")
    last_at = _parse_time(state.get("last_notified_at"))
    if last_key == decision.key and last_at and now - last_at < DEDUPE_WINDOW:
        return False
    return True


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LINE エクスポートの実行結果を監視して、対処が必要なときだけ通知する"
    )
    parser.add_argument(
        "--data-dir",
        help="linebridge の data ディレクトリ（既定: config の LINE_BRIDGE_DB_PATH の親）",
    )
    parser.add_argument("--status-path", help="last_run.json のパス")
    parser.add_argument("--invocation-path", help="last_invocation.json のパス")
    parser.add_argument("--state-path", help="監視状態 JSON のパス")
    parser.add_argument("--dry-run", action="store_true", help="判定だけ表示する")
    parser.add_argument("--force", action="store_true", help="重複抑制を無視して通知する")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)

    data_dir = Path(args.data_dir).expanduser() if args.data_dir else config.LINE_BRIDGE_DB_PATH.parent
    status_path = Path(args.status_path).expanduser() if args.status_path else data_dir / STATUS_FILENAME
    invocation_path = (
        Path(args.invocation_path).expanduser()
        if args.invocation_path
        else data_dir / INVOCATION_FILENAME
    )
    state_path = (
        Path(args.state_path).expanduser()
        if args.state_path
        else config.JOBS_DIR / STATE_FILENAME
    )

    now = datetime.now(timezone.utc)
    run = _load_json(status_path)
    inv = _load_json(invocation_path)
    state = _load_json(state_path) or {}
    if not state.get("first_seen_at"):
        state["first_seen_at"] = now.isoformat()

    update_success_state(run, state)

    decision = evaluate(now, run, inv, state)
    notify = bool(decision and should_notify(decision, state, now, force=args.force))

    if args.dry_run:
        payload = {
            "decision": None
            if decision is None
            else {
                "kind": decision.kind,
                "title": decision.title,
                "body": decision.body,
                "category": decision.category,
                "key": decision.key,
            },
            "notify": notify,
            "run": run,
            "invocation": inv,
            "state": state,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if decision is None:
        logger.info("line export watchdog: no action")
        _save_json(state_path, state)
        return 0

    logger.info("line export watchdog: %s", decision.kind)
    if not notify:
        logger.info(
            "line export watchdog: duplicate notification suppressed (%s)", decision.key
        )
        _save_json(state_path, state)
        return 0

    from obsidian_ai_hub.notifications import (
        NotificationEvent,
        publish_notification_result,
        sanitize_notification_body,
    )

    event = NotificationEvent(
        event_type="line_export",
        target_id="line_export",
        relative_link="/jobs",
        category=decision.category,  # type: ignore[arg-type]
        title=decision.title,
        body=sanitize_notification_body(decision.body),
    )
    result = publish_notification_result(event)

    # 受信箱に残っていればアラートとしては永続化されている。外部チャネルだけ
    # 失敗した場合に毎時リトライすると受信箱が重複するため、dedupe は記録する。
    # 受信箱の作成自体に失敗した場合だけ、次回リトライできるようマーカーを残さない。
    if result.inbox_created:
        state["last_notified_key"] = decision.key
        state["last_notified_at"] = now.isoformat()
        if decision.kind == "stale":
            # この停滞に対する通知済みマーカー。成功するまで変わらない。
            state["last_stale_for"] = state.get("last_success_at") or ""
    _save_json(state_path, state)

    if not result.delivered:
        logger.warning(
            "line export watchdog: external delivery failed (inbox_created=%s)",
            result.inbox_created,
        )
        if not result.inbox_created:
            return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
