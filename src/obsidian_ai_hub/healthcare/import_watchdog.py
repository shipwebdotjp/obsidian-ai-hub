"""ヘルスケア・エクスポートの取り込み停滞監視。

Apple Health の export は iPhone から手動で書き出すしかないため、放置すると
データが数週間〜数か月止まる。最後に「成功した取り込み」からの経過日数だけを
見て、しきい値を超えたときに 1 回だけ reminder を送る。

`export_date`（XML の中の日付）や export ファイルの mtime は鮮度の指標にしない。
古いアーカイブを取り込んだ日が「最新」になってしまうため。

呼び出し例:
    uv run -m obsidian_ai_hub.healthcare.import_watchdog
    uv run -m obsidian_ai_hub.healthcare.import_watchdog --dry-run
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from obsidian_ai_hub.healthcare.store import (
    get_last_successful_import,
    parse_healthcare_timestamp,
)
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

STATE_FILENAME = "healthcare_import_watchdog_state.json"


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
            "healthcare import watchdog: cannot read %s (%s)", path, type(exc).__name__
        )
        return None
    return value if isinstance(value, dict) else None


def load_state(path: Optional[Path] = None) -> dict[str, Any]:
    """Read the watchdog state used as the staleness grace basis."""
    return _load_json(path or config.JOBS_DIR / STATE_FILENAME) or {}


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


def evaluate(
    now: datetime,
    last_import: Optional[dict[str, Any]],
    state: dict[str, Any],
    *,
    stale_after_days: int,
) -> Optional[Decision]:
    """Return a reminder when the export has not been imported for too long.

    With no successful import on record, the grace period starts at the first
    watchdog run so a fresh installation is not nagged immediately.
    """
    finished = parse_healthcare_timestamp((last_import or {}).get("finished_at"))

    if finished is None:
        first_seen = parse_healthcare_timestamp(state.get("first_seen_at"))
        if first_seen is None:
            return None
        elapsed = (now - first_seen).days
        if elapsed < stale_after_days:
            return None
        return Decision(
            kind="stale",
            title=f"【ヘルスケア】{stale_after_days}日以上取り込んでいません",
            body="取り込みの記録がありません / iPhoneのヘルスケアから書き出してください",
            category="reminder",
            key="stale:no-import",
        )

    elapsed = (now - finished).days
    if elapsed < stale_after_days:
        return None

    import_id = str((last_import or {}).get("import_id") or finished.isoformat())
    return Decision(
        kind="stale",
        title=f"【ヘルスケア】{stale_after_days}日以上取り込んでいません",
        body=(
            f"最終取込 {finished.astimezone():%m/%d} / {elapsed}日経過 / "
            "iPhoneのヘルスケアから書き出してください"
        ),
        category="reminder",
        key=f"stale:{import_id}",
    )


def update_success_state(
    last_import: Optional[dict[str, Any]], state: dict[str, Any]
) -> None:
    """Clear the suppression marker when a newer successful import appears."""
    if not last_import:
        return
    import_id = last_import.get("import_id")
    if not import_id:
        return
    if state.get("last_success_import_id") == import_id:
        return
    state["last_success_import_id"] = import_id
    state["last_success_at"] = last_import.get("finished_at")
    state["last_stale_for"] = None
    state["last_notified_key"] = None
    state["last_notified_at"] = None


def should_notify(
    decision: Decision,
    state: dict[str, Any],
    *,
    force: bool = False,
) -> bool:
    """Notify once per staleness episode (keyed by the last successful import)."""
    if force:
        return True
    return state.get("last_stale_for") != decision.key


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="ヘルスケアの取り込み停滞を監視し、しきい値を超えたときだけ通知する"
    )
    parser.add_argument("--state-path", help="監視状態 JSON のパス")
    parser.add_argument(
        "--stale-days", type=int, help="未取込とみなす日数（既定: config の値）"
    )
    parser.add_argument("--dry-run", action="store_true", help="判定だけ表示する")
    parser.add_argument("--force", action="store_true", help="重複抑制を無視して通知する")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    stale_after_days = (
        args.stale_days
        if args.stale_days is not None
        else config.HEALTHCARE_IMPORT_STALE_DAYS
    )
    if stale_after_days <= 0:
        parser.error("--stale-days must be a positive integer")
    state_path = (
        Path(args.state_path).expanduser()
        if args.state_path
        else config.JOBS_DIR / STATE_FILENAME
    )

    now = datetime.now(timezone.utc)
    state = _load_json(state_path) or {}
    if not state.get("first_seen_at"):
        state["first_seen_at"] = now.isoformat()
        if not args.dry_run:
            # Persist the grace start before touching the DB so a read failure
            # does not restart the grace window on every run.
            _save_json(state_path, state)

    last_import = get_last_successful_import()
    update_success_state(last_import, state)

    decision = evaluate(
        now, last_import, state, stale_after_days=stale_after_days
    )
    notify = bool(decision and should_notify(decision, state, force=args.force))

    if args.dry_run:
        print(
            json.dumps(
                {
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
                    "last_import": last_import,
                    "state": state,
                    "stale_after_days": stale_after_days,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if decision is None:
        logger.info("healthcare import watchdog: no action")
        _save_json(state_path, state)
        return 0

    logger.info("healthcare import watchdog: %s", decision.kind)
    if not notify:
        logger.info(
            "healthcare import watchdog: duplicate suppressed (%s)", decision.key
        )
        _save_json(state_path, state)
        return 0

    from obsidian_ai_hub.notifications import (
        NotificationEvent,
        publish_notification_result,
        sanitize_notification_body,
    )

    event = NotificationEvent(
        event_type="healthcare_import",
        target_id=str((last_import or {}).get("import_id") or "healthcare_import"),
        relative_link="/healthcare",
        category=decision.category,  # type: ignore[arg-type]
        title=decision.title,
        body=sanitize_notification_body(decision.body),
    )
    result = publish_notification_result(event)

    # The inbox row is the durable alert. External delivery failures are not
    # retried on the next run because that would duplicate the inbox entry.
    if result.inbox_created:
        state["last_stale_for"] = decision.key
        state["last_notified_key"] = decision.key
        state["last_notified_at"] = now.isoformat()
    _save_json(state_path, state)

    if not result.delivered:
        logger.warning(
            "healthcare import watchdog: external delivery failed (inbox_created=%s)",
            result.inbox_created,
        )
        if not result.inbox_created:
            return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    raise SystemExit(main())
