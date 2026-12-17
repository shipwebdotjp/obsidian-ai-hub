"""Models and pure helpers for the daily interview HITL flow."""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

logger = logging.getLogger(__name__)

JST = ZoneInfo("Asia/Tokyo")

DISPLAY_TYPE = "daily_interview"
HANDLER_NAME = "daily_interview.apply_answers"
QUESTION_SET_ID = "daily"
RUN_ID_PREFIX = "dint_"
TITLE = "今日の振り返り"
DAILY_INTERVIEW_HEADER = "## 🗣️ 日次インタビュー"

PROMPT_MAX_CHARS = 300
CONTEXT_MAX_CHARS = 300
CHOICE_LABEL_MAX_CHARS = 40
CHOICE_MIN_COUNT = 2
CHOICE_MAX_COUNT = 4
MAX_QUESTIONS_DEFAULT = 3


def run_id_for_date(target_date: date) -> str:
    """Return the deterministic HITL run id for one target day."""
    return f"{RUN_ID_PREFIX}{target_date.isoformat()}"


def marker_for_date(target_date: date) -> str:
    """Return the daily-note marker that makes writes idempotent."""
    return f"<!-- daily-interview:{target_date.isoformat()} -->"


def expires_at_for_date(target_date: date) -> str:
    """Return the common expiry: 09:00 JST on the day after *target_date*."""
    expiry = datetime.combine(
        target_date + timedelta(days=1), time(9, 0), tzinfo=JST
    )
    return expiry.isoformat()


def checkpoint_for_date(target_date: date) -> str:
    return json.dumps({"target_date": target_date.isoformat()}, ensure_ascii=False)


def parse_target_date_from_checkpoint(checkpoint: str | None) -> date:
    """Extract ``target_date`` from a Run checkpoint JSON string."""
    if not checkpoint:
        raise ValueError("Missing checkpoint with target_date")
    try:
        payload = json.loads(checkpoint)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid checkpoint format: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid checkpoint format")
    raw = payload.get("target_date")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Missing target_date in checkpoint")
    text = raw.strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"Invalid target_date in checkpoint: {raw!r}") from exc
    if len(text) != 10:
        raise ValueError(f"Invalid target_date in checkpoint: {raw!r}")
    return parsed


def coerce_target_date(
    target_date: object = None, *, now: datetime | None = None
) -> date:
    """Resolve a target day in JST (default: today JST)."""
    if target_date is None:
        base = now if now is not None else datetime.now(JST)
        if base.tzinfo is None:
            base = base.replace(tzinfo=JST)
        else:
            base = base.astimezone(JST)
        return base.date()
    if isinstance(target_date, datetime):
        if target_date.tzinfo is None:
            return target_date.date()
        return target_date.astimezone(JST).date()
    if isinstance(target_date, date):
        return target_date
    if isinstance(target_date, str):
        text = target_date.strip()
        if len(text) != 10:
            raise ValueError(f"Invalid date: {target_date!r}")
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"Invalid date: {target_date!r}") from None
    raise ValueError(f"Invalid date: {target_date!r}")


def clamp_max_questions(value: object) -> int:
    """Clamp the configured question count to 1..3."""
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        number = MAX_QUESTIONS_DEFAULT
    return max(1, min(MAX_QUESTIONS_DEFAULT, number))


class GeneratedQuestion(BaseModel):
    """One validated LLM-generated interview question."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    prompt: str = Field(min_length=1, max_length=PROMPT_MAX_CHARS)
    type: Literal["choice", "text"]
    choices: list[str] | None = None
    context: str | None = Field(default=None, max_length=CONTEXT_MAX_CHARS)

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_type(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("choices", mode="before")
    @classmethod
    def _normalize_choices(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, list):
            raise ValueError("choices must be a list")
        normalized: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("choices must contain strings")
            normalized.append(item.strip())
        return normalized

    @field_validator("context", mode="before")
    @classmethod
    def _normalize_context(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("context must be a string")
        text = value.strip()
        return text or None

    @model_validator(mode="after")
    def _validate_shape(self) -> "GeneratedQuestion":
        if self.type == "text":
            if self.choices is not None:
                raise ValueError("text questions must not have choices")
            return self

        if self.choices is None:
            raise ValueError("choice questions require choices")
        if not CHOICE_MIN_COUNT <= len(self.choices) <= CHOICE_MAX_COUNT:
            raise ValueError(
                f"choice questions require {CHOICE_MIN_COUNT}-{CHOICE_MAX_COUNT} choices"
            )
        seen: set[str] = set()
        labels: list[str] = []
        for label in self.choices:
            if not label:
                raise ValueError("choice label must not be blank")
            if len(label) > CHOICE_LABEL_MAX_CHARS:
                raise ValueError(
                    f"choice label exceeds {CHOICE_LABEL_MAX_CHARS} characters"
                )
            if label in seen:
                raise ValueError("duplicate choice label")
            seen.add(label)
            labels.append(label)
        self.choices = labels
        return self


def validate_generated_questions(
    payload: Any, *, max_questions: int = MAX_QUESTIONS_DEFAULT
) -> list[GeneratedQuestion]:
    """Validate LLM output one item at a time, dropping invalid/duplicate items.

    Raises ValueError when the top-level payload is not a JSON array.
    """
    if not isinstance(payload, list):
        raise ValueError("LLM output must be a JSON array")

    limit = clamp_max_questions(max_questions)
    validated: list[GeneratedQuestion] = []
    seen_prompts: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            logger.warning("Dropping non-object daily interview question")
            continue
        try:
            question = GeneratedQuestion.model_validate(item)
        except ValidationError as exc:
            logger.warning(
                "Dropping invalid daily interview question (%s errors)",
                exc.error_count(),
            )
            continue
        key = " ".join(question.prompt.split())
        if key in seen_prompts:
            logger.info("Dropping duplicate daily interview question")
            continue
        seen_prompts.add(key)
        validated.append(question)
        if len(validated) >= limit:
            break
    return validated


def build_questions_data(
    questions: list[GeneratedQuestion], target_date: date
) -> list[dict[str, Any]]:
    """Convert validated questions to the HITL ``register_run_and_questions`` shape."""
    expires_at = expires_at_for_date(target_date)
    questions_data: list[dict[str, Any]] = []
    for index, question in enumerate(questions, start=1):
        if question.type == "choice":
            choices = [
                {"value": f"c{choice_index}", "label": label}
                for choice_index, label in enumerate(question.choices or [], start=1)
            ]
            question_type = "select"
        else:
            choices = None
            question_type = "text"
        questions_data.append(
            {
                "question_key": f"q{index}",
                "question_type": question_type,
                "display_text": question.prompt,
                "choices": choices,
                "is_required": 0,
                "sequence": index - 1,
                "prompt": question.prompt,
                "context_json": {"reason": question.context},
                "expires_at": expires_at,
            }
        )
    return questions_data


def _answer_parts(raw_answer: Any) -> tuple[Any, Any]:
    if isinstance(raw_answer, dict):
        return raw_answer.get("value"), raw_answer.get("comment")
    return raw_answer, None


def _select_label(question: dict[str, Any], value: Any) -> str | None:
    choices = question.get("choices")
    if not isinstance(choices, list):
        return None
    for choice in choices:
        if isinstance(choice, dict):
            if choice.get("value") == value:
                label = choice.get("label")
                return str(label).strip() if label is not None else None
        elif choice == value:
            return str(choice).strip()
    return None


def format_answer_display(question: dict[str, Any], raw_answer: Any) -> str | None:
    """Format one stored HITL answer as human-readable text.

    Select answers map the stored choice value back to its label and append an
    optional comment with `` ／ ``. Text answers show the value body.
    """
    value, comment = _answer_parts(raw_answer)
    if value is None:
        return None
    if not isinstance(value, (str, int, float, bool)):
        return None
    value_text = str(value).strip()
    if not value_text:
        return None

    if question.get("question_type") == "select":
        label = _select_label(question, value)
        display = (label or value_text).strip()
        if not display:
            return None
        comment_text = (
            str(comment).strip() if comment is not None and str(comment).strip() else ""
        )
        if comment_text:
            return f"{display} ／ {comment_text}"
        return display

    return value_text


def collect_answered_pairs(
    questions: list[dict[str, Any]],
    raw_answers_by_question_key: dict[str, Any] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    """Return ``(question, formatted_answer)`` for answered non-empty questions."""
    pairs: list[tuple[dict[str, Any], str]] = []
    for question in questions:
        if question.get("status") != "answered":
            continue
        key = question.get("question_key")
        raw_answer = None
        if raw_answers_by_question_key is not None and key in raw_answers_by_question_key:
            raw_answer = raw_answers_by_question_key.get(key)
        else:
            raw_answer = question.get("answer")
        display = format_answer_display(question, raw_answer)
        if display:
            pairs.append((question, display))
    return pairs


def build_qa_lines(pairs: list[tuple[dict[str, Any], str]]) -> list[str]:
    """Build the markdown list lines appended under the daily interview header."""
    lines: list[str] = []
    for question, answer in pairs:
        prompt_text = str(
            question.get("prompt")
            or question.get("display_text")
            or question.get("title")
            or ""
        ).strip()
        lines.append(f"- 質問: {prompt_text}")
        lines.append(f"  - 回答: {answer}")
    return lines
