"""Recognized morning-focus suggestion and rendering helpers."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FOCUS_MAX_CHARS = 160
REASON_MAX_CHARS = 240
QUESTION_MAX_CHARS = 160
ALTERNATIVE_MAX_CHARS = 160


def _collapse_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("must be a string")
    return re.sub(r"\s+", " ", value).strip()


class MorningFocusSuggestion(BaseModel):
    """Validated LLM output for one morning focus proposal."""

    model_config = ConfigDict(extra="ignore")

    focus: str = Field(default="", max_length=FOCUS_MAX_CHARS)
    reason: str = Field(default="", max_length=REASON_MAX_CHARS)
    question: str = Field(default="", max_length=QUESTION_MAX_CHARS)
    alternative: str = Field(default="", max_length=ALTERNATIVE_MAX_CHARS)

    @field_validator("focus", "reason", "question", "alternative", mode="before")
    @classmethod
    def _normalize_text(cls, value: Any) -> str:
        return _collapse_text(value)

    @model_validator(mode="after")
    def _validate_complete_suggestion(self) -> "MorningFocusSuggestion":
        if not self.focus:
            if self.reason or self.question or self.alternative:
                raise ValueError("focus is required when other fields are present")
            return self
        if not self.reason:
            raise ValueError("reason is required when focus is present")
        if not self.question:
            raise ValueError("question is required when focus is present")
        return self

    @property
    def is_empty(self) -> bool:
        return not self.focus

    def to_block_lines(self) -> list[str]:
        """Render the daily-note markdown block body (without markers)."""
        lines = [
            f"- おすすめ焦点: {self.focus}",
            f"  - 理由: {self.reason}",
            f"  - 問い: {self.question}",
        ]
        if self.alternative:
            lines.append(f"  - 軽い代替: {self.alternative}")
        return lines
