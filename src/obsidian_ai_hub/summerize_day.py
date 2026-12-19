import json
import logging
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from obsidian_ai_hub.activity.segment_store import get_segments_by_date
from obsidian_ai_hub.research import db as research_db
from obsidian_ai_hub.summary.day_context import load_daily_session_overviews
from obsidian_ai_hub.summary import store as summary_store
from obsidian_ai_hub.utils import config, reader, extracter, llm_client, prompt
from obsidian_ai_hub.utils.daily_note_context import strip_context_lines
from obsidian_ai_hub.utils.topics import (
    TOPIC_ENUM,
    normalize_keywords,
    normalize_topics,
)

logger = logging.getLogger(__name__)

DAY_ITEM_KINDS = ["highlights", "activities", "learnings", "reflections", "gratitude"]


class DailySummaryError(RuntimeError):
    """Daily summary generation failed; target date and stage are recorded.

    LLM retry exhaustion (stage ``llm_call``) and persist failures (stage
    ``persist``) are reported with the failed date and processing stage
    while leaving any previously persisted summary for that date untouched.
    """

    def __init__(self, target_date: datetime, stage: str, cause: BaseException):
        self.target_date = target_date.strftime("%Y-%m-%d")
        self.stage = stage
        super().__init__(
            f"Daily summary failed for {self.target_date} at stage '{stage}': "
            f"{type(cause).__name__}: {cause}"
        )


def get_activity_rankings(
    activity_logs: list[dict],
) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """アクティビティ区間から時間加重ランキングを作成する。

    ``duration_seconds`` がある区間は滞在時間（分）で重み付けし、無い場合は
    1件を1分として数える。
    """
    category_weights: Counter[str] = Counter()
    keyword_weights: Counter[str] = Counter()
    for log in activity_logs:
        duration = log.get("duration_seconds")
        weight = (
            float(duration) / 60.0
            if isinstance(duration, (int, float)) and duration > 0
            else 1.0
        )
        category = log.get("category")
        if category:
            category_weights[str(category)] += weight
        for keyword in log.get("keywords", []) or []:
            if keyword:
                keyword_weights[str(keyword)] += weight
    return (
        [(name, round(value, 2)) for name, value in category_weights.most_common(5)],
        [(name, round(value, 2)) for name, value in keyword_weights.most_common(20)],
    )


def get_daily_structured_record(
    target_date: datetime,
    daily_content: str,
    logs: list[dict],
    activity_logs: list[dict],
    agent_session_overviews: list[dict] | None = None,
    coding_session_overviews: list[dict] | None = None,
    time_records: list[dict] | None = None,
) -> dict:
    """
    指定された日付の情報を構造化データとして生成。
    """
    date_str = target_date.strftime("%Y-%m-%d")
    generated_at = datetime.now().isoformat()

    # frontmatter から mood/sleep 取得
    mood = extracter.get_frontmatter_value(daily_content, "mood", default=None)
    sleep = extracter.get_frontmatter_value(daily_content, "sleep", default=None)

    # プロンプト用のアクティビティログを簡略化（timestampとsummaryのみ）
    simplified_activity_logs = []
    for log in activity_logs:
        ts = log.get("timestamp")
        # ミリ秒を除去 (2023-10-27T10:00:00.123456 -> 2023-10-27T10:00:00)
        if ts and "." in ts:
            ts = ts.split(".")[0]
        simplified_activity_logs.append(
            {
                "timestamp": ts,
                "start_at": log.get("start_at") or ts,
                "end_at": log.get("end_at"),
                "duration_seconds": log.get("duration_seconds"),
                "summary": log.get("summary"),
            }
        )

    top_categories, top_keywords = get_activity_rankings(activity_logs)

    # 対象日に承認されたリサーチテーマ
    approved_themes = []
    try:
        for t in research_db.list_approved_themes_by_date(date_str):
            entry = {"theme": t["theme"]}
            if t.get("direction"):
                entry["direction"] = t["direction"]
            approved_themes.append(entry)
    except Exception as e:
        logger.warning("Failed to load approved research themes: %s", e)

    # Load active, inquiry, paused projects for prompt listing
    from obsidian_ai_hub.summary.project_utils import get_active_projects_for_prompt
    existing_projects = get_active_projects_for_prompt()

    # 最小レコード（フォールバック用）
    record = {
        "schema_version": 1,
        "period_type": "day",
        "period_key": date_str,
        "period_start": date_str,
        "period_end": date_str,
        "generated_at": generated_at,
        "summary": None,
        "keywords": [],
        "mood": mood,
        "sleep_raw": sleep,
        "sleep_hours": summary_store.parse_sleep_hours(sleep),
        "topics": [],
        "projects": [],
        "project_ids": [],
        "project_notes": [],
        "project_candidates": [],
        "people": [],
        "items": [],
    }

    try:
        rendered_prompt = prompt.render_prompt(
            config.SUMMARIZE_DAY_PROMPT_PATH,
            {
                "SESSION_SUMMARIES": json.dumps(logs, ensure_ascii=False, indent=2),
                "ACTIVITY_LOGS": json.dumps(
                    simplified_activity_logs, ensure_ascii=False, indent=2
                ),
                "CATEGORY_RANKINGS": json.dumps(
                    top_categories, ensure_ascii=False, indent=2
                ),
                "KEYWORD_RANKINGS": json.dumps(
                    top_keywords, ensure_ascii=False, indent=2
                ),
                "DAILY_NOTE_CONTENT": strip_context_lines(daily_content),
                "TOPIC_CANDIDATES": json.dumps(TOPIC_ENUM, ensure_ascii=False),
                "APPROVED_RESEARCH_THEMES": json.dumps(
                    approved_themes, ensure_ascii=False, indent=2
                ),
                "EXISTING_PROJECTS": json.dumps(
                    existing_projects, ensure_ascii=False, indent=2
                ),
                "AI_AGENT_SESSION_OVERVIEWS": json.dumps(
                    agent_session_overviews or [], ensure_ascii=False, indent=2
                ),
                "CODING_SESSION_OVERVIEWS": json.dumps(
                    coding_session_overviews or [], ensure_ascii=False, indent=2
                ),
                "TIME_RECORDS": json.dumps(
                    time_records or [], ensure_ascii=False, indent=2
                ),
            },
        )
        try:
            response = llm_client.generate_llm_response(
                provider=config.MAKE_TODAY_TARGET_PROVIDER,
                model=config.MAKE_TODAY_TARGET_MODEL,
                prompt=rendered_prompt,
                temperature=0.2,
                max_tokens=16384,
            )
        except Exception as e:
            logger.error(
                "Failed to generate structured daily record via LLM "
                "(date=%s, stage=llm_call): %s",
                date_str,
                e,
            )
            raise DailySummaryError(target_date, "llm_call", e) from e

        # JSONパース
        cleaned_response = response.strip()
        if cleaned_response.startswith("```"):
            if cleaned_response.endswith("```"):
                lines = cleaned_response.splitlines()
                if len(lines) >= 2:
                    cleaned_response = "\n".join(lines[1:-1])
            else:
                raise ValueError("LLM response started with a code fence but was truncated (missing closing code fence).")

        data = json.loads(cleaned_response)

        # 抽出したデータを record にマージ
        scalar_fields = {"summary"}
        list_fields = {
            "keywords",
            "topics",
            "highlights",
            "activities",
            "learnings",
            "reflections",
            "gratitude",
        }

        # Load all projects for ID validation
        from obsidian_ai_hub.summary.project_utils import (
            parse_llm_project_notes,
            build_project_notes_list,
            validate_project_ids,
        )
        all_project_ids = {p.get("id") for p in existing_projects if p.get("id") is not None}

        if "project_notes" in data:
            notes_map = parse_llm_project_notes(data, valid_ids=all_project_ids)
            pids = list(notes_map.keys())
            record["project_ids"] = pids
            record["project_notes"] = build_project_notes_list(notes_map, pids)
        elif "project_ids" in data and isinstance(data["project_ids"], list):
            pids = validate_project_ids(data["project_ids"], all_project_ids)
            record["project_ids"] = pids
            record["project_notes"] = build_project_notes_list({}, pids)

        if "project_candidates" in data and isinstance(data["project_candidates"], list):
            valid_candidates = []
            for c in data["project_candidates"]:
                if isinstance(c, dict) and (c.get("display_name") or c.get("name")):
                    valid_candidates.append({
                        "display_name": c.get("display_name") or c.get("name"),
                        "domain": c.get("domain") or "personal",
                        "goal": c.get("goal"),
                        "description": c.get("description"),
                        "keywords": c.get("keywords") or [],
                        "start_date": c.get("start_date"),
                        "target_date": c.get("target_date"),
                        "completed_date": c.get("completed_date"),
                        "evidence": c.get("evidence"),
                    })
            record["project_candidates"] = valid_candidates

        for key in [
            "summary",
            "keywords",
            "topics",
            "highlights",
            "activities",
            "learnings",
            "reflections",
            "gratitude",
            "people",
        ]:
            if key in data:
                val = data[key]
                if val is None:
                    continue

                if key == "people" and isinstance(val, list):
                    normalized_people = []
                    for p in val:
                        if isinstance(p, dict) and p.get("name"):
                            normalized_people.append(
                                {
                                    "name": str(p.get("name", "")),
                                    "note": str(p.get("note", "")),
                                }
                            )
                    record["people"] = normalized_people
                elif key in scalar_fields and isinstance(val, str):
                    record[key] = val or None
                elif key in list_fields and isinstance(val, list):
                    clean_list = [str(item) for item in val if item not in (None, "")]
                    if key == "keywords":
                        record["keywords"] = normalize_keywords(val)
                    elif key == "topics":
                        record["topics"] = normalize_topics(clean_list)
                    elif key in DAY_ITEM_KINDS:
                        record["items"].extend(
                            {"kind": key, "body": item, "display_order": idx}
                            for idx, item in enumerate(clean_list)
                        )

        # display_order を kind 単位で振り直す
        record["items"].sort(
            key=lambda x: (DAY_ITEM_KINDS.index(x["kind"]), x["display_order"])
        )
        for kind in DAY_ITEM_KINDS:
            kind_items = [i for i in record["items"] if i["kind"] == kind]
            for idx, item in enumerate(kind_items):
                item["display_order"] = idx

    except Exception as e:
        logger.error(f"Failed to generate or parse structured daily record: {e}")
        raise

    return record


def format_structured_record_as_markdown(
    record: dict, activity_logs: list[dict]
) -> str:
    """
    構造化レコードとアクティビティログをマークダウン形式に変換。
    """
    lines = []

    if record.get("summary"):
        lines.append(f"{record['summary']}\n")

    kind_labels = {
        "highlights": "ハイライト",
        "activities": "活動内容",
        "learnings": "学び・整理",
        "reflections": "反省・気づき",
        "gratitude": "感謝",
    }

    for item in record.get("items", []):
        kind = item.get("kind")
        body = item.get("body")
        if not kind or not body:
            continue
        label = kind_labels.get(kind, kind)
        lines.append(f"### {label}")
        lines.append(f"- {body}")
        lines.append("")

    if record.get("people"):
        lines.append("### 人物メモ")
        for p in record["people"]:
            name = p.get("name", "Unknown")
            note = p.get("note", "")
            lines.append(f"- **{name}**: {note}")
        lines.append("")

    # カテゴリとキーワードの集計 (ランキング)
    top_categories, top_keywords = get_activity_rankings(activity_logs)

    if top_categories:
        lines.append("### カテゴリ順位")
        for c, count in top_categories:
            lines.append(f"- {c}: {count}")
        lines.append("")

    if top_keywords:
        lines.append("### キーワード順位")
        for k, count in top_keywords:
            lines.append(f"- {k}: {count}")
        lines.append("")

    return "\n".join(lines).strip()


def upsert_summary_record(record: dict):
    """
    SQLite summaries テーブルにレコードをupsertする。
    """
    result = summary_store.upsert_summary(record)
    logger.info(f"Daily summary upserted for {record.get('period_key')}")
    return result


def load_activity_logs(target_date: datetime) -> list[dict]:
    """Load the day's activity segments in the shape the summary prompt uses."""
    activity_date_str = target_date.strftime("%Y-%m-%d")
    try:
        db_segments = get_segments_by_date(activity_date_str)
    except Exception as e:
        logger.error(f"Failed to fetch activity segments from SQLite: {e}")
        return []

    logs = []
    for data in db_segments:
        category = data.get("category") or "その他"
        time_stats = data.get("time_stats") if isinstance(data.get("time_stats"), dict) else {}
        logs.append(
            {
                "timestamp": data.get("start_at"),
                "start_at": data.get("start_at"),
                "end_at": data.get("end_at"),
                "duration_seconds": data.get("duration_seconds"),
                "state_seconds": time_stats.get("state_seconds") or {},
                "app_name": data.get("primary_app_name"),
                "window_title": data.get("primary_window_title"),
                "summary": data.get("summary"),
                "category": category,
                "keywords": data.get("keywords") or [],
            }
        )
    return logs


def load_time_records(target_date: datetime) -> list[dict]:
    """Load confirmed planner time records for the day.

    Only ``status='recorded'`` rows are passed to the summary prompt. Activity
    candidates, skipped entries, deleted tombstones, and future plans are not
    records and must not be summarized as time spent. Cross-midnight records
    are clipped to the target day; a note marks the continuation so the model
    does not attribute the whole interval to this day.
    """
    from obsidian_ai_hub.planner import time_entries

    day = target_date.date()
    entries = time_entries.list_entries(day, day)
    records = []
    for entry in entries:
        start = time_entries.normalize_datetime(entry["start_at"])
        end = time_entries.normalize_datetime(entry["end_at"])
        day_start = datetime.combine(day, datetime.min.time(), tzinfo=start.tzinfo)
        day_end = day_start + timedelta(days=1)
        segment_start = max(start, day_start)
        segment_end = min(end, day_end)
        if segment_end <= segment_start:
            continue
        note_parts = []
        if start < day_start:
            note_parts.append("前日から継続")
        if end > day_end:
            note_parts.append("翌日へ継続")
        if entry.get("note"):
            note_parts.append(entry["note"])
        records.append(
            {
                "start_at": segment_start.isoformat(timespec="seconds"),
                "end_at": segment_end.isoformat(timespec="seconds"),
                "title": entry["title"],
                "category": entry.get("category"),
                "source": entry["source"],
                "note": " / ".join(note_parts) if note_parts else None,
            }
        )
    return records


def load_conversation_logs(log_file_dir: str, target_date: datetime) -> list[dict]:
    logs = []
    date_str = target_date.strftime("%Y%m%d")
    log_dir = Path(log_file_dir)
    for file in log_dir.glob(f"*@{date_str}*.json"):
        with open(file, "r", encoding="utf-8") as f:
            try:
                log = json.load(f)
                logs.append(log)
            except json.JSONDecodeError:
                logger.error("Error decoding JSON from log file")

    return logs


def summarize_day(target_date: datetime) -> dict:
    """
    指定日のログをまとめ、構造化レコードの生成、SQLite保存、デイリーノートへの追記を行う。
    """
    logger.info("Summarizing day: %s", target_date.date())

    daily_content = strip_context_lines(reader.get_daily_note_content(target_date))

    # 1. ログのロード
    logs = load_conversation_logs(config.AI_LOG_PATH, target_date)
    activity_logs = load_activity_logs(target_date)
    time_records = load_time_records(target_date)
    agent_session_overviews, coding_session_overviews = load_daily_session_overviews(
        target_date
    )

    # 2. 構造化レコードの生成
    structured_record = get_daily_structured_record(
        target_date,
        daily_content,
        logs,
        activity_logs,
        agent_session_overviews,
        coding_session_overviews,
        time_records,
    )

    if not structured_record.get("summary"):
        raise ValueError("Failed to generate structured record: summary is missing or empty.")

    # 3. SQLiteへの保存 (永続化)。失敗時は例外にして既存レコードを残す。
    # upsert_summary_record は内部でトランザクションを使うため、失敗しても
    # 同日の既存サマリーを破損させない。
    try:
        summary_res = upsert_summary_record(structured_record)
    except Exception as e:
        logger.error(
            "Failed to persist structured daily record (date=%s, stage=persist): %s",
            target_date.strftime("%Y-%m-%d"),
            e,
        )
        raise DailySummaryError(target_date, "persist", e) from e

    # 4. 確定人物を用いた第2段階人物変更候補の抽出とHITL登録
    try:
        from obsidian_ai_hub.summary.person_candidates import (
            run_person_candidate_extraction_for_summary,
        )

        run_person_candidate_extraction_for_summary(
            summary_res=summary_res,
            target_date=target_date,
            daily_content=daily_content,
        )
    except Exception as e:
        logger.error(
            f"Failed to extract or register person candidates for summary {summary_res.get('summary_id')}: {e}"
        )

    return summary_res

    # 5. デイリーノートへの追記 (人間用表示) 260719: 人間の書いたものと、AIの書いたものを混ぜないためにデイリーノートへの追記は中止
    # if daily_file.exists():
    #     markdown_content = format_structured_record_as_markdown(structured_record, activity_logs)
    #     extracter.append_to_subheader_file(daily_file.as_posix(), "## AIによる要約", [markdown_content])


def main(target_date: str | datetime | None = None):
    config.ensure_vault_registry()
    if target_date is None:
        today = datetime.now()
        target_date = today - timedelta(days=1)
    elif isinstance(target_date, str):
        target_date = datetime.strptime(target_date, "%Y-%m-%d")
    summarize_day(target_date)


if __name__ == "__main__":
    main()
