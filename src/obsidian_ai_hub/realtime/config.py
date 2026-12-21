from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from obsidian_ai_hub.utils import config as app_config

from obsidian_ai_hub.realtime.defaults import (
    BACKCHANNEL_POLICY_OPTIONS,
    DEFAULT_ASSISTANT_NAME,
    DEFAULT_BACKCHANNEL_POLICY,
    DEFAULT_EXTRA,
    DEFAULT_IN_PROGRESS_SPEECH,
    DEFAULT_INTERRUPTION_POLICY,
    DEFAULT_PATIENCE,
    DEFAULT_SPEECH_PACE,
    DEFAULT_TONE,
    DEFAULT_USER_NAME,
    IDLE_TIMEOUT_MAX,
    IDLE_TIMEOUT_MIN,
    SPEECH_EAGERNESS_OPTIONS,
    SPEECH_PACE_OPTIONS,
)

INSTRUCTION_TEXT_LIMITS = {
    "assistant_name": 80,
    "user_name": 80,
    "tone": 2000,
    "interruption_policy": 2000,
    "patience": 2000,
    "in_progress_speech": 2000,
    "extra": 4000,
}


@dataclass(frozen=True)
class InstructionSettings:
    assistant_name: str = DEFAULT_ASSISTANT_NAME
    user_name: str = DEFAULT_USER_NAME
    tone: str = DEFAULT_TONE
    speech_pace: str = DEFAULT_SPEECH_PACE
    backchannel_policy: str = DEFAULT_BACKCHANNEL_POLICY
    interruption_policy: str = DEFAULT_INTERRUPTION_POLICY
    patience: str = DEFAULT_PATIENCE
    in_progress_speech: str = DEFAULT_IN_PROGRESS_SPEECH
    extra: str = DEFAULT_EXTRA

    def to_dict(self) -> dict[str, str]:
        return {
            "assistant_name": self.assistant_name,
            "user_name": self.user_name,
            "tone": self.tone,
            "speech_pace": self.speech_pace,
            "backchannel_policy": self.backchannel_policy,
            "interruption_policy": self.interruption_policy,
            "patience": self.patience,
            "in_progress_speech": self.in_progress_speech,
            "extra": self.extra,
        }


@dataclass(frozen=True)
class SessionSettings:
    voice: str
    speech_eagerness: str
    idle_timeout_s: int
    instructions: InstructionSettings


@dataclass(frozen=True)
class RealtimeConfig:
    enabled: bool
    model: str
    voice: str
    speech_eagerness: str
    idle_timeout_s: int
    max_session_minutes: int
    max_queued_delegations: int
    api_key: str
    video_enabled: bool = True
    ask_user_enabled: bool = True
    instructions: InstructionSettings = InstructionSettings()

    @property
    def api_key_configured(self) -> bool:
        return bool(self.api_key)

    @property
    def video_available(self) -> bool:
        return self.video_enabled and self.model == "gpt-live-1.2"

    @property
    def usable(self) -> bool:
        return self.enabled and self.api_key_configured and bool(self.model) and bool(self.voice)

    def validation_error(self) -> str | None:
        if self.speech_eagerness not in SPEECH_EAGERNESS_OPTIONS:
            return "realtime.speech_eagerness must be low, medium, or high"
        if not (IDLE_TIMEOUT_MIN <= self.idle_timeout_s <= IDLE_TIMEOUT_MAX):
            return "realtime.idle_timeout_s must be between 5 and 60"
        if self.max_session_minutes <= 0:
            return "realtime.max_session_minutes must be positive"
        if not (0 <= self.max_queued_delegations <= 20):
            return "realtime.max_queued_delegations must be between 0 and 20"
        if not self.model:
            return "realtime.model must not be empty"
        if not self.voice:
            return "realtime.voice must not be empty"
        return instruction_settings_error(self.instructions)


def instruction_settings_error(
    settings: InstructionSettings,
    prefix: str = "realtime.instructions",
) -> str | None:
    if settings.speech_pace not in SPEECH_PACE_OPTIONS:
        return f"{prefix}.speech_pace must be slow, normal, or fast"
    if settings.backchannel_policy not in BACKCHANNEL_POLICY_OPTIONS:
        return f"{prefix}.backchannel_policy must be none, moderate, frequent, or very_frequent"
    for field, limit in INSTRUCTION_TEXT_LIMITS.items():
        value = str(getattr(settings, field))
        if "\n" in value or "\r" in value:
            if field in ("assistant_name", "user_name"):
                return f"{prefix}.{field} must be a single line"
        if len(value) > limit:
            return f"{prefix}.{field} must be at most {limit} characters"
    return None


def _config_str(name: str, default: str) -> str:
    value = getattr(app_config, name, default)
    return str(value if value is not None else default).strip()


def get_realtime_config() -> RealtimeConfig:
    instructions = InstructionSettings(
        assistant_name=_config_str("REALTIME_INSTRUCTIONS_ASSISTANT_NAME", DEFAULT_ASSISTANT_NAME),
        user_name=_config_str("REALTIME_INSTRUCTIONS_USER_NAME", DEFAULT_USER_NAME),
        tone=_config_str("REALTIME_INSTRUCTIONS_TONE", DEFAULT_TONE),
        speech_pace=_config_str("REALTIME_INSTRUCTIONS_SPEECH_PACE", DEFAULT_SPEECH_PACE),
        backchannel_policy=_config_str(
            "REALTIME_INSTRUCTIONS_BACKCHANNEL_POLICY", DEFAULT_BACKCHANNEL_POLICY
        ),
        interruption_policy=_config_str(
            "REALTIME_INSTRUCTIONS_INTERRUPTION_POLICY", DEFAULT_INTERRUPTION_POLICY
        ),
        patience=_config_str("REALTIME_INSTRUCTIONS_PATIENCE", DEFAULT_PATIENCE),
        in_progress_speech=_config_str(
            "REALTIME_INSTRUCTIONS_IN_PROGRESS_SPEECH", DEFAULT_IN_PROGRESS_SPEECH
        ),
        extra=_config_str("REALTIME_INSTRUCTIONS_EXTRA", DEFAULT_EXTRA),
    )
    return RealtimeConfig(
        enabled=bool(getattr(app_config, "REALTIME_ENABLED", True)),
        model=str(getattr(app_config, "REALTIME_MODEL", "gpt-live-1.2") or "").strip(),
        voice=str(getattr(app_config, "REALTIME_VOICE", "harema") or "").strip(),
        speech_eagerness=str(getattr(app_config, "REALTIME_SPEECH_EAGERNESS", "medium") or "medium").strip(),
        idle_timeout_s=int(getattr(app_config, "REALTIME_IDLE_TIMEOUT_S", 60) or 60),
        max_session_minutes=int(getattr(app_config, "REALTIME_MAX_SESSION_MINUTES", 60) or 60),
        max_queued_delegations=int(getattr(app_config, "REALTIME_MAX_QUEUED_DELEGATIONS", 4)),
        api_key=str(getattr(app_config, "OPENAI_API_KEY", "") or "").strip(),
        video_enabled=bool(getattr(app_config, "REALTIME_VIDEO_ENABLED", True)),
        ask_user_enabled=bool(getattr(app_config, "REALTIME_ASK_USER_ENABLED", True)),
        instructions=instructions,
    )


def resolve_session_settings(
    cfg: RealtimeConfig,
    overrides: dict[str, Any] | None = None,
) -> SessionSettings:
    """Apply optional per-session overrides to the configured defaults.

    Explicit empty strings are preserved (they remove that prompt fragment);
    omitted or ``None`` values fall back to the config default.
    """
    overrides = overrides or {}

    voice = cfg.voice
    if overrides.get("voice") is not None:
        voice = str(overrides["voice"]).strip()
    if not voice:
        raise ValueError("voice must not be empty")

    eagerness = cfg.speech_eagerness
    if overrides.get("speech_eagerness") is not None:
        eagerness = str(overrides["speech_eagerness"]).strip()
    if eagerness not in SPEECH_EAGERNESS_OPTIONS:
        raise ValueError("speech_eagerness must be low, medium, or high")

    idle_timeout_s = cfg.idle_timeout_s
    if overrides.get("idle_timeout_s") is not None:
        raw_idle = overrides["idle_timeout_s"]
        if isinstance(raw_idle, bool):
            raise ValueError("idle_timeout_s must be an integer between 5 and 60")
        try:
            idle_timeout_s = int(raw_idle)
        except (TypeError, ValueError) as exc:
            raise ValueError("idle_timeout_s must be an integer between 5 and 60") from exc
    if not (IDLE_TIMEOUT_MIN <= idle_timeout_s <= IDLE_TIMEOUT_MAX):
        raise ValueError("idle_timeout_s must be between 5 and 60")

    instructions = cfg.instructions
    raw_instructions = overrides.get("instructions")
    if raw_instructions is not None:
        if not isinstance(raw_instructions, dict):
            raise ValueError("instructions must be an object")
        updates: dict[str, str] = {}
        for field in InstructionSettings.__dataclass_fields__:
            if field in raw_instructions and raw_instructions[field] is not None:
                updates[field] = str(raw_instructions[field]).strip()
        instructions = replace(instructions, **updates)

    error = instruction_settings_error(instructions, prefix="instructions")
    if error:
        raise ValueError(error)

    return SessionSettings(
        voice=voice,
        speech_eagerness=eagerness,
        idle_timeout_s=idle_timeout_s,
        instructions=instructions,
    )
