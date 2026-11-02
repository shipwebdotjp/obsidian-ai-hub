import json
import logging
from calendar import monthrange
from datetime import datetime, timedelta

from obsidian_ai_hub.summary import store as summary_store
from obsidian_ai_hub.utils import config, llm_client, prompt, reader  # noqa: F401  (re-exported for test patching)
from obsidian_ai_hub.utils.topics import (
    TOPIC_ENUM,
    normalize_keywords,
    normalize_topics,
)

logger = logging.getLogger(__name__)

MONTH_ITEM_KINDS = [
    "highlights",
    "progress",
    "changes",
    "learnings",
    "reflections",
    "patterns",
    "gratitude",
]

# summary が不正な場合に生成し直す上限（初回 + 再生成）。無制限の再試行はしない。
MONTH_SUMMARY_MAX_ATTEMPTS = 3

# deepseek-v4.1-flash の出力上限は 384,000 トークン。月次の構造化JSONは
# 16,384 では reasoning で使い切って本文が空になることがあるため引き上げる。
MONTH_SUMMARY_MAX_TOKENS = 32768

MONTH_SUMMARY_RETRY_INSTRUCTION = """

# 再生成の必須要件
前回の出力では summary が欠落しているか、空文字・空白のみでした。
- ルートの JSON オブジェクトには必ず "summary" キーを含めてください。
- "summary" は空白のみではない非空の文字列にしてください。省略はできません。
"""


def _strip_code_fence(response: str) -> str:
    """Remove a surrounding Markdown code fence from an LLM response."""
    cleaned = response.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2:
            cleaned = "\n".join(lines[1:-1])
    return cleaned


def _normalize_summary(value: object) -> str:
    """Return a trimmed, non-empty summary string, or "" when unusable."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value).strip()
    return ""


def _generate_monthly_payload(
    rendered_prompt: str, month_id: str, input_count: int
) -> dict | None:
    """Generate the monthly JSON payload and validate its summary.

    When ``summary`` is missing or blank, regenerate with a prompt that states
    the requirement explicitly, up to ``MONTH_SUMMARY_MAX_ATTEMPTS`` times.
    Returns ``None`` after exhausting the attempts, logging month, input count,
    response shape (keys only) and LLM call IDs so the cause can be traced
    without writing response content to the log.
    """
    call_ids: list[str | None] = []
    response_keys: list[str] = []
    last_summary_type: str | None = None
    last_finish_reason: str | None = None

    for attempt in range(1, MONTH_SUMMARY_MAX_ATTEMPTS + 1):
        attempt_prompt = rendered_prompt
        if attempt > 1:
            attempt_prompt = f"{rendered_prompt}{MONTH_SUMMARY_RETRY_INSTRUCTION}"

        call_info: dict = {}
        response = llm_client.generate_llm_response(
            provider=config.MAKE_TODAY_TARGET_PROVIDER,
            model=config.MAKE_TODAY_TARGET_MODEL,
            prompt=attempt_prompt,
            max_tokens=MONTH_SUMMARY_MAX_TOKENS,
            out_call_info=call_info,
        )
        call_id = call_info.get("call_id")
        last_finish_reason = call_info.get("finish_reason")
        call_ids.append(call_id)

        try:
            data = json.loads(_strip_code_fence(response))
        except (TypeError, json.JSONDecodeError) as exc:
            logger.error(
                "Monthly structured record is not valid JSON: month=%s "
                "input_count=%d attempt=%d/%d call_id=%s finish_reason=%s "
                "max_tokens=%d response_chars=%d error=%s",
                month_id,
                input_count,
                attempt,
                MONTH_SUMMARY_MAX_ATTEMPTS,
                call_id,
                last_finish_reason,
                MONTH_SUMMARY_MAX_TOKENS,
                len(response or ""),
                exc,
            )
            return None

        if not isinstance(data, dict):
            logger.error(
                "Monthly structured record is not a JSON object; refusing to save: "
                "month=%s input_count=%d attempt=%d/%d call_id=%s "
                "finish_reason=%s response_type=%s",
                month_id,
                input_count,
                attempt,
                MONTH_SUMMARY_MAX_ATTEMPTS,
                call_id,
                last_finish_reason,
                type(data).__name__,
            )
            return None

        response_keys = sorted(str(key) for key in data)
        last_summary_type = type(data.get("summary")).__name__
        summary = _normalize_summary(data.get("summary"))
        if summary:
            data["summary"] = summary
            return data

        logger.warning(
            "Monthly structured record has no usable summary; regenerating: "
            "month=%s input_count=%d attempt=%d/%d call_id=%s finish_reason=%s "
            "response_keys=%s summary_type=%s",
            month_id,
            input_count,
            attempt,
            MONTH_SUMMARY_MAX_ATTEMPTS,
            call_id,
            last_finish_reason,
            response_keys,
            last_summary_type,
        )

    logger.error(
        "Monthly structured record has no usable summary after %d attempt(s); "
        "refusing to save: month=%s input_count=%d call_ids=%s finish_reason=%s "
        "max_tokens=%d response_keys=%s summary_type=%s",
        MONTH_SUMMARY_MAX_ATTEMPTS,
        month_id,
        input_count,
        call_ids,
        last_finish_reason,
        MONTH_SUMMARY_MAX_TOKENS,
        response_keys,
        last_summary_type,
    )
    return None


def load_weekly_records(target_date: datetime) -> list[dict]:
    """Load weekly summary records overlapping the target month from SQLite."""
    year = target_date.year
    month = target_date.month

    first_day = target_date.replace(day=1)
    if month == 12:
        next_month = target_date.replace(year=year + 1, month=1, day=1)
    else:
        next_month = target_date.replace(month=month + 1, day=1)
    last_day = next_month - timedelta(days=1)

    # Load all week records and filter by overlap with the month
    records = []
    all_weeks = summary_store.list_summaries(period_type="week")

    for rec in all_weeks:
        period_start = rec.get("period_start")
        period_end = rec.get("period_end")
        if not period_start or not period_end:
            continue
        try:
            ws_dt = datetime.strptime(period_start, "%Y-%m-%d")
            we_dt = datetime.strptime(period_end, "%Y-%m-%d")
        except ValueError:
            continue
        # 週の少なくとも一部が該当月に含まれている場合
        if (
            (first_day <= ws_dt <= last_day)
            or (first_day <= we_dt <= last_day)
            or (ws_dt <= first_day and we_dt >= last_day)
        ):
            records.append(rec)

    return records


def get_monthly_structured_record(
    date: datetime, weekly_records: list[dict]
) -> dict | None:
    month_id = date.strftime("%Y-%m")
    generated_at = datetime.now().isoformat()

    _, last_day = monthrange(date.year, date.month)
    period_start = date.replace(day=1).strftime("%Y-%m-%d")
    period_end = date.replace(day=last_day).strftime("%Y-%m-%d")

    record = {
        "schema_version": 1,
        "period_type": "month",
        "period_key": month_id,
        "period_start": period_start,
        "period_end": period_end,
        "generated_at": generated_at,
        "summary": None,
        "keywords": [],
        "mood": None,
        "sleep_raw": None,
        "sleep_hours": None,
        "topics": [],
        "projects": [],
        "project_ids": [],
        "project_notes": [],
        "project_candidates": [],
        "people": [],
        "items": [],
    }

    data: dict = {}
    try:
        rendered_prompt = prompt.render_prompt(
            config.SUMMARIZE_MONTH_PROMPT_PATH,
            {
                "WEEKLY_RECORDS": json.dumps(
                    weekly_records, ensure_ascii=False, indent=2
                ),
                "TOPIC_CANDIDATES": json.dumps(TOPIC_ENUM, ensure_ascii=False),
            },
        )
        generated = _generate_monthly_payload(
            rendered_prompt, month_id, len(weekly_records)
        )
        if generated is None:
            return None
        data = generated

        scalar_fields = {"summary"}
        list_fields = {
            "keywords",
            "topics",
            "highlights",
            "progress",
            "changes",
            "learnings",
            "reflections",
            "patterns",
            "gratitude",
        }

        for key in scalar_fields | list_fields | {"people"}:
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
                elif key in scalar_fields and isinstance(val, (str, int, float)):
                    record[key] = str(val)
                elif key in list_fields and isinstance(val, list):
                    clean_list = [str(item) for item in val if item not in (None, "")]
                    if key == "keywords":
                        record["keywords"] = normalize_keywords(val)
                    elif key == "topics":
                        record["topics"] = normalize_topics(clean_list)
                    elif key in MONTH_ITEM_KINDS:
                        record["items"].extend(
                            {"kind": key, "body": item, "display_order": idx}
                            for idx, item in enumerate(clean_list)
                        )

        # display_order を kind 単位で振り直す
        record["items"].sort(
            key=lambda x: (MONTH_ITEM_KINDS.index(x["kind"]), x["display_order"])
        )
        for kind in MONTH_ITEM_KINDS:
            kind_items = [i for i in record["items"] if i["kind"] == kind]
            for idx, item in enumerate(kind_items):
                item["display_order"] = idx

    except Exception as e:
        logger.error(
            f"Failed to generate or parse structured monthly record: {e}", exc_info=True
        )
        return None

    # Collect union of project_ids and unresolved project_candidates from weekly_records without LLM
    from obsidian_ai_hub.summary.project_utils import (
        inherit_projects_and_candidates,
        parse_llm_project_notes,
        build_project_notes_list,
    )
    p_ids, p_candidates = inherit_projects_and_candidates(weekly_records)
    record["project_ids"] = p_ids
    record["project_candidates"] = p_candidates

    # Parse LLM project_notes and filter by inherited project IDs
    llm_notes = parse_llm_project_notes(data)
    record["project_notes"] = build_project_notes_list(llm_notes, p_ids)

    return record


def format_monthly_record_as_markdown(record: dict) -> str:
    lines = []

    if record.get("summary"):
        lines.append(f"{record['summary']}\n")

    kind_labels = {
        "highlights": "ハイライト",
        "progress": "目標・プロジェクトの前進",
        "changes": "前月からの変化",
        "learnings": "学び・整理",
        "reflections": "反省・気づき",
        "patterns": "パターン・傾向",
        "gratitude": "感謝",
    }

    items_by_kind: dict[str, list[str]] = {}
    for item in record.get("items", []):
        kind = item.get("kind")
        body = item.get("body")
        if not kind or not body:
            continue
        items_by_kind.setdefault(kind, []).append(body)

    for kind, bodies in items_by_kind.items():
        label = kind_labels.get(kind, kind)
        lines.append(f"### {label}")
        for body in bodies:
            lines.append(f"- {body}")
        lines.append("")

    if record.get("people"):
        lines.append("### 人物メモ")
        for p in record["people"]:
            name = p.get("name", "Unknown")
            note = p.get("note", "")
            lines.append(f"- **{name}**: {note}")
        lines.append("")

    return "\n".join(lines).strip()


def upsert_summary_record(record: dict):
    """
    SQLite summaries テーブルにレコードをupsertする。
    """
    summary_store.upsert_summary(record)
    logger.info(f"Monthly summary upserted for {record.get('period_key')}")


def summarize_month(target_date: datetime) -> dict:
    month_id = target_date.strftime("%Y-%m")
    logger.info("Summarizing month for date: %s", month_id)

    # 1. データの準備 (週次レコードのロード)
    weekly_records = load_weekly_records(target_date)
    if not weekly_records:
        # 入力0件ではLLMを呼ばず、内容のない月次レコードを作らない。
        # 週次サマリ未生成などの上流の欠落を隠さないよう明示的に失敗させる。
        logger.error(
            "No weekly records found for %s; refusing to generate a monthly summary.",
            month_id,
        )
        raise ValueError(
            f"Failed to generate monthly structured record: no weekly records "
            f"found for {month_id}."
        )

    # 2. 構造化レコードの生成
    structured_record = get_monthly_structured_record(target_date, weekly_records)
    if structured_record is None:
        logger.error(
            "Monthly summary generation failed: month=%s input_count=%d",
            month_id,
            len(weekly_records),
        )
        raise ValueError(
            "Failed to generate monthly structured record: summary is missing or empty "
            f"(max_tokens={MONTH_SUMMARY_MAX_TOKENS}; the LLM response may have been truncated)."
        )

    # 3. 保存前の最終検証。summary は trim 済みの非空文字列だけを許可する。
    summary = _normalize_summary(structured_record.get("summary"))
    if not summary:
        logger.error(
            "Monthly summary is missing or empty before save: month=%s "
            "input_count=%d response_keys=%s",
            month_id,
            len(weekly_records),
            sorted(str(key) for key in structured_record),
        )
        raise ValueError(
            "Failed to generate monthly structured record: summary is missing or empty."
        )
    structured_record["summary"] = summary

    # 4. SQLiteへの保存
    return upsert_summary_record(structured_record)

    # 4. 月次ノートへの書き込み 260719: 人間の書いたものと、AIの書いたものを混ぜないためにデイリーノートへの追記は中止
    # monthly_note = reader.get_monthly_note_content(target_date)
    # monthly_note_path = reader.get_monthly_note_path(target_date)
    # markdown_content = format_monthly_record_as_markdown(structured_record)

    # # 月次ノートのディレクトリ作成
    # monthly_note_path.parent.mkdir(parents=True, exist_ok=True)

    # if "## AIによる要約" in monthly_note:
    #     pattern = r"(## AIによる要約\n)(.*?)(?=\n## |$)"
    #     new_monthly_note = re.sub(
    #         pattern,
    #         lambda m: f"{m.group(1)}\n{markdown_content}\n\n",
    #         monthly_note,
    #         flags=re.DOTALL
    #     )
    # else:
    #     new_monthly_note = monthly_note.rstrip() + f"\n\n## AIによる要約\n\n{markdown_content}\n"

    # with open(monthly_note_path, "w", encoding="utf-8") as f:
    #     f.write(new_monthly_note)

    # logger.info(f"Monthly summary updated in: {monthly_note_path}")


def main(target_month_str: str = None):
    config.ensure_vault_registry()
    if target_month_str:
        try:
            target_date = datetime.strptime(target_month_str, "%Y-%m")
        except ValueError:
            logger.error(f"Invalid month format: {target_month_str}. Expected YYYY-MM")
            return
    else:
        # デフォルトは先月
        today = datetime.now()
        first_day_of_this_month = today.replace(day=1)
        target_date = first_day_of_this_month - timedelta(days=1)

    summarize_month(target_date)


if __name__ == "__main__":
    main()
