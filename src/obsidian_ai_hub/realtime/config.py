from __future__ import annotations

from dataclasses import dataclass

from obsidian_ai_hub.utils import config as app_config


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

    @property
    def api_key_configured(self) -> bool:
        return bool(self.api_key)

    @property
    def usable(self) -> bool:
        return self.enabled and self.api_key_configured and bool(self.model) and bool(self.voice)

    def validation_error(self) -> str | None:
        if self.speech_eagerness not in ("low", "medium", "high"):
            return "realtime.speech_eagerness must be low, medium, or high"
        if not (5 <= self.idle_timeout_s <= 60):
            return "realtime.idle_timeout_s must be between 5 and 60"
        if self.max_session_minutes <= 0:
            return "realtime.max_session_minutes must be positive"
        if not (0 <= self.max_queued_delegations <= 20):
            return "realtime.max_queued_delegations must be between 0 and 20"
        if not self.model:
            return "realtime.model must not be empty"
        if not self.voice:
            return "realtime.voice must not be empty"
        return None


def get_realtime_config() -> RealtimeConfig:
    return RealtimeConfig(
        enabled=bool(getattr(app_config, "REALTIME_ENABLED", True)),
        model=str(getattr(app_config, "REALTIME_MODEL", "gpt-live-1.2") or "").strip(),
        voice=str(getattr(app_config, "REALTIME_VOICE", "harema") or "").strip(),
        speech_eagerness=str(getattr(app_config, "REALTIME_SPEECH_EAGERNESS", "medium") or "medium").strip(),
        idle_timeout_s=int(getattr(app_config, "REALTIME_IDLE_TIMEOUT_S", 60) or 60),
        max_session_minutes=int(getattr(app_config, "REALTIME_MAX_SESSION_MINUTES", 60) or 60),
        max_queued_delegations=int(getattr(app_config, "REALTIME_MAX_QUEUED_DELEGATIONS", 4)),
        api_key=str(getattr(app_config, "OPENAI_API_KEY", "") or "").strip(),
    )
