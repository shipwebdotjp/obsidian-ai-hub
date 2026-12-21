"""LLM prompt rendering, validation for the morning focus."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from obsidian_ai_hub.morning_focus.context import MorningFocusContext
from obsidian_ai_hub.morning_focus.models import MorningFocusSuggestion
from obsidian_ai_hub.utils import config, llm_client, prompt

logger = logging.getLogger(__name__)


class MorningFocusGenerationError(RuntimeError):
    """The LLM call or its output failed validation."""

    def __init__(self, message: str, *, reason: str = "llm_error") -> None:
        super().__init__(message)
        self.reason = reason


def build_system_prompt() -> str | None:
    """Read core guideline files from the primary vault (same as before)."""
    copilot_dir = Path(config.PRIMARY_VAULT_PATH) / "copilot"
    files_to_check = [
        copilot_dir / "AI_README.md",
        copilot_dir / "core" / "values.md",
        copilot_dir / "core" / "response_style.md",
        copilot_dir / "core" / "decision_policy.md",
        copilot_dir / "core" / "risk_tolerance.md",
        copilot_dir / "core" / "memory_rules.md",
    ]

    def get_substantial_lines(content: str) -> list[str]:
        lines = content.splitlines()
        in_frontmatter = False
        content_lines = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped == "---":
                in_frontmatter = not in_frontmatter
                continue
            if in_frontmatter:
                continue
            if stripped.startswith("#"):
                continue
            if stripped.startswith("<!--") or stripped.endswith("-->"):
                continue
            content_lines.append(line)
        return content_lines

    sections = []
    for f_path in files_to_check:
        if f_path.exists():
            try:
                content = f_path.read_text(encoding="utf-8")
                sub_lines = get_substantial_lines(content)
                if sub_lines:
                    sections.append(f"[{f_path.name}]\n" + "\n".join(sub_lines))
            except (OSError, UnicodeDecodeError) as exc:
                logger.warning("Error reading core guideline %s: %s", f_path.name, exc)

    if not sections:
        return None
    return (
        "You must strictly adhere to the following system instructions, guidelines and policies:\n\n"
        + "\n\n".join(sections)
    )


def parse_llm_json_response(response: str) -> Any:
    """Parse raw JSON, tolerating an enclosing Markdown code fence."""
    cleaned = (response or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 2:
            cleaned = "\n".join(
                lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]
            ).strip()
    return json.loads(cleaned)


def render_focus_prompt(context: MorningFocusContext) -> str:
    return prompt.render_prompt(
        config.MAKE_TODAY_TARGET_PROMPT_PATH,
        context.legacy_prompt_values(),
    )


def generate_suggestion(
    context: MorningFocusContext,
) -> MorningFocusSuggestion | None:
    """Call the LLM once and return a validated suggestion.

    Returns ``None`` when the model explicitly returns an empty suggestion
    (no useful focus for today). Invalid output or LLM failure raises
    :class:`MorningFocusGenerationError`; the caller must not write anything.
    """
    try:
        rendered = render_focus_prompt(context)
    except (OSError, KeyError, ValueError) as exc:
        logger.warning("Morning focus prompt render failed: %s", exc)
        raise MorningFocusGenerationError(
            f"Failed to render prompt: {exc}", reason="prompt_error"
        ) from exc

    try:
        response = llm_client.generate_llm_response(
            provider=config.MAKE_TODAY_TARGET_PROVIDER,
            model=config.MAKE_TODAY_TARGET_MODEL,
            prompt=rendered,
            max_tokens=4096,
            temperature=0.2,
            system_prompt=build_system_prompt(),
        )
    except Exception as exc:
        logger.warning("Morning focus LLM call failed: %s", type(exc).__name__)
        raise MorningFocusGenerationError(
            f"LLM call failed: {exc}", reason="llm_error"
        ) from exc

    try:
        parsed = parse_llm_json_response(response)
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Morning focus LLM returned invalid JSON: %s", exc)
        raise MorningFocusGenerationError(
            f"Invalid JSON from LLM: {exc}", reason="invalid_json"
        ) from exc

    if not isinstance(parsed, dict):
        raise MorningFocusGenerationError(
            "LLM output must be a JSON object", reason="invalid_json"
        )

    try:
        suggestion = MorningFocusSuggestion.model_validate(parsed)
    except Exception as exc:
        logger.warning("Morning focus LLM output invalid: %s", exc)
        raise MorningFocusGenerationError(
            f"Invalid LLM output: {exc}", reason="invalid_output"
        ) from exc

    if suggestion.is_empty:
        return None
    return suggestion
