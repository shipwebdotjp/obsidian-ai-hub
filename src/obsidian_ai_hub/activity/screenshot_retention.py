"""Retention planning and cleanup for change-triggered screen screenshots.

Screen captures are archived for manual recall and are not read by activity
interpretation (which uses OCR text from evidence JSONL). This module applies a
deterministic age-based retention policy:

- younger than 7 days: keep every capture
- 7 to 29 days old: keep the earliest capture of each clock hour
- 30 days and older: keep up to 4 captures per day near 09/13/18/21 local time

Kept PNG captures older than 7 days are converted to JPEG. Non-kept captures
are deleted only when ``apply=True`` is explicitly requested. Evidence JSONL and
database records are never rewritten, so old screenshot paths can become
dangling after cleanup; that is intentional to avoid changing evidence hashes
and re-triggering segment interpretation.

Only files matching the screen-capture naming convention are considered.
Camera images (``camera_*.jpg``), hidden files, and symlinks are left untouched.
The operation is idempotent: re-running after an interruption converges on the
same kept set because selection depends only on the files present on disk.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from obsidian_ai_hub.activity.evidence import average_hash

logger = logging.getLogger(__name__)

JST = ZoneInfo("Asia/Tokyo")
RECENT_DAYS = 7
HOURLY_DAYS = 30
DAILY_SLOT_HOURS = (9, 13, 18, 21)
DAILY_RUN_HOUR = 3
JPEG_QUALITY = 85

_SCREEN_CAPTURE_RE = re.compile(
    r"^(?P<stamp>\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})"
    r"_(?P<target>win|d\d+|\d+)(?:_\d+)?"
    r"\.(?P<ext>png|jpe?g)$",
    re.IGNORECASE,
)
_FORMAT_PRIORITY = {".jpg": 0, ".jpeg": 1, ".png": 2}


@dataclass(frozen=True)
class CaptureItem:
    captured_at: datetime
    source: Path
    redundant: tuple[Path, ...]


@dataclass(frozen=True)
class RetentionPlan:
    keep: tuple[Path, ...]
    delete: tuple[Path, ...]
    convert: tuple[tuple[Path, Path], ...]
    tier_counts: dict[str, int]


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _scan_capture_items(root: Path) -> list[CaptureItem]:
    if not root.is_dir():
        return []
    root_resolved = root.resolve()
    grouped: dict[tuple[str, str], list[Path]] = {}
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if not _SCREEN_CAPTURE_RE.match(path.name):
            continue
        try:
            path.resolve().relative_to(root_resolved)
        except (OSError, ValueError):
            continue
        grouped.setdefault((path.parent.as_posix(), path.stem), []).append(path)

    items: list[CaptureItem] = []
    for (_parent, _stem), paths in sorted(grouped.items()):
        ordered = sorted(
            paths,
            key=lambda p: (_FORMAT_PRIORITY.get(p.suffix.lower(), 99), p.name),
        )
        source = ordered[0]
        match = _SCREEN_CAPTURE_RE.match(source.name)
        if match is None:
            continue
        try:
            captured_at = datetime.strptime(match.group("stamp"), "%Y-%m-%d_%H-%M-%S")
        except ValueError:
            continue
        items.append(
            CaptureItem(
                captured_at=captured_at,
                source=source,
                redundant=tuple(ordered[1:]),
            )
        )
    items.sort(key=lambda item: (item.captured_at, item.source.name))
    return items


def _choose_daily_items(
    items: list[CaptureItem],
    *,
    hash_fn: Callable[[Path], str | None],
) -> list[CaptureItem]:
    selected: list[CaptureItem] = []
    hash_cache: dict[Path, str | None] = {}

    def _hash(path: Path) -> str | None:
        if path not in hash_cache:
            try:
                hash_cache[path] = hash_fn(path)
            except Exception:
                logger.debug("image hash failed for %s", path, exc_info=True)
                hash_cache[path] = None
        return hash_cache[path]

    for slot_hour in DAILY_SLOT_HOURS:
        target_seconds = slot_hour * 3600
        ordered = sorted(
            items,
            key=lambda item: (
                abs(
                    item.captured_at.hour * 3600
                    + item.captured_at.minute * 60
                    + item.captured_at.second
                    - target_seconds
                ),
                item.captured_at,
                item.source.name,
            ),
        )
        choice: CaptureItem | None = None
        for candidate in ordered:
            if candidate in selected:
                continue
            candidate_hash = _hash(candidate.source)
            if candidate_hash is not None and any(
                _hash(kept.source) == candidate_hash for kept in selected
            ):
                continue
            choice = candidate
            break
        if choice is None:
            # Remaining candidates are duplicates of already selected images.
            break
        selected.append(choice)
    return selected


def plan_retention(
    root: Path,
    now: datetime | None = None,
    *,
    hash_fn: Callable[[Path], str | None] = average_hash,
) -> RetentionPlan:
    """Compute the deterministic retention plan without touching files."""
    root = Path(root)
    if now is None:
        now = datetime.now(JST)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)
    today = now.astimezone(JST).date()

    items = _scan_capture_items(root)
    keep: list[Path] = []
    delete: list[Path] = []
    convert: list[tuple[Path, Path]] = []
    tier_counts = {"recent": 0, "hourly": 0, "daily": 0}

    def _keep(item: CaptureItem) -> None:
        delete.extend(item.redundant)
        if (
            today - item.captured_at.date()
        ).days >= RECENT_DAYS and item.source.suffix.lower() == ".png":
            convert.append((item.source, item.source.with_suffix(".jpg")))
        else:
            keep.append(item.source)

    def _drop(item: CaptureItem) -> None:
        delete.append(item.source)
        delete.extend(item.redundant)

    hourly_groups: dict[tuple[Any, int], list[CaptureItem]] = {}
    daily_groups: dict[Any, list[CaptureItem]] = {}
    for item in items:
        age_days = (today - item.captured_at.date()).days
        if age_days < RECENT_DAYS:
            tier_counts["recent"] += 1
            _keep(item)
        elif age_days < HOURLY_DAYS:
            tier_counts["hourly"] += 1
            hourly_groups.setdefault(
                (item.captured_at.date(), item.captured_at.hour), []
            ).append(item)
        else:
            tier_counts["daily"] += 1
            daily_groups.setdefault(item.captured_at.date(), []).append(item)

    for key in sorted(hourly_groups):
        group = sorted(
            hourly_groups[key], key=lambda item: (item.captured_at, item.source.name)
        )
        _keep(group[0])
        for item in group[1:]:
            _drop(item)

    for day in sorted(daily_groups):
        group = daily_groups[day]
        selected = _choose_daily_items(group, hash_fn=hash_fn)
        selected_set = set(selected)
        for item in selected:
            _keep(item)
        for item in group:
            if item not in selected_set:
                _drop(item)

    return RetentionPlan(
        keep=tuple(keep),
        delete=tuple(delete),
        convert=tuple(convert),
        tier_counts=tier_counts,
    )


def _convert_png_to_jpeg(
    source: Path, target: Path, *, quality: int = JPEG_QUALITY
) -> None:
    from PIL import Image

    if target.exists():
        raise FileExistsError(f"conversion target already exists: {target}")
    temp_path = target.with_name(f".{target.name}.tmp")
    try:
        with Image.open(source) as image:
            if image.mode in {"RGBA", "LA"} or (
                image.mode == "P" and "transparency" in image.info
            ):
                rgba = image.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.getchannel("A"))
                rgb = background
            else:
                rgb = image.convert("RGB")
            rgb.save(temp_path, format="JPEG", quality=quality, optimize=True)
        os.replace(temp_path, target)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logger.debug("failed to remove temporary image %s", temp_path)


def _run_plan(
    plan: RetentionPlan,
    *,
    apply: bool,
    root: Path,
    max_errors: int = 50,
) -> dict[str, Any]:
    delete_bytes = sum(_file_size(path) for path in plan.delete)
    convert_source_bytes = sum(_file_size(source) for source, _target in plan.convert)
    result: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run",
        "root": str(root),
        "captured_files": sum(plan.tier_counts.values()),
        "keep_files": len(plan.keep) + len(plan.convert),
        "delete_files": len(plan.delete),
        "delete_bytes": delete_bytes,
        "convert_files": len(plan.convert),
        "convert_source_bytes": convert_source_bytes,
        "tiers": dict(plan.tier_counts),
    }
    if not apply:
        return result

    deleted_files = 0
    deleted_bytes = 0
    converted_files = 0
    converted_source_bytes = 0
    converted_output_bytes = 0
    failed_actions = 0
    errors: list[str] = []

    def _record_error(message: str) -> None:
        nonlocal failed_actions
        failed_actions += 1
        logger.warning("%s", message)
        if len(errors) < max_errors:
            errors.append(message)

    for path in plan.delete:
        try:
            size = path.stat().st_size
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            _record_error(f"delete failed path={path} error={exc}")
            continue
        deleted_files += 1
        deleted_bytes += size

    for source, target in plan.convert:
        try:
            source_size = source.stat().st_size
        except OSError as exc:
            _record_error(f"convert source unavailable path={source} error={exc}")
            continue
        try:
            _convert_png_to_jpeg(source, target)
        except Exception as exc:
            _record_error(f"convert failed path={source} error={exc}")
            continue
        output_size = _file_size(target)
        try:
            source.unlink()
        except OSError as exc:
            _record_error(
                f"source delete failed after convert path={source} error={exc}"
            )
        converted_files += 1
        converted_source_bytes += source_size
        converted_output_bytes += output_size

    result.update(
        {
            "deleted_files": deleted_files,
            "deleted_bytes": deleted_bytes,
            "converted_files": converted_files,
            "converted_source_bytes": converted_source_bytes,
            "converted_output_bytes": converted_output_bytes,
            "failed_actions": failed_actions,
            "errors": errors,
        }
    )
    return result


def run_retention(
    root: Path,
    *,
    apply: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Plan and optionally apply screenshot retention for ``root``."""
    plan = plan_retention(Path(root), now)
    return _run_plan(plan, apply=apply, root=Path(root))


def run_daily_retention(
    root: Path,
    state_path: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Apply retention at most once per local day for the scheduler path."""
    if now is None:
        now = datetime.now(JST)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)
    local_now = now.astimezone(JST)
    today = local_now.date().isoformat()
    state_path = Path(state_path)
    if local_now.hour < DAILY_RUN_HOUR:
        return {"skipped": True, "reason": "before_hour"}
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if isinstance(state, dict) and state.get("last_run_date") == today:
            return {"skipped": True, "reason": "already_ran"}

    result = run_retention(Path(root), apply=True, now=local_now)
    result["skipped"] = False
    state_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = state_path.with_name(f".{state_path.name}.{os.getpid()}.tmp")
    payload = {"last_run_date": today, "last_result": result}
    try:
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8"
        )
        os.replace(temp_path, state_path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logger.debug("failed to remove temporary state file %s", temp_path)
    return result


def _human_bytes(value: int) -> str:
    size = float(value)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f}{unit}" if unit != "B" else f"{int(size)}B"
        size /= 1024
    return f"{size:.1f}GB"


def format_retention_summary(result: dict[str, Any]) -> str:
    lines = [
        f"画面スクリーンショット保持 ({result['mode']}): root={result['root']}",
        (
            f"対象={result['captured_files']}件 "
            f"(直近={result['tiers'].get('recent', 0)} "
            f"1時間={result['tiers'].get('hourly', 0)} "
            f"1日={result['tiers'].get('daily', 0)}) "
            f"保持={result['keep_files']}件"
        ),
    ]
    if result["mode"] == "dry-run":
        lines.append(
            f"削除予定={result['delete_files']}件 ({_human_bytes(result['delete_bytes'])}) "
            f"JPEG変換予定={result['convert_files']}件 "
            f"(元={_human_bytes(result['convert_source_bytes'])})"
        )
        lines.append(
            "dry-run のため変更していません。実行するには --apply を指定してください。"
        )
    else:
        lines.append(
            f"削除={result['deleted_files']}件 "
            f"({_human_bytes(result['deleted_bytes'])}) "
            f"変換={result['converted_files']}件 "
            f"(元={_human_bytes(result['converted_source_bytes'])} "
            f"→ {_human_bytes(result['converted_output_bytes'])}) "
            f"失敗={result['failed_actions']}件"
        )
        for error in result.get("errors", []):
            lines.append(f"- {error}")
    return "\n".join(lines)
