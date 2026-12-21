import os
import atexit
import json
import math
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional

import yaml

from obsidian_ai_hub.realtime import defaults as realtime_defaults

BASE_DIR = Path(__file__).resolve().parent.parent.parent.parent
IS_TEST_ENV = os.environ.get("ENV", "").lower() == "test"

_APP_ENV_VARS = [
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "TAVILY_API_KEY",
    "OPENCODE_API_KEY",
    "OPENCODE_SESSION_ID",
    "LINE_MESSAGING_TOKEN",
    "LINE_TARGET_ID",
    "LINE_TOKEN",
    "LINE_TARGET",
    "APPLE_CALENDAR_NAME",
    "OBSIDIAN_AI_HUB_API_TOKEN",
    "OBSIDIAN_AI_HUB_HOST",
    "OBSIDIAN_AI_HUB_PORT",
    "OBSIDIAN_AI_HUB_WEB_URL",
    "OBSIDIAN_AI_HUB_CORS_ORIGINS",
    "OPEN_WEB_UI_API_KEY",
    "OPEN_WEB_UI_BASE_URL",
    "AI_LOG_PATH",
    "OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT",
    "MEMORY_SQLITE_PATH",
    "SCREENSHOT_DIR",
    "LOCAL_MODEL_DIR",
    "VAULT_INDEX_SQLITE_PATH",
    "VAULT_INDEX_CHROMA_PATH",
    "RETRIEVAL_CHROMA_PATH",
    "RETRIEVAL_COLLECTION_NAME",
    "EMBEDDING_BASE_URL",
    "EMBEDDING_MODEL",
    "EMBEDDING_DIMENSION",
    "EMBEDDING_BATCH_SIZE",
    "EMBEDDING_TIMEOUT_SECONDS",
    "EMBEDDING_SERVER_BATCH_SIZE",
    "EMBEDDING_SERVER_DEVICE",
    "EMBEDDING_LOCAL_FILES_ONLY",
    "EMBEDDING_IDLE_UNLOAD_SECONDS",
    "EMBEDDING_QUERY_PREFIX",
    "EMBEDDING_DOCUMENT_PREFIX",
    "HUGGINGFACE_API_KEY",
    "MAKE_TODAY_TARGET_PROMPT_PATH",
    "DAILY_INTERVIEW_PROMPT_PATH",
    "REVIEW_DRAFT_PROMPT_PATH",
    "SUMMARIZE_DAY_PROMPT_PATH",
    "SUMMARIZE_WEEK_PROMPT_PATH",
    "SUMMARIZE_MONTH_PROMPT_PATH",
    "ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH",
    "ACTIVITY_PILOT_DIR",
    "ACTIVITY_EVIDENCE_DIR",
    "LINE_INBOX_SCAN_PROMPT_PATH",
    "MEMORY_EXTRACTOR_PROMPT_PATH",
    "PERSON_MEMORY_EXTRACTOR_PROMPT_PATH",
    "MEMORY_AGENT_CONVERSATION_PROMPT_PATH",
    "MEMORY_AGENT_CONVERSATION_ENABLED",
    "CANDIDATE_CONSOLIDATION_PROMPT_PATH",
    "MEMORY_RENDERER_PROMPT_PATH",
    "INBOX_TRANSCRIPT_CORRECTION_PROMPT_PATH",
    "INBOX_WEB_SUMMARY_PROMPT_PATH",
    "INBOX_CLASSIFICATION_PROMPT_PATH",
    "AI_PLANNER_PROMPT_PATH",
    "LLM_WORKFLOW_DESIGNER_PROMPT_PATH",
    "YOUTUBE_CHUNK_SUMMARY_PROMPT_PATH",
    "ALLOW_EXTERNAL_IN_TEST",
    "AGENT_PROVIDER",
    "AGENT_MODEL",
    "OBSIDIAN_AI_HUB_PLUGINS_DIR",
    "OBSIDIAN_AI_HUB_SKILLS_DIR",
    "HEALTHCARE_SQLITE_PATH",
    "HEALTHCARE_EXPORT_DIR",
    "HEALTHCARE_IMPORT_STAGING_DIR",
    "LINE_BRIDGE_DB_PATH",
    "POSTGRES_DB_URL",
    "AI_NEWS_BRIEF_DIR",
    "CODING_ORCHESTRATOR_PROVIDER",
    "CODING_ORCHESTRATOR_MODEL",
    "CODING_OPENCODE_CLI_PATH",
    "CODING_OPENCODE_MODEL",
    "CODING_OPENCODE_MODELS",
    "CODING_ACP_TURN_TIMEOUT_SECONDS",
    "IMAGE_GENERATION_OUTPUT_DIR",
    "IMAGE_GENERATION_INPUT_DIR",
    "IMAGE_GENERATION_BASE_URL",
    "IMAGE_GENERATION_API_KEY",
    "IMAGE_GENERATION_MODEL",
    "IMAGE_GENERATION_DEFAULT_SIZE",
    "IMAGE_GENERATION_DEFAULT_QUALITY",
    "IMAGE_GENERATION_MAX_COUNT",
    "IMAGE_GENERATION_MAX_INPUT_BYTES",
    "IMAGE_GENERATION_LOCK_LLM_QUALITY",
    "IMAGE_GENERATION_LLM_QUALITY",
    "REALTIME_ENABLED",
    "REALTIME_MODEL",
    "REALTIME_VOICE",
    "REALTIME_SPEECH_EAGERNESS",
    "REALTIME_IDLE_TIMEOUT_S",
    "REALTIME_MAX_SESSION_MINUTES",
    "REALTIME_MAX_QUEUED_DELEGATIONS",
    "REALTIME_VIDEO_ENABLED",
    "REALTIME_ASK_USER_ENABLED",
    "REALTIME_INSTRUCTIONS_ASSISTANT_NAME",
    "REALTIME_INSTRUCTIONS_USER_NAME",
    "REALTIME_INSTRUCTIONS_TONE",
    "REALTIME_INSTRUCTIONS_SPEECH_PACE",
    "REALTIME_INSTRUCTIONS_BACKCHANNEL_POLICY",
    "REALTIME_INSTRUCTIONS_INTERRUPTION_POLICY",
    "REALTIME_INSTRUCTIONS_PATIENCE",
    "REALTIME_INSTRUCTIONS_IN_PROGRESS_SPEECH",
    "REALTIME_INSTRUCTIONS_EXTRA",
    "TTS_ENABLED",
    "TTS_PROVIDER",
    "TTS_BASE_URL",
    "TTS_MODEL",
    "TTS_VOICE",
    "TTS_API_KEY",
    "TTS_ENGINE",
    "TTS_KOKORO_MODEL",
    "TTS_KOKORO_VOICE",
    "TTS_KOKORO_LANG_CODE",
    "TTS_IRODORI_MODEL",
    "TTS_IRODORI_REF_AUDIO",
    "TTS_IRODORI_REF_TEXT",
    "TTS_CACHE_DIR",
    "TTS_CACHE_MAX_BYTES",
    "TTS_FIRST_CHUNK_TIMEOUT_SECONDS",
    "TTS_REQUEST_TIMEOUT_SECONDS",
    "TTS_MAX_CHARS",
    "STT_ENABLED",
    "STT_PROVIDER",
    "STT_BASE_URL",
    "STT_MODEL",
    "STT_LANGUAGE",
    "STT_LOCAL_DEVICE",
    "STT_IDLE_UNLOAD_SECONDS",
    "STT_MAX_UPLOAD_BYTES",
    "STT_MAX_DURATION_SECONDS",
    "STT_REQUEST_TIMEOUT_SECONDS",
    "STT_API_KEY",
    "WEB_PUSH_VAPID_PUBLIC_KEY",
    "WEB_PUSH_VAPID_PRIVATE_KEY",
    "WEB_PUSH_VAPID_SUBJECT",
    "NTFY_URL",
    "NTFY_TOPIC",
    "NTFY_TOKEN",
]

if IS_TEST_ENV:
    for key in _APP_ENV_VARS:
        os.environ.pop(key, None)

    if not os.environ.get("OAIHUB_SKIP_DOTENV"):
        test_dotenv = BASE_DIR / ".env.test"
        if test_dotenv.exists():
            from dotenv import load_dotenv

            load_dotenv(str(test_dotenv), override=True)

    ALLOW_EXTERNAL_IN_TEST = os.environ.get("ALLOW_EXTERNAL_IN_TEST", "0").lower() in (
        "1",
        "true",
        "yes",
    )

    _test_workspace = tempfile.TemporaryDirectory(prefix="obsidian-ai-hub-test-")
    TEST_WORKSPACE = Path(_test_workspace.name)
    atexit.register(_test_workspace.cleanup)

    _custom_cfg = os.getenv("OAIHUB_CONFIG_YML_PATH")
    CONFIG_YML_PATH = (
        Path(_custom_cfg).expanduser()
        if _custom_cfg
        else (BASE_DIR / "config" / "config.test.yml")
    )
else:
    from dotenv import load_dotenv

    load_dotenv()
    ALLOW_EXTERNAL_IN_TEST = True
    _custom_cfg = os.getenv("OAIHUB_CONFIG_YML_PATH")
    CONFIG_YML_PATH = (
        Path(_custom_cfg).expanduser()
        if _custom_cfg
        else (BASE_DIR / "config" / "config.yml")
    )


# Read-only DSN for the external NEWS database (ai_news_reader).
POSTGRES_DB_URL = (os.getenv("POSTGRES_DB_URL") or "").strip()

# Optional path to the ai-news-brief-ja checkout used for star -> mark sync.
AI_NEWS_BRIEF_DIR = (os.getenv("AI_NEWS_BRIEF_DIR") or "").strip()


def ensure_external_allowed(context: str = ""):
    if IS_TEST_ENV and not ALLOW_EXTERNAL_IN_TEST:
        raise RuntimeError(
            f"External access blocked in test mode{': ' + context if context else ''}. "
            "Set ALLOW_EXTERNAL_IN_TEST=1 in .env.test to allow."
        )


def _load_yaml_config() -> dict:
    if not CONFIG_YML_PATH.exists():
        return {}

    with open(CONFIG_YML_PATH, "r", encoding="utf-8") as f:
        loaded = yaml.safe_load(f) or {}

    if not isinstance(loaded, dict):
        return {}

    return loaded


yaml_config = _load_yaml_config()


def _config_value(*keys, default=None):
    current = yaml_config
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return default if current is None else current


def _env_or_config(env_name: str, *config_keys, default=None):
    value = os.getenv(env_name)
    if value not in (None, ""):
        return value
    return _config_value(*config_keys, default=default)


def _bool_value(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def _required_path(env_name: str, *config_keys) -> Path:
    value = _env_or_config(env_name, *config_keys)
    if value in (None, ""):
        joined = ".".join(config_keys) if config_keys else env_name
        raise RuntimeError(f"Missing required configuration: {env_name} or {joined}")
    return Path(str(value)).expanduser()


def _optional_path(env_name: str, *config_keys):
    value = _env_or_config(env_name, *config_keys)
    if value in (None, ""):
        return None
    return Path(str(value)).expanduser()


def _config_optional_path(*config_keys):
    """Read a non-secret path from config.yml without an environment fallback."""
    value = _config_value(*config_keys)
    if value in (None, ""):
        return None
    return Path(str(value)).expanduser()


ACTIVITY_CAMERA_DEFAULT_DEVICE_NAME = "HD Pro Webcam C920"
ACTIVITY_CAMERA_DEFAULT_FACTS_DIR = (
    (TEST_WORKSPACE / "logs" / "activity_camera")
    if IS_TEST_ENV
    else (BASE_DIR / "logs" / "activity_camera")
)
ACTIVITY_CAMERA_PROVIDERS = ("ollama", "opencode_go", "none")


@dataclass(frozen=True)
class ActivityCameraDeviceConfig:
    name: str = ACTIVITY_CAMERA_DEFAULT_DEVICE_NAME
    index: Optional[int] = None


@dataclass(frozen=True)
class ActivityCameraInferenceConfig:
    enabled: bool = True
    provider: str = "ollama"
    model: str = "d3:4b"
    base_url: Optional[str] = None
    allow_external: bool = False
    prompt_version: str = "facts-v2"
    timeout_seconds: float = 180.0
    max_attempts: int = 2


@dataclass(frozen=True)
class ActivityPresenceConfig:
    enabled: bool = True
    interval_seconds: float = 30.0
    min_confidence: float = 0.5
    present_hold_seconds: float = 60.0
    absent_confirm_seconds: float = 60.0


@dataclass(frozen=True)
class ActivityCameraConfig:
    enabled: bool = False
    interval_seconds: float = 300.0
    warmup_frames: int = 2
    presence: ActivityPresenceConfig = field(default_factory=ActivityPresenceConfig)
    device: ActivityCameraDeviceConfig = field(default_factory=ActivityCameraDeviceConfig)
    inference: ActivityCameraInferenceConfig = field(
        default_factory=ActivityCameraInferenceConfig
    )
    facts_dir: Path = field(default_factory=lambda: ACTIVITY_CAMERA_DEFAULT_FACTS_DIR)


def _camera_bool(value, default: bool, label: str) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise ValueError(f"{label} must be a boolean")


def _camera_positive_number(value, default: float, label: str) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be positive")
    return number


def _camera_nonnegative_int(value, default: int, label: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def parse_activity_camera_config(
    raw,
    *,
    default_facts_dir: Path = ACTIVITY_CAMERA_DEFAULT_FACTS_DIR,
    base_dir: Path = BASE_DIR,
) -> ActivityCameraConfig:
    """Parse the ``activity_camera`` YAML section with strict validation."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("activity_camera must be a mapping")

    enabled = _camera_bool(raw.get("enabled"), False, "activity_camera.enabled")
    interval_seconds = _camera_positive_number(
        raw.get("interval_seconds"),
        300.0,
        "activity_camera.interval_seconds",
    )
    warmup_frames = _camera_nonnegative_int(
        raw.get("warmup_frames"), 2, "activity_camera.warmup_frames"
    )

    presence_raw = raw.get("presence")
    if presence_raw is None:
        presence_raw = {}
    if not isinstance(presence_raw, dict):
        raise ValueError("activity_camera.presence must be a mapping")
    presence_enabled = _camera_bool(
        presence_raw.get("enabled"), True, "activity_camera.presence.enabled"
    )
    presence_interval = _camera_positive_number(
        presence_raw.get("interval_seconds"),
        30.0,
        "activity_camera.presence.interval_seconds",
    )
    confidence_raw = presence_raw.get("min_confidence")
    if confidence_raw is None:
        presence_confidence = 0.5
    elif isinstance(confidence_raw, bool) or not isinstance(
        confidence_raw, (int, float)
    ):
        raise ValueError("activity_camera.presence.min_confidence must be a number")
    else:
        presence_confidence = float(confidence_raw)
        if not math.isfinite(presence_confidence) or not (
            0.0 <= presence_confidence <= 1.0
        ):
            raise ValueError(
                "activity_camera.presence.min_confidence must be between 0 and 1"
            )
    present_hold = _camera_positive_number(
        presence_raw.get("present_hold_seconds"),
        60.0,
        "activity_camera.presence.present_hold_seconds",
    )
    absent_confirm = _camera_positive_number(
        presence_raw.get("absent_confirm_seconds"),
        60.0,
        "activity_camera.presence.absent_confirm_seconds",
    )

    device_raw = raw.get("device")
    if device_raw is None:
        device_raw = {}
    if not isinstance(device_raw, dict):
        raise ValueError("activity_camera.device must be a mapping")
    device_index = device_raw.get("index")
    if device_index is not None:
        if (
            isinstance(device_index, bool)
            or not isinstance(device_index, int)
            or device_index < 0
        ):
            raise ValueError(
                "activity_camera.device.index must be a non-negative integer or null"
            )
    name_value = device_raw.get("name")
    device_name = (
        ACTIVITY_CAMERA_DEFAULT_DEVICE_NAME
        if name_value is None
        else name_value
    )
    if not isinstance(device_name, str):
        raise ValueError("activity_camera.device.name must be a string")
    if device_index is None and not device_name.strip():
        raise ValueError(
            "activity_camera.device requires a name pattern or an index"
        )

    inference_raw = raw.get("inference")
    if inference_raw is None:
        inference_raw = {}
    if not isinstance(inference_raw, dict):
        raise ValueError("activity_camera.inference must be a mapping")
    inference_enabled = _camera_bool(
        inference_raw.get("enabled"),
        True,
        "activity_camera.inference.enabled",
    )
    provider_value = inference_raw.get("provider")
    provider = "ollama" if provider_value is None else provider_value
    if not isinstance(provider, str):
        raise ValueError("activity_camera.inference.provider must be a string")
    provider = provider.strip().lower()
    if provider not in ACTIVITY_CAMERA_PROVIDERS:
        raise ValueError(
            "activity_camera.inference.provider must be one of: "
            + ", ".join(ACTIVITY_CAMERA_PROVIDERS)
        )
    default_model = "d3:4b" if provider == "ollama" else ""
    model_value = inference_raw.get("model")
    model = default_model if model_value is None else model_value
    if not isinstance(model, str):
        raise ValueError("activity_camera.inference.model must be a string")
    model = model.strip()
    if inference_enabled and provider != "none" and not model:
        raise ValueError(
            f"activity_camera.inference.model is required for provider {provider!r}"
        )
    base_url = inference_raw.get("base_url")
    if base_url is not None:
        if not isinstance(base_url, str):
            raise ValueError("activity_camera.inference.base_url must be a string")
        base_url = base_url.strip() or None
    allow_external = _camera_bool(
        inference_raw.get("allow_external"),
        False,
        "activity_camera.inference.allow_external",
    )
    prompt_version_value = inference_raw.get("prompt_version")
    prompt_version = (
        "facts-v2" if prompt_version_value is None else prompt_version_value
    )
    if not isinstance(prompt_version, str) or not prompt_version.strip():
        raise ValueError(
            "activity_camera.inference.prompt_version must be a non-empty string"
        )
    timeout_seconds = _camera_positive_number(
        inference_raw.get("timeout_seconds"),
        180.0,
        "activity_camera.inference.timeout_seconds",
    )
    max_attempts_value = inference_raw.get("max_attempts")
    max_attempts = 2 if max_attempts_value is None else max_attempts_value
    if (
        isinstance(max_attempts, bool)
        or not isinstance(max_attempts, int)
        or not 1 <= max_attempts <= 2
    ):
        raise ValueError(
            "activity_camera.inference.max_attempts must be 1 or 2"
        )

    storage_raw = raw.get("storage")
    if storage_raw is None:
        storage_raw = {}
    if not isinstance(storage_raw, dict):
        raise ValueError("activity_camera.storage must be a mapping")
    facts_dir_value = storage_raw.get("facts_dir")
    if isinstance(facts_dir_value, str):
        facts_dir_value = facts_dir_value.strip()
    if facts_dir_value in (None, ""):
        facts_dir = Path(default_facts_dir)
    elif isinstance(facts_dir_value, str):
        facts_dir = Path(facts_dir_value).expanduser()
        if not facts_dir.is_absolute():
            facts_dir = base_dir / facts_dir
    else:
        raise ValueError("activity_camera.storage.facts_dir must be a string")

    return ActivityCameraConfig(
        enabled=enabled,
        interval_seconds=interval_seconds,
        warmup_frames=warmup_frames,
        presence=ActivityPresenceConfig(
            enabled=presence_enabled,
            interval_seconds=presence_interval,
            min_confidence=presence_confidence,
            present_hold_seconds=present_hold,
            absent_confirm_seconds=absent_confirm,
        ),
        device=ActivityCameraDeviceConfig(name=device_name, index=device_index),
        inference=ActivityCameraInferenceConfig(
            enabled=inference_enabled,
            provider=provider,
            model=model,
            base_url=base_url,
            allow_external=allow_external,
            prompt_version=prompt_version.strip(),
            timeout_seconds=timeout_seconds,
            max_attempts=max_attempts,
        ),
        facts_dir=facts_dir,
    )


def _load_activity_camera_settings(raw_config) -> tuple[ActivityCameraConfig, Optional[str]]:
    if not isinstance(raw_config, dict):
        return ActivityCameraConfig(), None
    try:
        return (
            parse_activity_camera_config(raw_config.get("activity_camera")),
            None,
        )
    except ValueError as exc:
        return ActivityCameraConfig(), str(exc)


AiAccess = Literal["none", "read", "write"]
VaultRole = Optional[Literal["primary"]]


class VaultValidationError(ValueError):
    """Raised when Vault Registry configuration is invalid."""

    pass


@dataclass(frozen=True)
class VaultDescriptor:
    vault_id: str
    path: Path
    display_name: str
    role: VaultRole
    ai_access: AiAccess


@dataclass(frozen=True)
class TodoConfig:
    vault_id: str | None = None
    path: str = "moc/ToDo.md"


@dataclass(frozen=True)
class PrimaryVaultConfig:
    inbox: str = "inbox"
    daily: str = "daily"
    template: str = "template"
    knowledge: str = "copilot/knowledge"
    research: str = "research"
    activity: str = "activity"
    webclip: str = "webclip"
    people: str = "people"
    dashboard: str = "dashboard"


class VaultRegistry:
    def __init__(
        self,
        vaults: dict[str, VaultDescriptor],
        primary_config: PrimaryVaultConfig,
        todo_config: TodoConfig | None = None,
    ):
        self._vaults = dict(vaults)
        self._primary_config = primary_config
        self._todo_config = todo_config or TodoConfig()

    def get(self, vault_id: str) -> VaultDescriptor:
        if vault_id not in self._vaults:
            raise KeyError(f"Unknown vault ID: {vault_id}")
        return self._vaults[vault_id]

    def get_primary(self) -> VaultDescriptor:
        for v in self._vaults.values():
            if v.role == "primary":
                return v
        raise VaultValidationError("No primary vault found in registry")

    def list_vaults(self) -> list[VaultDescriptor]:
        return list(self._vaults.values())

    @property
    def primary_config(self) -> PrimaryVaultConfig:
        return self._primary_config

    @property
    def todo_config(self) -> TodoConfig:
        return self._todo_config


def validate_vault_registry(
    raw_config: dict,
    is_test_env: bool = False,
    test_workspace: Path | None = None,
) -> VaultRegistry:
    if not isinstance(raw_config, dict):
        raise VaultValidationError("Configuration must be a dictionary")

    raw_config_map = dict(raw_config)
    if is_test_env and (
        "vaults" not in raw_config_map or not raw_config_map.get("vaults")
    ):
        raw_config_map["vaults"] = {
            "main": {
                "path": "test_vaults/main",
                "display_name": "Test Personal",
                "role": "primary",
                "ai_access": "read",
            },
            "blog": {
                "path": "test_vaults/blog",
                "display_name": "Test Blog",
                "ai_access": "write",
            },
            "ai": {
                "path": "test_vaults/ai",
                "display_name": "Test AI Workspace",
                "ai_access": "write",
            },
        }

    if "vaults" not in raw_config_map:
        raise VaultValidationError(
            "Missing required 'vaults' configuration section in config.yml"
        )

    raw_vaults = raw_config_map.get("vaults")
    if not isinstance(raw_vaults, dict) or not raw_vaults:
        raise VaultValidationError("'vaults' section must be a non-empty dictionary")

    descriptors: dict[str, VaultDescriptor] = {}
    primary_count = 0

    for vault_id, raw_v in raw_vaults.items():
        if not isinstance(vault_id, str) or not vault_id.strip():
            raise VaultValidationError(f"Invalid vault ID: {vault_id!r}")
        vault_id = vault_id.strip()

        if not isinstance(raw_v, dict):
            raise VaultValidationError(
                f"Vault configuration for '{vault_id}' must be a dictionary"
            )

        path_raw = raw_v.get("path")
        if not path_raw:
            raise VaultValidationError(
                f"Vault '{vault_id}' is missing required field 'path'"
            )

        path_obj = Path(str(path_raw)).expanduser()
        if not path_obj.is_absolute() and is_test_env and test_workspace:
            path_obj = (test_workspace / path_obj).resolve()
            path_obj.mkdir(parents=True, exist_ok=True)
        else:
            path_obj = path_obj.resolve()

        if not path_obj.exists():
            raise VaultValidationError(
                f"Vault '{vault_id}' path does not exist: {path_obj}"
            )
        if not path_obj.is_dir():
            raise VaultValidationError(
                f"Vault '{vault_id}' path is not a directory: {path_obj}"
            )

        display_name = str(raw_v.get("display_name", "")).strip()
        if not display_name:
            raise VaultValidationError(
                f"Vault '{vault_id}' is missing required field 'display_name'"
            )

        ai_access = str(raw_v.get("ai_access", "")).strip().lower()
        if ai_access not in ("none", "read", "write"):
            raise VaultValidationError(
                f"Vault '{vault_id}' has invalid ai_access '{ai_access}'. "
                "Must be one of 'none', 'read', 'write'."
            )

        role_raw = raw_v.get("role")
        role: VaultRole = None
        if role_raw is not None:
            role_str = str(role_raw).strip().lower()
            if role_str == "primary":
                role = "primary"
                primary_count += 1
            elif role_str and role_str != "none":
                raise VaultValidationError(
                    f"Vault '{vault_id}' has invalid role '{role_raw}'"
                )

        descriptors[vault_id] = VaultDescriptor(
            vault_id=vault_id,
            path=path_obj,
            display_name=display_name,
            role=role,
            ai_access=ai_access,  # type: ignore
        )

    if "main" not in descriptors:
        raise VaultValidationError("Required vault 'main' is missing from 'vaults'")

    main_vault = descriptors["main"]
    if main_vault.role != "primary":
        raise VaultValidationError("Vault 'main' must have role: 'primary'")

    if primary_count != 1:
        raise VaultValidationError(
            f"Exactly one vault must have role: 'primary', found {primary_count}"
        )

    # Check for duplicate paths and nested paths
    paths = [(vid, desc.path) for vid, desc in descriptors.items()]
    for i in range(len(paths)):
        id_i, path_i = paths[i]
        for j in range(i + 1, len(paths)):
            id_j, path_j = paths[j]
            if path_i == path_j:
                raise VaultValidationError(
                    f"Vaults '{id_i}' and '{id_j}' share identical path: {path_i}"
                )
            if path_i.is_relative_to(path_j) or path_j.is_relative_to(path_i):
                raise VaultValidationError(
                    f"Vault paths for '{id_i}' ({path_i}) and '{id_j}' ({path_j}) are nested"
                )

    raw_primary = raw_config_map.get("primary_vault", {})
    if raw_primary is not None and not isinstance(raw_primary, dict):
        raise VaultValidationError("'primary_vault' section must be a dictionary")

    primary_cfg_dict = raw_primary or {}
    primary_config = PrimaryVaultConfig(
        inbox=str(primary_cfg_dict.get("inbox", "inbox")),
        daily=str(primary_cfg_dict.get("daily", "daily")),
        template=str(primary_cfg_dict.get("template", "template")),
        knowledge=str(primary_cfg_dict.get("knowledge", "copilot/knowledge")),
        research=str(primary_cfg_dict.get("research", "research")),
        activity=str(primary_cfg_dict.get("activity", "activity")),
        webclip=str(primary_cfg_dict.get("webclip", "webclip")),
        people=str(primary_cfg_dict.get("people", "people")),
        dashboard=str(primary_cfg_dict.get("dashboard", "dashboard")),
    )

    raw_todo = raw_config_map.get("todo", {})
    if raw_todo is not None and not isinstance(raw_todo, dict):
        raise VaultValidationError("'todo' section must be a dictionary")
    todo_dict = raw_todo or {}
    todo_vault_raw = todo_dict.get("vault_id")
    if todo_vault_raw is not None and not isinstance(todo_vault_raw, str):
        raise VaultValidationError("'todo.vault_id' must be a string")
    todo_vault_id = (todo_vault_raw or "").strip() or None
    if todo_vault_id is not None and todo_vault_id not in descriptors:
        raise VaultValidationError(
            f"'todo.vault_id' refers to unknown vault '{todo_vault_id}'"
        )
    if todo_vault_id is None:
        todo_vault_id = next(
            vid for vid, desc in descriptors.items() if desc.role == "primary"
        )
    todo_path_raw = todo_dict.get("path", "moc/ToDo.md")
    if not isinstance(todo_path_raw, str) or not todo_path_raw.strip():
        raise VaultValidationError("'todo.path' must be a non-empty string")
    todo_path_obj = Path(todo_path_raw.strip())
    if (
        todo_path_obj.is_absolute()
        or ".." in todo_path_obj.parts
        or "\x00" in todo_path_raw
        or todo_path_obj.suffix.lower() != ".md"
    ):
        raise VaultValidationError(
            "'todo.path' must be a Vault-relative .md path without '..'"
        )
    todo_config = TodoConfig(
        vault_id=todo_vault_id, path=todo_path_obj.as_posix()
    )

    return VaultRegistry(descriptors, primary_config, todo_config)


OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
OPENCODE_API_KEY = os.getenv("OPENCODE_API_KEY")
# OpenCode Go へ送るデフォルトのセッション識別子（会話 session_id 未指定時のフォールバック）。
# APIキー・個人情報・プロンプトは含めない。
# 環境変数 OPENCODE_SESSION_ID または config.yml の opencode_go.session_id で上書き可能。
OPENCODE_SESSION_ID = (
    str(
        _env_or_config(
            "OPENCODE_SESSION_ID",
            "opencode_go",
            "session_id",
            default="obsidian-ai-hub",
        )
    ).strip()
    or "obsidian-ai-hub"
)

# Vault Registry initialization
try:
    VAULT_REGISTRY = validate_vault_registry(
        yaml_config,
        is_test_env=IS_TEST_ENV,
        test_workspace=TEST_WORKSPACE if IS_TEST_ENV else None,
    )
    REGISTRY_ERROR = None
except VaultValidationError as exc:
    VAULT_REGISTRY = None
    REGISTRY_ERROR = str(exc)

if VAULT_REGISTRY is not None:
    PRIMARY_VAULT = VAULT_REGISTRY.get_primary()
    PRIMARY_VAULT_PATH = PRIMARY_VAULT.path
    VAULT_PATH = PRIMARY_VAULT_PATH
    INBOX_DIR_NAME = VAULT_REGISTRY.primary_config.inbox
    DAILY_DIR_NAME = VAULT_REGISTRY.primary_config.daily
    TEMPLATE_DIR_NAME = VAULT_REGISTRY.primary_config.template
    KNOWLEDGE_DIR_NAME = VAULT_REGISTRY.primary_config.knowledge
    RESEARCH_DIR_NAME = VAULT_REGISTRY.primary_config.research
    WEBCLIP_DIR_NAME = VAULT_REGISTRY.primary_config.webclip
    PEOPLE_DIR_NAME = VAULT_REGISTRY.primary_config.people
    DASHBOARD_DIR_NAME = VAULT_REGISTRY.primary_config.dashboard
    TODO_VAULT_ID = VAULT_REGISTRY.todo_config.vault_id or "main"
    TODO_NOTE_PATH = VAULT_REGISTRY.todo_config.path
else:
    PRIMARY_VAULT = None
    PRIMARY_VAULT_PATH = Path(".").expanduser()
    VAULT_PATH = PRIMARY_VAULT_PATH
    INBOX_DIR_NAME = "inbox"
    DAILY_DIR_NAME = "daily"
    TEMPLATE_DIR_NAME = "template"
    KNOWLEDGE_DIR_NAME = "copilot/knowledge"
    RESEARCH_DIR_NAME = "research"
    WEBCLIP_DIR_NAME = "webclip"
    PEOPLE_DIR_NAME = "people"
    DASHBOARD_DIR_NAME = "dashboard"
    TODO_VAULT_ID = "main"
    TODO_NOTE_PATH = "moc/ToDo.md"

DAILY_TEMPLATE_FILENAME = str(_config_value("files", "daily_note", default="daily.md"))
WEEKLY_TEMPLATE_FILENAME = str(
    _config_value("files", "weekly_template", default="Weekly Template.md")
)
MONTHLY_TEMPLATE_FILENAME = str(
    _config_value("files", "monthly_template", default="Monthly Template.md")
)
RESEARCH_CANDIDATE_THEME_LIST_FILENAME = str(
    _config_value(
        "files", "research_candidate_theme_list", default="リサーチ候補テーマリスト.md"
    )
)

INBOX_PATH = VAULT_PATH / INBOX_DIR_NAME
DAILY_PATH = VAULT_PATH / DAILY_DIR_NAME
TEMPLATE_PATH = VAULT_PATH / TEMPLATE_DIR_NAME / DAILY_TEMPLATE_FILENAME
WEBCLIP_PATH = VAULT_PATH / WEBCLIP_DIR_NAME
PEOPLE_PATH = VAULT_PATH / PEOPLE_DIR_NAME
DASHBOARD_DIR_NAME = str(_config_value("vault", "dashboard", default="dashboard"))
DASHBOARD_PATH = VAULT_PATH / DASHBOARD_DIR_NAME

SCREENSHOT_DIR = _optional_path("SCREENSHOT_DIR")
SCREENSHOT_PATH = (
    SCREENSHOT_DIR if SCREENSHOT_DIR is not None else (VAULT_PATH / "screenshots")
)
ACTIVITY_PATH = VAULT_PATH / "activity"
_ACTIVITY_PILOT_DIR_RAW = _optional_path(
    "ACTIVITY_PILOT_DIR", "activity", "pilot_dir"
)
if IS_TEST_ENV:
    ACTIVITY_PILOT_DIR = TEST_WORKSPACE / "logs" / "activity_pilot"
else:
    ACTIVITY_PILOT_DIR = _ACTIVITY_PILOT_DIR_RAW or (
        BASE_DIR / "logs" / "activity_pilot"
    )

ACTIVITY_CAMERA_CONFIG, ACTIVITY_CAMERA_CONFIG_ERROR = (
    _load_activity_camera_settings(yaml_config)
)
ACTIVITY_CAMERA_FACTS_DIR = ACTIVITY_CAMERA_CONFIG.facts_dir

_ACTIVITY_EVIDENCE_DIR_RAW = _optional_path(
    "ACTIVITY_EVIDENCE_DIR", "activity_evidence", "dir"
)
if IS_TEST_ENV:
    ACTIVITY_EVIDENCE_DIR = TEST_WORKSPACE / "logs" / "activity_evidence"
else:
    ACTIVITY_EVIDENCE_DIR = _ACTIVITY_EVIDENCE_DIR_RAW or (
        BASE_DIR / "logs" / "activity_evidence"
    )
ACTIVITY_EVIDENCE_ENABLED = _bool_value(
    _config_value("activity_evidence", "enabled", default=True),
    True,
)
try:
    _interpret_batch_raw = _config_value(
        "activity_interpretation", "batch_size", default=8
    )
    _interpret_batch = int(_interpret_batch_raw)
except (TypeError, ValueError):
    _interpret_batch = 8
ACTIVITY_INTERPRETATION_BATCH_SIZE = (
    _interpret_batch if 1 <= _interpret_batch <= 20 else 8
)
try:
    _interpret_max_tokens_raw = _config_value(
        "activity_interpretation", "max_tokens", default=16384
    )
    _interpret_max_tokens = int(_interpret_max_tokens_raw)
except (TypeError, ValueError):
    _interpret_max_tokens = 16384
ACTIVITY_INTERPRETATION_MAX_TOKENS = (
    _interpret_max_tokens
    if 1024 <= _interpret_max_tokens <= 32768
    else 16384
)
try:
    _seal_lag_raw = _config_value(
        "activity_interpretation", "seal_lag_seconds", default=300
    )
    _seal_lag = float(_seal_lag_raw)
except (TypeError, ValueError):
    _seal_lag = 300.0
ACTIVITY_SEGMENT_SEAL_LAG_SECONDS = (
    _seal_lag if _seal_lag > 0 and _seal_lag <= 3600 else 300.0
)

# Template for weekly notes
WEEKLY_TEMPLATE_PATH = DAILY_PATH / TEMPLATE_DIR_NAME / WEEKLY_TEMPLATE_FILENAME
# Template for monthly notes
MONTHLY_TEMPLATE_PATH = DAILY_PATH / TEMPLATE_DIR_NAME / MONTHLY_TEMPLATE_FILENAME
LOCAL_MODEL_DIR = _optional_path("LOCAL_MODEL_DIR")
LINE_TARGET_ID = os.getenv("LINE_TARGET_ID", "")
LINE_MESSAGING_TOKEN = os.getenv("LINE_MESSAGING_TOKEN", "")
APPLE_CALENDAR_NAME = os.getenv("APPLE_CALENDAR_NAME", "")

# Public base URL for the Web UI / API, used as the base for LINE notification
# deep links (e.g. Tailscale Serve https://aihub.tail744355.ts.net). Never
# contains secrets such as the API token.
OBSIDIAN_AI_HUB_WEB_URL = os.getenv("OBSIDIAN_AI_HUB_WEB_URL", "").rstrip("/")

# Web Push VAPID settings
WEB_PUSH_VAPID_PUBLIC_KEY = os.getenv("WEB_PUSH_VAPID_PUBLIC_KEY", "")
WEB_PUSH_VAPID_PRIVATE_KEY = os.getenv("WEB_PUSH_VAPID_PRIVATE_KEY", "")
WEB_PUSH_VAPID_SUBJECT = os.getenv("WEB_PUSH_VAPID_SUBJECT", "mailto:admin@example.com")

# ntfy notification settings. The topic is effectively a password on public
# ntfy.sh, so it is read from the environment and never returned by the API.
NTFY_URL = (os.getenv("NTFY_URL") or "").strip().rstrip("/") or "https://ntfy.sh"
NTFY_TOPIC = (os.getenv("NTFY_TOPIC") or "").strip()
NTFY_TOKEN = (os.getenv("NTFY_TOKEN") or "").strip()

# Open Web UI Knowledge Base Sync
OPEN_WEB_UI_BASE_URL = os.getenv("OPEN_WEB_UI_BASE_URL", "http://localhost:8080")
OPEN_WEB_UI_API_KEY = os.getenv("OPEN_WEB_UI_API_KEY", "")
KNOWLEDGE_SYNC_FOLDER = VAULT_PATH / KNOWLEDGE_DIR_NAME

# Vault Index Sync
VAULT_INDEX_COLLECTION_NAME = str(
    _config_value("vault_index", "collection_name", default="documents")
)
VAULT_INDEX_SQLITE_PATH = _optional_path(
    "VAULT_INDEX_SQLITE_PATH", "vault_index", "sqlite_path"
)
if VAULT_INDEX_SQLITE_PATH is None:
    VAULT_INDEX_SQLITE_PATH = BASE_DIR / "data" / "vault-index" / "search.sqlite"

VAULT_INDEX_CHROMA_PATH = _optional_path(
    "VAULT_INDEX_CHROMA_PATH", "vault_index", "chroma_path"
)
if VAULT_INDEX_CHROMA_PATH is None:
    VAULT_INDEX_CHROMA_PATH = BASE_DIR / "data" / "vault-index" / "chroma"


class VaultIndexStaleError(ValueError):
    """Raised when a vault's stored index was built for a different path."""

    pass


def vault_index_base_dir() -> Path:
    """Return the base directory holding per-vault index subdirectories.

    Derived from ``VAULT_INDEX_SQLITE_PATH`` so existing single-vault
    deployments keep their configured location as the parent:
    ``<base>/<vault_id>/search.sqlite`` and ``<base>/<vault_id>/chroma``.
    """
    sqlite = Path(str(VAULT_INDEX_SQLITE_PATH)).expanduser()
    return sqlite.parent


def vault_index_paths(vault_id: str) -> tuple[Path, Path]:
    """Return ``(sqlite_path, chroma_path)`` for *vault_id*."""
    base = vault_index_base_dir()
    return (base / vault_id / "search.sqlite", base / vault_id / "chroma")


def vault_index_identity_path(vault_id: str) -> Path:
    """Return the identity sidecar path recording which Vault path built an index."""
    base = vault_index_base_dir()
    return base / vault_id / "vault_identity.json"


def vault_index_lock_path(vault_id: str) -> Path:
    """Return the lock file serializing index updates for one Vault."""
    base = vault_index_base_dir()
    return base / vault_id / "index.lock"


def daily_note_lock_path(lock_key: str) -> Path:
    """Return the lock file serializing appends to one daily note."""
    base = vault_index_base_dir()
    return base / "daily-notes" / f"{lock_key}.lock"


def resolve_vault_descriptor(vault_id: str | None = None) -> VaultDescriptor:
    """Resolve a Vault descriptor from the registry.

    ``None`` resolves to the primary Vault. Raises ``VaultValidationError``
    when the registry is unavailable and ``KeyError`` for unknown IDs.
    """
    if VAULT_REGISTRY is None:
        raise VaultValidationError(
            f"Vault Registry is unavailable: {REGISTRY_ERROR or 'unknown error'}"
        )
    if vault_id is None:
        return VAULT_REGISTRY.get_primary()
    return VAULT_REGISTRY.get(str(vault_id))


def resolve_vault_ids(
    vault_ids: list[str] | tuple[str, ...] | None = None,
) -> list[str]:
    """Resolve requested Vault IDs, defaulting to all registry IDs in sorted order."""
    if VAULT_REGISTRY is None:
        raise VaultValidationError(
            f"Vault Registry is unavailable: {REGISTRY_ERROR or 'unknown error'}"
        )
    if vault_ids is None:
        return sorted(v.vault_id for v in VAULT_REGISTRY.list_vaults())
    resolved: list[str] = []
    for vid in vault_ids:
        resolved.append(VAULT_REGISTRY.get(str(vid)).vault_id)
    return resolved


def ensure_vault_registry() -> None:
    """Fail fast when the Vault Registry is invalid.

    CLI flows that read or write the primary Vault must call this first:
    without a valid registry the primary paths fall back to the current
    directory, and files would silently land in the wrong place.
    """
    if VAULT_REGISTRY is None:
        raise VaultValidationError(
            f"Vault Registry is invalid: {REGISTRY_ERROR or 'unknown error'}"
        )


# Generic retrieval index (first corpus: approved long-term memories).
# The embedding model is shared with the Vault index (EMBEDDING_MODEL); its
# name is stored as the model fingerprint in the retrieval catalog so a model
# change invalidates stale vectors.
RETRIEVAL_COLLECTION_NAME = str(
    _env_or_config(
        "RETRIEVAL_COLLECTION_NAME",
        "retrieval",
        "collection_name",
        default="retrieval_documents",
    )
    or "retrieval_documents"
)

RETRIEVAL_CHROMA_PATH = _optional_path(
    "RETRIEVAL_CHROMA_PATH", "retrieval", "chroma_path"
)
if RETRIEVAL_CHROMA_PATH is None:
    RETRIEVAL_CHROMA_PATH = BASE_DIR / "data" / "retrieval" / "chroma"

# Research Agent
RESEARCH_OUTPUT_DIR = VAULT_PATH / RESEARCH_DIR_NAME
RESEARCH_CANDIDATE_THEME_LIST_PATH = (
    RESEARCH_OUTPUT_DIR / RESEARCH_CANDIDATE_THEME_LIST_FILENAME
)
RESEARCH_VECTORSEARCH_DIR = str(
    _config_value("research", "vectorsearch_dir", default="")
)
RESEARCH_VECTORSEARCH_PYTHON = str(
    _config_value("research", "vectorsearch_python", default="")
)
RESEARCH_VECTORSEARCH_SCRIPT = str(
    _config_value("research", "vectorsearch_script", default="")
)
RESEARCH_VECTORSEARCH_MCP_SCRIPT = str(
    _config_value(
        "research", "vectorsearch_mcp_script", default="mcp_jw_publication_search.py"
    )
)
RESEARCH_DEFAULT_OUTPUT_STYLE = str(
    _config_value("research", "default_output_style", default="long")
)
RESEARCH_CONTEXT_LOOKBACK_DAYS = int(
    _config_value("research", "context", "lookback_days", default=7)
)
RESEARCH_CONTEXT_MAX_NOTES = int(
    _config_value("research", "context", "max_notes", default=3)
)
RESEARCH_GPT_RESEARCHER_RETRIEVER = str(
    _config_value(
        "research", "deep", "gpt_researcher", "retriever", default="tavily,mcp"
    )
)
RESEARCH_GPT_RESEARCHER_FAST_LLM = str(
    _config_value(
        "research", "deep", "gpt_researcher", "fast_llm", default="openai:gpt-5.6-terra"
    )
)
RESEARCH_GPT_RESEARCHER_SMART_LLM = str(
    _config_value(
        "research",
        "deep",
        "gpt_researcher",
        "smart_llm",
        default="openai:gpt-5.6-terra",
    )
)
RESEARCH_GPT_RESEARCHER_STRATEGIC_LLM = str(
    _config_value(
        "research",
        "deep",
        "gpt_researcher",
        "strategic_llm",
        default="openai:gpt-5.6-terra",
    )
)
RESEARCH_GPT_RESEARCHER_EMBEDDING = str(
    _config_value(
        "research",
        "deep",
        "gpt_researcher",
        "embedding",
        default="huggingface:cl-nagoya/ruri-v3-70m",
    )
)
RESEARCH_GPT_RESEARCHER_SMART_TOKEN_LIMIT = str(
    _config_value(
        "research", "deep", "gpt_researcher", "smart_token_limit", default=16000
    )
)
RESEARCH_GPT_RESEARCHER_BROWSE_CHUNK_MAX_LENGTH = str(
    _config_value(
        "research", "deep", "gpt_researcher", "browse_chunk_max_length", default=8192
    )
)
RESEARCH_GPT_RESEARCHER_LANGUAGE = str(
    _config_value("research", "deep", "gpt_researcher", "language", default="japanese")
)
RESEARCH_GPT_RESEARCHER_LAST30DAYS_MCP_BIN = str(
    _config_value(
        "research", "deep", "gpt_researcher", "last30days_mcp_bin", default=""
    )
)
RESEARCH_GPT_RESEARCHER_MCP_KNOWLEDGE_SEARCH_ENABLED = _bool_value(
    _config_value(
        "research", "deep", "gpt_researcher", "mcp", "my_knowledge_search", default=True
    ),
    True,
)
RESEARCH_GPT_RESEARCHER_MCP_LAST30DAYS_ENABLED = _bool_value(
    _config_value(
        "research", "deep", "gpt_researcher", "mcp", "last30days", default=True
    ),
    True,
)


def _load_gpt_researcher_llm_kwargs() -> dict | None:
    """Load ``research.deep.gpt_researcher.llm_kwargs`` as a JSON-serializable map.

    The value is forwarded to GPT Researcher through the ``LLM_KWARGS``
    environment variable (JSON-encoded) while a deep research run executes.
    ``{"temperature": null}`` omits the temperature parameter from OpenAI
    requests for every LLM role, which GPT-6 requires when reasoning is
    configured. A non-map or non-JSON-serializable value fails fast here so
    a misconfiguration never reaches the API as a silent empty report.
    """
    raw = _config_value("research", "deep", "gpt_researcher", "llm_kwargs")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RuntimeError(
            "Invalid configuration: research.deep.gpt_researcher.llm_kwargs "
            f"must be a mapping, got {type(raw).__name__}"
        )
    try:
        import json as _json

        _json.dumps(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "Invalid configuration: research.deep.gpt_researcher.llm_kwargs "
            f"must be JSON-serializable: {exc}"
        ) from exc
    return dict(raw)


RESEARCH_GPT_RESEARCHER_LLM_KWARGS = _load_gpt_researcher_llm_kwargs()

MAKE_TODAY_TARGET_PROVIDER = str(
    _config_value("llm", "make_today_target", "provider", default="ollama")
)
MAKE_TODAY_TARGET_MODEL = str(
    _config_value("llm", "make_today_target", "model", default="gemma4:e4b")
)
MAKE_TODAY_TARGET_PROMPT_PATH = _optional_path(
    "MAKE_TODAY_TARGET_PROMPT_PATH", "llm", "make_today_target", "prompt_path"
)
if MAKE_TODAY_TARGET_PROMPT_PATH is None:
    MAKE_TODAY_TARGET_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "make_today_target.md"
    )

# Daily interview questions fall back to the make_today_target LLM when not
# explicitly configured under daily_interview.
_DAILY_INTERVIEW_PROVIDER_RAW = _config_value("daily_interview", "provider")
DAILY_INTERVIEW_PROVIDER = (
    str(_DAILY_INTERVIEW_PROVIDER_RAW).strip()
    if _DAILY_INTERVIEW_PROVIDER_RAW not in (None, "")
    else MAKE_TODAY_TARGET_PROVIDER
)
_DAILY_INTERVIEW_MODEL_RAW = _config_value("daily_interview", "model")
DAILY_INTERVIEW_MODEL = (
    str(_DAILY_INTERVIEW_MODEL_RAW).strip()
    if _DAILY_INTERVIEW_MODEL_RAW not in (None, "")
    else MAKE_TODAY_TARGET_MODEL
)
try:
    DAILY_INTERVIEW_MAX_QUESTIONS = int(
        _config_value("daily_interview", "max_questions", default=3)
    )
except (TypeError, ValueError):
    DAILY_INTERVIEW_MAX_QUESTIONS = 3
DAILY_INTERVIEW_MAX_QUESTIONS = max(1, min(3, DAILY_INTERVIEW_MAX_QUESTIONS))
DAILY_INTERVIEW_PROMPT_PATH = _optional_path(
    "DAILY_INTERVIEW_PROMPT_PATH", "daily_interview", "prompt_path"
)
if DAILY_INTERVIEW_PROMPT_PATH is None:
    DAILY_INTERVIEW_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "daily_interview_questions.md"
    )

# Weekly review drafts use the same LLM as the existing daily/weekly summaries
# unless explicitly overridden.
REVIEW_DRAFT_PROVIDER = str(
    _config_value("llm", "review_draft", "provider", default=MAKE_TODAY_TARGET_PROVIDER)
)
REVIEW_DRAFT_MODEL = str(
    _config_value("llm", "review_draft", "model", default=MAKE_TODAY_TARGET_MODEL)
)
REVIEW_DRAFT_PROMPT_PATH = _optional_path(
    "REVIEW_DRAFT_PROMPT_PATH", "llm", "review_draft", "prompt_path"
)
if REVIEW_DRAFT_PROMPT_PATH is None:
    REVIEW_DRAFT_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "review_draft.md"


# Weekly check-in questions use the review-draft LLM unless explicitly overridden.
COACH_CHECKIN_PROVIDER = str(
    _config_value("llm", "coach_checkin", "provider", default=REVIEW_DRAFT_PROVIDER)
)
COACH_CHECKIN_MODEL = str(
    _config_value("llm", "coach_checkin", "model", default=REVIEW_DRAFT_MODEL)
)
COACH_CHECKIN_PROMPT_PATH = _optional_path(
    "COACH_CHECKIN_PROMPT_PATH", "llm", "coach_checkin", "prompt_path"
)
if COACH_CHECKIN_PROMPT_PATH is None:
    COACH_CHECKIN_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "coach_weekly_checkin.md"
    )


SUMMARIZE_DAY_PROMPT_PATH = _optional_path(
    "SUMMARIZE_DAY_PROMPT_PATH", "llm", "summarize_day", "prompt_path"
)
if SUMMARIZE_DAY_PROMPT_PATH is None:
    SUMMARIZE_DAY_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "summarize_day.md"

SUMMARIZE_WEEK_PROMPT_PATH = _optional_path(
    "SUMMARIZE_WEEK_PROMPT_PATH", "llm", "summarize_week", "prompt_path"
)
if SUMMARIZE_WEEK_PROMPT_PATH is None:
    SUMMARIZE_WEEK_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "summarize_week.md"

SUMMARIZE_MONTH_PROMPT_PATH = _optional_path(
    "SUMMARIZE_MONTH_PROMPT_PATH", "llm", "summarize_month", "prompt_path"
)
if SUMMARIZE_MONTH_PROMPT_PATH is None:
    SUMMARIZE_MONTH_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "summarize_month.md"

ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH = _optional_path(
    "ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH",
    "llm",
    "activity_segment_interpretation",
    "prompt_path",
)
if ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH is None:
    ACTIVITY_SEGMENT_INTERPRETATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "activity_segment_interpretation.md"
    )

INBOX_AUDIO_CORRECTION_PROVIDER = str(
    _config_value("llm", "inbox_audio_correction", "provider", default="ollama")
)
INBOX_AUDIO_CORRECTION_MODEL = str(
    _config_value(
        "llm", "inbox_audio_correction", "model", default="gpt-oss:120b-cloud"
    )
)

LINE_INBOX_SCAN_PROVIDER = str(
    _config_value(
        "llm", "line_inbox_scan", "provider", default=MAKE_TODAY_TARGET_PROVIDER
    )
)
LINE_INBOX_SCAN_MODEL = str(
    _config_value("llm", "line_inbox_scan", "model", default=MAKE_TODAY_TARGET_MODEL)
)
LINE_INBOX_SCAN_PROMPT_PATH = _optional_path(
    "LINE_INBOX_SCAN_PROMPT_PATH", "llm", "line_inbox_scan", "prompt_path"
)
if LINE_INBOX_SCAN_PROMPT_PATH is None:
    LINE_INBOX_SCAN_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "line_scan.md"

INBOX_WEB_SUMMARY_PROVIDER = str(
    _config_value("llm", "inbox_web_summary", "provider", default="openai")
)
INBOX_WEB_SUMMARY_MODEL = str(
    _config_value("llm", "inbox_web_summary", "model", default="gpt-5.4")
)
INBOX_WEB_SUMMARY_PROMPT_PATH = _config_optional_path(
    "llm", "inbox_web_summary", "prompt_path"
)
if INBOX_WEB_SUMMARY_PROMPT_PATH is None:
    INBOX_WEB_SUMMARY_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "inbox_web_summary.md"
    )

YOUTUBE_TRANSCRIPT_LANGUAGES = _config_value(
    "youtube", "transcript_languages", default=["ja", "en"]
)
if not isinstance(YOUTUBE_TRANSCRIPT_LANGUAGES, list):
    YOUTUBE_TRANSCRIPT_LANGUAGES = ["ja", "en"]
YOUTUBE_TRANSCRIPT_LANGUAGES = [
    str(language) for language in YOUTUBE_TRANSCRIPT_LANGUAGES
]
YOUTUBE_WHISPER_MODEL = str(_config_value("youtube", "whisper_model", default="medium"))
YOUTUBE_SUMMARY_CHUNK_CHARS = int(
    _config_value("youtube", "summary_chunk_chars", default=12000)
)
YOUTUBE_CHUNK_SUMMARY_PROMPT_PATH = _config_optional_path(
    "llm", "inbox_youtube_chunk_summary", "prompt_path"
)
if YOUTUBE_CHUNK_SUMMARY_PROMPT_PATH is None:
    YOUTUBE_CHUNK_SUMMARY_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "inbox_youtube_chunk_summary.md"
    )

INBOX_CLASSIFICATION_PROVIDER = str(
    _config_value("llm", "inbox_classification", "provider", default="openai")
)
INBOX_CLASSIFICATION_MODEL = str(
    _config_value("llm", "inbox_classification", "model", default="gpt-5.4")
)
INBOX_CLASSIFICATION_PROMPT_PATH = _config_optional_path(
    "llm", "inbox_classification", "prompt_path"
)
if INBOX_CLASSIFICATION_PROMPT_PATH is None:
    INBOX_CLASSIFICATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "inbox_classification.md"
    )

INBOX_TRANSCRIPT_CORRECTION_PROMPT_PATH = _optional_path(
    "INBOX_TRANSCRIPT_CORRECTION_PROMPT_PATH",
    "llm",
    "inbox_transcript_correction",
    "prompt_path",
)
if INBOX_TRANSCRIPT_CORRECTION_PROMPT_PATH is None:
    INBOX_TRANSCRIPT_CORRECTION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "inbox_transcript_correction.md"
    )

RESEARCH_THEME_GENERATION_PROVIDER = str(
    _config_value("llm", "research", "theme_generation", "provider", default="openai")
)
RESEARCH_THEME_GENERATION_MODEL = str(
    _config_value("llm", "research", "theme_generation", "model", default="gpt-5.4")
)
RESEARCH_THEME_GENERATION_PROMPT_PATH = _config_optional_path(
    "llm", "research", "theme_generation", "prompt_path"
)
if RESEARCH_THEME_GENERATION_PROMPT_PATH is None:
    RESEARCH_THEME_GENERATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_theme_generation.md"
    )

RESEARCH_ROUTER_PROVIDER = str(
    _config_value("llm", "research", "router", "provider", default="openai")
)
RESEARCH_ROUTER_MODEL = str(
    _config_value("llm", "research", "router", "model", default="gpt-5.4")
)
RESEARCH_ROUTER_PROMPT_PATH = _config_optional_path(
    "llm", "research", "router", "prompt_path"
)
if RESEARCH_ROUTER_PROMPT_PATH is None:
    RESEARCH_ROUTER_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "research_router.md"

RESEARCH_INTERNAL_PROVIDER = str(
    _config_value("llm", "research", "internal", "provider", default="openai")
)
RESEARCH_INTERNAL_MODEL = str(
    _config_value("llm", "research", "internal", "model", default="gpt-5.4")
)
RESEARCH_INTERNAL_PROMPT_PATH = _config_optional_path(
    "llm", "research", "internal", "prompt_path"
)
if RESEARCH_INTERNAL_PROMPT_PATH is None:
    RESEARCH_INTERNAL_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_internal.md"
    )

RESEARCH_WEB_PROVIDER = str(
    _config_value("llm", "research", "web", "provider", default="openai")
)
RESEARCH_WEB_MODEL = str(
    _config_value("llm", "research", "web", "model", default="gpt-5.4")
)
RESEARCH_WEB_PROMPT_PATH = _config_optional_path(
    "llm", "research", "web", "prompt_path"
)
if RESEARCH_WEB_PROMPT_PATH is None:
    RESEARCH_WEB_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "research_web.md"

RESEARCH_DEEP_PROMPT_PATH = _config_optional_path(
    "llm", "research", "deep", "prompt_path"
)
if RESEARCH_DEEP_PROMPT_PATH is None:
    RESEARCH_DEEP_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "research_deep.md"

RESEARCH_DEEP_ROLE_PROMPT_PATH = _config_optional_path(
    "llm", "research", "deep", "role_prompt_path"
)
if RESEARCH_DEEP_ROLE_PROMPT_PATH is None:
    RESEARCH_DEEP_ROLE_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_deep_role.md"
    )

RESEARCH_PROJECT_PROMPT_PATH = _config_optional_path(
    "llm", "research", "project", "prompt_path"
)
if RESEARCH_PROJECT_PROMPT_PATH is None:
    RESEARCH_PROJECT_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_project.md"
    )

RESEARCH_PROJECT_DEEP_PROMPT_PATH = _config_optional_path(
    "llm", "research", "project", "deep_prompt_path"
)
if RESEARCH_PROJECT_DEEP_PROMPT_PATH is None:
    RESEARCH_PROJECT_DEEP_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_project_deep.md"
    )

RESEARCH_TITLE_GENERATION_PROVIDER = str(
    _config_value("llm", "research", "title_generation", "provider", default="openai")
)
RESEARCH_TITLE_GENERATION_MODEL = str(
    _config_value("llm", "research", "title_generation", "model", default="gpt-5.4")
)
RESEARCH_TITLE_PROMPT_PATH = _config_optional_path(
    "llm", "research", "title_generation", "prompt_path"
)
if RESEARCH_TITLE_PROMPT_PATH is None:
    RESEARCH_TITLE_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "research_title.md"

RESEARCH_QUERY_GENERATION_PROVIDER = str(
    _config_value("llm", "research", "query_generation", "provider", default="openai")
)
RESEARCH_QUERY_GENERATION_MODEL = str(
    _config_value("llm", "research", "query_generation", "model", default="gpt-5.4")
)
RESEARCH_QUERY_GENERATION_PROMPT_PATH = _config_optional_path(
    "llm", "research", "query_generation", "prompt_path"
)
if RESEARCH_QUERY_GENERATION_PROMPT_PATH is None:
    RESEARCH_QUERY_GENERATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "research_query_generation.md"
    )

AI_PLANNER_PROVIDER = str(
    _config_value("llm", "planner", "provider", default="opencode_go")
)
AI_PLANNER_MODEL = str(_config_value("llm", "planner", "model", default="gpt-5.6-luna"))
AI_PLANNER_PROMPT_PATH = _config_optional_path("llm", "planner", "prompt_path")
if AI_PLANNER_PROMPT_PATH is None:
    AI_PLANNER_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "ai_planner.md"

# Workflow Designer LLM config (must be explicitly set in llm.workflow_designer)
LLM_WORKFLOW_DESIGNER_PROVIDER_RAW = _config_value(
    "llm", "workflow_designer", "provider"
)
LLM_WORKFLOW_DESIGNER_PROVIDER = (
    str(LLM_WORKFLOW_DESIGNER_PROVIDER_RAW).strip()
    if LLM_WORKFLOW_DESIGNER_PROVIDER_RAW not in (None, "")
    else None
)

LLM_WORKFLOW_DESIGNER_MODEL_RAW = _config_value("llm", "workflow_designer", "model")
LLM_WORKFLOW_DESIGNER_MODEL = (
    str(LLM_WORKFLOW_DESIGNER_MODEL_RAW).strip()
    if LLM_WORKFLOW_DESIGNER_MODEL_RAW not in (None, "")
    else None
)

LLM_WORKFLOW_DESIGNER_PROMPT_PATH = _config_optional_path(
    "llm", "workflow_designer", "prompt_path"
)
if LLM_WORKFLOW_DESIGNER_PROMPT_PATH is None:
    LLM_WORKFLOW_DESIGNER_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "workflow_designer.md"
    )

# AI Agent default provider/model (used when agent has no provider/model set)
AGENT_PROVIDER = str(
    _env_or_config("AGENT_PROVIDER", "llm", "agent", "provider", default="openai")
)
AGENT_MODEL = str(
    _env_or_config("AGENT_MODEL", "llm", "agent", "model", default="gpt-5.6-terra")
)

# AI Agent session title generation LLM config & prompt
AGENT_TITLE_GENERATION_PROVIDER = str(
    _config_value("llm", "agent_title_generation", "provider", default="openai")
)
AGENT_TITLE_GENERATION_MODEL = str(
    _config_value("llm", "agent_title_generation", "model", default="gpt-5.4-mini")
)
AGENT_TITLE_PROMPT_PATH = _config_optional_path(
    "llm", "agent_title_generation", "prompt_path"
)
if AGENT_TITLE_PROMPT_PATH is None:
    AGENT_TITLE_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "agent_title.md"

# Coding Orchestrator & CLI config
CODING_ORCHESTRATOR_PROVIDER = str(
    _env_or_config(
        "CODING_ORCHESTRATOR_PROVIDER",
        "coding",
        "orchestrator",
        "provider",
        default="openai",
    )
)
CODING_ORCHESTRATOR_MODEL = str(
    _env_or_config(
        "CODING_ORCHESTRATOR_MODEL",
        "coding",
        "orchestrator",
        "model",
        default="gpt-5.6-terra",
    )
)
CODING_OPENCODE_CLI_PATH = str(
    _env_or_config(
        "CODING_OPENCODE_CLI_PATH", "coding", "cli", "opencode_path", default="opencode"
    )
)
CODING_OPENCODE_MODEL = str(
    _env_or_config(
        "CODING_OPENCODE_MODEL",
        "coding",
        "acp",
        "opencode_model",
        default="opencode-go/muse-spark-1.3-contributor",
    )
)


def _load_coding_acp_turn_timeout() -> float:
    raw = _env_or_config(
        "CODING_ACP_TURN_TIMEOUT_SECONDS",
        "coding",
        "acp",
        "turn_timeout_seconds",
        default=7200.0,
    )
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Invalid configuration for CODING_ACP_TURN_TIMEOUT_SECONDS / "
            f"coding.acp.turn_timeout_seconds: expected positive number, got {raw!r}"
        ) from exc
    if val <= 0:
        raise RuntimeError(
            f"Invalid configuration for CODING_ACP_TURN_TIMEOUT_SECONDS / "
            f"coding.acp.turn_timeout_seconds: must be greater than 0, got {val}"
        )
    return val


CODING_ACP_TURN_TIMEOUT_SECONDS = _load_coding_acp_turn_timeout()


def _parse_coding_model_list(raw: object) -> list[str]:
    if isinstance(raw, str):
        items = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        return []
    seen: list[str] = []
    for item in items:
        name = str(item or "").strip()
        if name and name not in seen:
            seen.append(name)
    return seen


def get_available_coding_models() -> list[str]:
    """Return the config-derived allowlist of OpenCode models.

    Sources: ``CODING_OPENCODE_MODELS`` env (comma-separated) or
    ``coding.acp.opencode_models`` list in config.yml. Falls back to
    ``[CODING_OPENCODE_MODEL]`` so legacy single-model configs keep working.
    Free-form user input is never accepted; callers must validate
    membership in this list.
    """
    env_raw = os.getenv("CODING_OPENCODE_MODELS")
    models = _parse_coding_model_list(env_raw) if env_raw not in (None, "") else []
    if not models:
        models = _parse_coding_model_list(
            _config_value("coding", "acp", "opencode_models", default=[])
        )
    if not models:
        models = _parse_coding_model_list(CODING_OPENCODE_MODEL)
    return models


def resolve_coding_model(candidate: object) -> str:
    """Return ``candidate`` if it is in the allowlist, else raise ValueError."""
    name = str(candidate or "").strip()
    if name in get_available_coding_models():
        return name
    raise ValueError(
        f"Unknown coding model '{candidate}'. "
        "Choose one of the models configured in coding.acp.opencode_models."
    )


def resolve_effective_coding_model(session_value: object) -> str:
    """Return the session model when allowlisted, else the default.

    Legacy sessions store NULL/unknown values; they fall back to
    ``CODING_OPENCODE_MODEL`` for backward compatibility.
    """
    name = str(session_value or "").strip()
    if name and name in get_available_coding_models():
        return name
    default = (CODING_OPENCODE_MODEL or "").strip()
    if default:
        return default
    models = get_available_coding_models()
    if not models:
        raise ValueError("No coding models are configured.")
    return models[0]


# Providers accepted by the orchestrator LLM (mirrors create_langchain_llm).
CODING_ORCHESTRATOR_PROVIDERS = ("openai", "gemini", "ollama", "local", "opencode_go")


def get_available_orchestrator_providers() -> list[str]:
    """Return the allowlist of providers selectable for the orchestrator LLM."""
    return list(CODING_ORCHESTRATOR_PROVIDERS)


def resolve_orchestrator_provider(candidate: object) -> str:
    """Return ``candidate`` if it is a supported provider, else raise ValueError."""
    name = str(candidate or "").strip()
    if name in get_available_orchestrator_providers():
        return name
    raise ValueError(
        f"Unknown orchestrator provider '{candidate}'. "
        f"Choose one of: {', '.join(get_available_orchestrator_providers())}."
    )


def resolve_orchestrator_model(candidate: object) -> str:
    """Return the trimmed non-empty orchestrator model name, else raise ValueError.

    Orchestrator models are provider-specific and not allowlisted (unlike the
    OpenCode worker models), so only emptiness is rejected here.
    """
    name = str(candidate or "").strip()
    if not name:
        raise ValueError("Orchestrator model must not be empty.")
    return name


def resolve_effective_coding_orchestrator(
    session_provider: object, session_model: object
) -> tuple[str, str]:
    """Resolve the per-session orchestrator provider/model.

    Each field falls back to the config default independently when the session
    value is unset, so sessions without an override use
    ``CODING_ORCHESTRATOR_PROVIDER`` / ``CODING_ORCHESTRATOR_MODEL``.
    """
    provider = str(session_provider or "").strip() or CODING_ORCHESTRATOR_PROVIDER
    model = str(session_model or "").strip() or CODING_ORCHESTRATOR_MODEL
    return provider, model


# Coding workspace is ACP-only with the OpenCode backend. There is no
# backend selection: keep the constant for callers that still reference it.
CODING_DEFAULT_BACKEND = "opencode"

if IS_TEST_ENV:
    AI_LOG_PATH = TEST_WORKSPACE / "vault" / "ai-log"
else:
    _ai_log_path_raw = _env_or_config("AI_LOG_PATH", "ai_log_path")
    if _ai_log_path_raw:
        AI_LOG_PATH = Path(str(_ai_log_path_raw)).expanduser()
    else:
        AI_LOG_PATH = Path(".").expanduser()

BACKUP_SYNC_FOLDERS = _config_value("backup", "sync_folders", default=[])
if not isinstance(BACKUP_SYNC_FOLDERS, list):
    BACKUP_SYNC_FOLDERS = []

# Optional absolute path to the rsync binary to run. When unset the legacy
# "rsync" lookup on PATH is used. The backup service validates the value and
# runs `<executable> --version` before touching any destination.
BACKUP_RSYNC_EXECUTABLE = _config_value("backup", "rsync_executable")

LOCATION_MAP = _config_value("location_map", default={})
if not isinstance(LOCATION_MAP, dict):
    LOCATION_MAP = {}

REGULARLY_WEEKDAY_EVENTS = _config_value("regularly_weekday_events", default=[])
if not isinstance(REGULARLY_WEEKDAY_EVENTS, list):
    REGULARLY_WEEKDAY_EVENTS = []

REGULARLY_DATE_EVENTS = _config_value("regularly_date_events", default=[])
if not isinstance(REGULARLY_DATE_EVENTS, list):
    REGULARLY_DATE_EVENTS = []

# Memory Configuration
MEMORY_CONTEXT_MAX_TOKENS = int(
    _config_value("memory", "context_max_tokens", default=800)
)

MEMORY_AGENT_CONTEXT_MAX_TOKENS = int(
    _config_value("memory", "agent_context_max_tokens", default=400)
)

# Query-relevant agent injection via the generic retrieval index.
# Similarity threshold (cosine, 0..1) and max relevant memories per turn.
try:
    MEMORY_AGENT_RETRIEVAL_THRESHOLD = float(
        _config_value("memory", "agent_retrieval_threshold", default=0.45)
    )
except (TypeError, ValueError):
    MEMORY_AGENT_RETRIEVAL_THRESHOLD = 0.45
if not 0.0 <= MEMORY_AGENT_RETRIEVAL_THRESHOLD <= 1.0:
    MEMORY_AGENT_RETRIEVAL_THRESHOLD = 0.45
try:
    MEMORY_AGENT_RETRIEVAL_TOP_K = int(
        _config_value("memory", "agent_retrieval_top_k", default=5)
    )
except (TypeError, ValueError):
    MEMORY_AGENT_RETRIEVAL_TOP_K = 5
if MEMORY_AGENT_RETRIEVAL_TOP_K < 1:
    MEMORY_AGENT_RETRIEVAL_TOP_K = 1
if MEMORY_AGENT_RETRIEVAL_TOP_K > 10:
    MEMORY_AGENT_RETRIEVAL_TOP_K = 10

# Per-purpose overrides for long-term memory compilation. Keys are purpose
# strings (e.g. "make-target", "review-draft") mapped to a dict with optional
# "kinds", "budget", "format" ("evidence" | "fenced"), "include_person",
# "person_kinds", and "person_budget".
MEMORY_PURPOSE_OVERRIDES = _config_value("memory", "purposes", default={})
if not isinstance(MEMORY_PURPOSE_OVERRIDES, dict):
    MEMORY_PURPOSE_OVERRIDES = {}

# Memory Interview Configuration
MEMORY_INTERVIEW_PROVIDER = _config_value("memory", "interview", "provider")
MEMORY_INTERVIEW_MODEL = _config_value("memory", "interview", "model")
MEMORY_INTERVIEW_MAX_QUESTIONS = int(
    _config_value("memory", "interview", "max_questions", default=3)
)
MEMORY_INTERVIEW_CONTEXT_MAX_TOKENS = int(
    _config_value("memory", "interview", "context_max_tokens", default=4000)
)

MEMORY_INTERVIEW_QUESTION_PROMPT_PATH = _optional_path(
    "MEMORY_INTERVIEW_QUESTION_PROMPT_PATH",
    "memory",
    "interview",
    "question_prompt_path",
)
if MEMORY_INTERVIEW_QUESTION_PROMPT_PATH is None:
    MEMORY_INTERVIEW_QUESTION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "memory_interview_questions.md"
    )

MEMORY_INTERVIEW_EXTRACTION_PROMPT_PATH = _optional_path(
    "MEMORY_INTERVIEW_EXTRACTION_PROMPT_PATH",
    "memory",
    "interview",
    "extraction_prompt_path",
)
if MEMORY_INTERVIEW_EXTRACTION_PROMPT_PATH is None:
    MEMORY_INTERVIEW_EXTRACTION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "memory_interview_extract.md"
    )

if IS_TEST_ENV:
    MEMORY_SQLITE_PATH = TEST_WORKSPACE / "memory.sqlite3"
else:
    MEMORY_SQLITE_PATH_RAW = _env_or_config(
        "MEMORY_SQLITE_PATH", "memory", "sqlite_path"
    )
    if MEMORY_SQLITE_PATH_RAW:
        MEMORY_SQLITE_PATH = Path(str(MEMORY_SQLITE_PATH_RAW)).expanduser()
    else:
        MEMORY_SQLITE_PATH = Path(
            "~/.config/obsidian-ai-hub/memory.sqlite3"
        ).expanduser()

_extractor_provider = _config_value("memory", "extractor", "provider")
MEMORY_EXTRACTOR_PROVIDER = (
    str(_extractor_provider)
    if _extractor_provider is not None
    else MAKE_TODAY_TARGET_PROVIDER
)

_extractor_model = _config_value("memory", "extractor", "model")
MEMORY_EXTRACTOR_MODEL = (
    str(_extractor_model) if _extractor_model is not None else MAKE_TODAY_TARGET_MODEL
)

MEMORY_EXTRACTOR_PROMPT_PATH = _optional_path(
    "MEMORY_EXTRACTOR_PROMPT_PATH", "memory", "extractor", "prompt_path"
)
if MEMORY_EXTRACTOR_PROMPT_PATH is None:
    MEMORY_EXTRACTOR_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "memory_extract.md"

PERSON_MEMORY_EXTRACTOR_PROMPT_PATH = _optional_path(
    "PERSON_MEMORY_EXTRACTOR_PROMPT_PATH", "memory", "person_extractor", "prompt_path"
)
if PERSON_MEMORY_EXTRACTOR_PROMPT_PATH is None:
    PERSON_MEMORY_EXTRACTOR_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "person_memory_extract.md"
    )

_agent_conversation_enabled = _env_or_config(
    "MEMORY_AGENT_CONVERSATION_ENABLED",
    "memory",
    "agent_conversation",
    "enabled",
    default=True,
)
if isinstance(_agent_conversation_enabled, str):
    _agent_conversation_enabled = _agent_conversation_enabled.lower() in (
        "true",
        "1",
        "yes",
        "on",
    )
MEMORY_AGENT_CONVERSATION_ENABLED = bool(_agent_conversation_enabled)

MEMORY_AGENT_CONVERSATION_MAX_MESSAGES = int(
    _config_value("memory", "agent_conversation", "max_messages", default=300)
)
MEMORY_AGENT_CONVERSATION_MAX_TOTAL_CHARS = int(
    _config_value("memory", "agent_conversation", "max_total_chars", default=60000)
)
MEMORY_AGENT_CONVERSATION_MAX_USER_CHARS = int(
    _config_value("memory", "agent_conversation", "max_user_chars", default=4000)
)
MEMORY_AGENT_CONVERSATION_MAX_ASSISTANT_CHARS = int(
    _config_value("memory", "agent_conversation", "max_assistant_chars", default=2000)
)

MEMORY_AGENT_CONVERSATION_PROMPT_PATH = _optional_path(
    "MEMORY_AGENT_CONVERSATION_PROMPT_PATH",
    "memory",
    "agent_conversation",
    "prompt_path",
)
if MEMORY_AGENT_CONVERSATION_PROMPT_PATH is None:
    MEMORY_AGENT_CONVERSATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "agent_memory_extract.md"
    )

CANDIDATE_CONSOLIDATION_PROMPT_PATH = _optional_path(
    "CANDIDATE_CONSOLIDATION_PROMPT_PATH",
    "memory",
    "consolidation",
    "prompt_path",
)
if CANDIDATE_CONSOLIDATION_PROMPT_PATH is None:
    CANDIDATE_CONSOLIDATION_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "candidate_consolidation.md"
    )

_renderer_provider = _config_value("memory", "renderer", "provider")
MEMORY_RENDERER_PROVIDER = (
    str(_renderer_provider)
    if _renderer_provider is not None
    else MEMORY_EXTRACTOR_PROVIDER
)

_renderer_model = _config_value("memory", "renderer", "model")
MEMORY_RENDERER_MODEL = (
    str(_renderer_model) if _renderer_model is not None else MEMORY_EXTRACTOR_MODEL
)

MEMORY_RENDERER_PROMPT_PATH = _optional_path(
    "MEMORY_RENDERER_PROMPT_PATH", "memory", "renderer", "prompt_path"
)
if MEMORY_RENDERER_PROMPT_PATH is None:
    MEMORY_RENDERER_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "memory_render.md"

# System maintenance diagnosis (CLI execution logs + LLM call history)
SYSTEM_MAINTENANCE_PROVIDER = str(
    _env_or_config(
        "SYSTEM_MAINTENANCE_PROVIDER",
        "system_maintenance",
        "provider",
        default="openai",
    )
)
SYSTEM_MAINTENANCE_MODEL = str(
    _env_or_config(
        "SYSTEM_MAINTENANCE_MODEL",
        "system_maintenance",
        "model",
        default="gpt-5.6-terra",
    )
)
SYSTEM_MAINTENANCE_PROMPT_PATH = _optional_path(
    "SYSTEM_MAINTENANCE_PROMPT_PATH", "system_maintenance", "prompt_path"
)
if SYSTEM_MAINTENANCE_PROMPT_PATH is None:
    SYSTEM_MAINTENANCE_PROMPT_PATH = (
        BASE_DIR / "config" / "prompts" / "system_maintenance_diagnosis.md"
    )

SYSTEM_MAINTENANCE_WINDOW_HOURS = int(
    _env_or_config(
        "SYSTEM_MAINTENANCE_WINDOW_HOURS",
        "system_maintenance",
        "window_hours",
        default=24,
    )
)
SYSTEM_MAINTENANCE_MAX_FINDINGS = int(
    _env_or_config(
        "SYSTEM_MAINTENANCE_MAX_FINDINGS",
        "system_maintenance",
        "max_findings",
        default=10,
    )
)
SYSTEM_MAINTENANCE_STALE_RUNNING_HOURS = int(
    _env_or_config(
        "SYSTEM_MAINTENANCE_STALE_RUNNING_HOURS",
        "system_maintenance",
        "stale_running_hours",
        default=6,
    )
)
SYSTEM_MAINTENANCE_RESOLVE_MISSING_RUNS = int(
    _env_or_config(
        "SYSTEM_MAINTENANCE_RESOLVE_MISSING_RUNS",
        "system_maintenance",
        "resolve_missing_runs",
        default=3,
    )
)
SYSTEM_MAINTENANCE_MAX_TRACEBACK_CHARS = int(
    _env_or_config(
        "SYSTEM_MAINTENANCE_MAX_TRACEBACK_CHARS",
        "system_maintenance",
        "max_traceback_chars",
        default=4000,
    )
)
_raw_system_maintenance_project_id = _env_or_config(
    "SYSTEM_MAINTENANCE_PROJECT_ID", "system_maintenance", "project_id"
)
SYSTEM_MAINTENANCE_PROJECT_ID = (
    int(_raw_system_maintenance_project_id)
    if _raw_system_maintenance_project_id not in (None, "")
    else None
)

# Scheduler jobs directory and state files. ``OBSIDIAN_AI_HUB_JOBS_DIR`` lets
# an isolated instance keep recurring job definitions/state inside its sandbox.
_JOBS_DIR_RAW = os.getenv("OBSIDIAN_AI_HUB_JOBS_DIR")
JOBS_DIR = Path(_JOBS_DIR_RAW).expanduser() if _JOBS_DIR_RAW else BASE_DIR / "jobs"
JOB_RUN_STATE_PATH = JOBS_DIR / "last_run.json"
KNOWLEDGE_SYNC_STATE_PATH = JOBS_DIR / "knowledge_sync_state.json"

# Healthcare (separate DB, never co-located with memory.sqlite3)
_HEALTHCARE_SQLITE_PATH_RAW = _optional_path(
    "HEALTHCARE_SQLITE_PATH", "healthcare", "sqlite_path"
)
_HEALTHCARE_EXPORT_DIR_RAW = _optional_path(
    "HEALTHCARE_EXPORT_DIR", "healthcare", "export_dir"
)
_HEALTHCARE_IMPORT_STAGING_DIR_RAW = _optional_path(
    "HEALTHCARE_IMPORT_STAGING_DIR", "healthcare", "import_staging_dir"
)
if IS_TEST_ENV:
    HEALTHCARE_SQLITE_PATH = TEST_WORKSPACE / "healthcare.sqlite3"
    HEALTHCARE_EXPORT_DIR = TEST_WORKSPACE / "healthcare_export"
    HEALTHCARE_IMPORT_STAGING_DIR = TEST_WORKSPACE / "healthcare" / "staging"
else:
    if _HEALTHCARE_SQLITE_PATH_RAW is not None:
        HEALTHCARE_SQLITE_PATH = _HEALTHCARE_SQLITE_PATH_RAW
    else:
        HEALTHCARE_SQLITE_PATH = Path(
            "~/.config/obsidian-ai-hub/healthcare.sqlite3"
        ).expanduser()
    if _HEALTHCARE_EXPORT_DIR_RAW is not None:
        HEALTHCARE_EXPORT_DIR = _HEALTHCARE_EXPORT_DIR_RAW
    else:
        HEALTHCARE_EXPORT_DIR = Path(
            "~/.config/obsidian-ai-hub/healthcare/apple_health_export"
        ).expanduser()
    if _HEALTHCARE_IMPORT_STAGING_DIR_RAW is not None:
        HEALTHCARE_IMPORT_STAGING_DIR = _HEALTHCARE_IMPORT_STAGING_DIR_RAW
    else:
        HEALTHCARE_IMPORT_STAGING_DIR = Path(
            "~/.config/obsidian-ai-hub/healthcare/staging"
        ).expanduser()

# Days without a successful import before the staleness reminder fires.
# The historical cadence was 26/39/42 days, so 30 is deliberately the requirement
# default and the value stays configurable.
HEALTHCARE_IMPORT_STALE_DAYS = int(
    _env_or_config(
        "HEALTHCARE_IMPORT_STALE_DAYS", "healthcare", "import_stale_days", default=30
    )
)
if HEALTHCARE_IMPORT_STALE_DAYS <= 0:
    HEALTHCARE_IMPORT_STALE_DAYS = 30

# Period summaries (month / quarter / year). The model only sees the
# deterministic aggregate built in healthcare/summaries.py.
HEALTHCARE_SUMMARY_LOOKBACK_MONTHS = int(
    _config_value("healthcare", "summary_lookback_months", default=12)
)
if HEALTHCARE_SUMMARY_LOOKBACK_MONTHS <= 0:
    HEALTHCARE_SUMMARY_LOOKBACK_MONTHS = 12
HEALTHCARE_SUMMARY_PROVIDER = str(
    _config_value(
        "llm", "healthcare_summary", "provider", default=MAKE_TODAY_TARGET_PROVIDER
    )
)
HEALTHCARE_SUMMARY_MODEL = str(
    _config_value("llm", "healthcare_summary", "model", default=MAKE_TODAY_TARGET_MODEL)
)
HEALTHCARE_SUMMARY_MAX_TOKENS = int(
    _config_value("llm", "healthcare_summary", "max_tokens", default=4096)
)
HEALTHCARE_SUMMARY_PROMPT_PATH = _optional_path(
    "HEALTHCARE_SUMMARY_PROMPT_PATH", "llm", "healthcare_summary", "prompt_path"
)
if HEALTHCARE_SUMMARY_PROMPT_PATH is None:
    HEALTHCARE_SUMMARY_PROMPT_PATH = BASE_DIR / "config" / "prompts" / "health_summary.md"

# LINE conversation store (ingested copy of the line-bridge SQLite database)
_LINE_BRIDGE_DB_PATH_RAW = _optional_path(
    "LINE_BRIDGE_DB_PATH", "line", "bridge_db_path"
)
if IS_TEST_ENV:
    LINE_BRIDGE_DB_PATH = TEST_WORKSPACE / "line_bridge" / "line.db"
else:
    if _LINE_BRIDGE_DB_PATH_RAW is not None:
        LINE_BRIDGE_DB_PATH = _LINE_BRIDGE_DB_PATH_RAW
    else:
        LINE_BRIDGE_DB_PATH = Path(
            "~/.config/obsidian-ai-hub/line/bridge.db"
        ).expanduser()

if IS_TEST_ENV:
    LOCAL_MODEL_DIR = TEST_WORKSPACE / "local-models"
    VAULT_INDEX_SQLITE_PATH = TEST_WORKSPACE / "vault-index" / "search.sqlite"
    VAULT_INDEX_CHROMA_PATH = TEST_WORKSPACE / "vault-index" / "chroma"
    RETRIEVAL_CHROMA_PATH = TEST_WORKSPACE / "retrieval" / "chroma"
    JOBS_DIR = TEST_WORKSPACE / "jobs"
    JOB_RUN_STATE_PATH = JOBS_DIR / "last_run.json"
    KNOWLEDGE_SYNC_STATE_PATH = JOBS_DIR / "knowledge_sync_state.json"
    PLUGINS_TOOLS_DIR = TEST_WORKSPACE / "plugins" / "tools"
    AGENT_SKILLS_PRIMARY_ROOT = TEST_WORKSPACE / "primary_skills"
    AGENT_SKILLS_ROOT = TEST_WORKSPACE / "skills"
    AGENT_SKILL_RUN_DIR = TEST_WORKSPACE / "skill-runs"
    WEB_STATUS_PATH = TEST_WORKSPACE / "web_status.json"
else:
    WEB_STATUS_PATH = Path("~/.config/obsidian-ai-hub/web_status.json").expanduser()
    AGENT_SKILLS_PRIMARY_ROOT = Path("~/.agents/skills").expanduser()
    _skills_dir_raw = _env_or_config(
        "OBSIDIAN_AI_HUB_SKILLS_DIR", "agent_skills", "root"
    )
    if _skills_dir_raw:
        AGENT_SKILLS_ROOT = Path(str(_skills_dir_raw)).expanduser()
    else:
        AGENT_SKILLS_ROOT = Path("~/.config/obsidian-ai-hub/skills").expanduser()
    _skill_run_dir_raw = os.getenv("OBSIDIAN_AI_HUB_SKILL_RUN_DIR")
    if _skill_run_dir_raw:
        AGENT_SKILL_RUN_DIR = Path(_skill_run_dir_raw).expanduser()
    else:
        AGENT_SKILL_RUN_DIR = Path(
            "~/.config/obsidian-ai-hub/skill-runs"
        ).expanduser()
    _plugins_dir_raw = _env_or_config(
        "OBSIDIAN_AI_HUB_PLUGINS_DIR", "plugins", "tools_dir"
    )
    if _plugins_dir_raw:
        PLUGINS_TOOLS_DIR = Path(str(_plugins_dir_raw)).expanduser()
    else:
        PLUGINS_TOOLS_DIR = Path("~/.config/obsidian-ai-hub/plugins/tools").expanduser()


def update_web_status(status: str, error: str | None = None) -> None:
    data = {
        "status": status,
        "updated_at": datetime.now().isoformat(),
        "error": error,
    }
    WEB_STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    WEB_STATUS_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_web_status() -> dict:
    if not WEB_STATUS_PATH.exists():
        return {"status": "unknown", "updated_at": None, "error": None}
    try:
        return json.loads(WEB_STATUS_PATH.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"status": "unknown", "updated_at": None, "error": str(exc)}


# Image generation (OpenAI Images API). ``model`` is configurable so a new
# image model can be adopted without a code change. The output directory is
# deliberately outside the Vault by default; pointing it at a Vault subfolder
# makes generated media browsable in Obsidian.
#
# ``base_url`` is optional: when empty the OpenAI SDK default is used. A custom
# OpenAI-compatible endpoint is validated (and given the conventional ``/v1``
# prefix when it has no path) in ``media.generation``. Secrets never come from
# YAML: a custom endpoint authenticates with the environment-only
# IMAGE_GENERATION_API_KEY, so the OpenAI key is never sent to a third party.
IMAGE_GENERATION_BASE_URL = (
    str(
        _env_or_config(
            "IMAGE_GENERATION_BASE_URL", "image_generation", "base_url", default=""
        )
        or ""
    ).strip()
    or None
)
IMAGE_GENERATION_API_KEY = os.getenv("IMAGE_GENERATION_API_KEY", "").strip()
IMAGE_GENERATION_MODEL = (
    str(
        _env_or_config(
            "IMAGE_GENERATION_MODEL",
            "image_generation",
            "model",
            default="gpt-image-2.5-sunburst",
        )
    ).strip()
    or "gpt-image-2.5-sunburst"
)
IMAGE_GENERATION_DEFAULT_SIZE = (
    str(
        _env_or_config(
            "IMAGE_GENERATION_DEFAULT_SIZE",
            "image_generation",
            "default_size",
            default="1024x1024",
        )
    ).strip()
    or "1024x1024"
)
IMAGE_GENERATION_DEFAULT_QUALITY = (
    str(
        _env_or_config(
            "IMAGE_GENERATION_DEFAULT_QUALITY",
            "image_generation",
            "default_quality",
            default="low",
        )
    ).strip()
    or "low"
)


def _positive_int(value, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_int(value, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


IMAGE_GENERATION_MAX_COUNT = _positive_int(
    _env_or_config(
        "IMAGE_GENERATION_MAX_COUNT", "image_generation", "max_count", default=4
    ),
    4,
)

REVIEW_DRAFT_MAX_GOALS = _positive_int(
    _config_value("review_draft", "max_goals", default=5), 5
)
REVIEW_DRAFT_MAX_FOCUSES_PER_GOAL = _positive_int(
    _config_value("review_draft", "max_focuses_per_goal", default=3), 3
)
IMAGE_GENERATION_TIMEOUT_SECONDS = _positive_int(
    _config_value("image_generation", "timeout_seconds", default=180),
    180,
)
# When true, LLM-driven calls (Agent chat / Task Agent) cannot choose the
# `quality` parameter for image_generate / image_edit; it is forced to
# IMAGE_GENERATION_LLM_QUALITY. Explicit Workflow capability inputs are exempt.
IMAGE_GENERATION_LOCK_LLM_QUALITY = _bool_value(
    _env_or_config(
        "IMAGE_GENERATION_LOCK_LLM_QUALITY",
        "image_generation",
        "lock_llm_quality",
        default=True,
    ),
    True,
)
IMAGE_GENERATION_LLM_QUALITY = (
    str(
        _env_or_config(
            "IMAGE_GENERATION_LLM_QUALITY",
            "image_generation",
            "llm_quality",
            default="low",
        )
    ).strip()
    or "low"
)

# Upper bound for an input image ingested for editing (upload / path).
IMAGE_GENERATION_MAX_INPUT_BYTES = _positive_int(
    _env_or_config(
        "IMAGE_GENERATION_MAX_INPUT_BYTES",
        "image_generation",
        "max_input_bytes",
        default=8 * 1024 * 1024,
    ),
    8 * 1024 * 1024,
)

if IS_TEST_ENV:
    IMAGE_GENERATION_OUTPUT_DIR = TEST_WORKSPACE / "media"
    IMAGE_GENERATION_INPUT_DIR = TEST_WORKSPACE / "media-input"
else:
    _image_output_dir_raw = _env_or_config(
        "IMAGE_GENERATION_OUTPUT_DIR", "image_generation", "output_dir"
    )
    if _image_output_dir_raw:
        IMAGE_GENERATION_OUTPUT_DIR = Path(str(_image_output_dir_raw)).expanduser()
    else:
        IMAGE_GENERATION_OUTPUT_DIR = Path(
            "~/.config/obsidian-ai-hub/media"
        ).expanduser()
    # Root for resolving relative `source_path` inputs. Defaults to the Vault so
    # Vault-relative paths work like other vault tools.
    _image_input_dir_raw = _env_or_config(
        "IMAGE_GENERATION_INPUT_DIR", "image_generation", "input_dir"
    )
    if _image_input_dir_raw:
        IMAGE_GENERATION_INPUT_DIR = Path(str(_image_input_dir_raw)).expanduser()
    else:
        IMAGE_GENERATION_INPUT_DIR = VAULT_PATH


# --- Text-to-speech (local engine) -----------------------------------------

TTS_ENABLED = _bool_value(
    _env_or_config("TTS_ENABLED", "tts", "enabled", default=True), True
)
# Existing installations have no ``tts.provider``; they keep using the local
# MLX engine. The provider is resolved (and validated) in ``tts.engine``.
TTS_PROVIDER = (
    str(_env_or_config("TTS_PROVIDER", "tts", "provider", default="mlx_audio"))
    .strip()
    .lower()
    or "mlx_audio"
)
TTS_BASE_URL = (
    str(
        _env_or_config(
            "TTS_BASE_URL", "tts", "base_url", default="http://127.0.0.1:8768"
        )
    ).strip()
    or "http://127.0.0.1:8768"
)
# OpenAI-compatible provider settings. MLX keeps using the kokoro/irodori keys.
TTS_MODEL = (
    str(_env_or_config("TTS_MODEL", "tts", "model", default="gpt-4o-mini-tts")).strip()
    or "gpt-4o-mini-tts"
)
TTS_VOICE = (
    str(_env_or_config("TTS_VOICE", "tts", "voice", default="alloy")).strip() or "alloy"
)
# Secrets never come from YAML: this one is read from the environment only.
TTS_API_KEY = os.getenv("TTS_API_KEY", "").strip()
TTS_ENGINE = (
    str(_env_or_config("TTS_ENGINE", "tts", "engine", default="kokoro")).strip().lower()
    or "kokoro"
)
TTS_KOKORO_MODEL = (
    str(
        _env_or_config(
            "TTS_KOKORO_MODEL",
            "tts",
            "kokoro_model",
            default="mlx-community/Kokoro-82M-bf16",
        )
    ).strip()
    or "mlx-community/Kokoro-82M-bf16"
)
# Japanese voice packs in Kokoro: jf_alpha, jf_gongitsune, jf_nezumi,
# jf_tebukuro, jm_kumo. The upstream default is an English voice, so this must
# always be explicit.
TTS_KOKORO_VOICE = (
    str(
        _env_or_config("TTS_KOKORO_VOICE", "tts", "kokoro_voice", default="jf_alpha")
    ).strip()
    or "jf_alpha"
)
TTS_KOKORO_LANG_CODE = (
    str(
        _env_or_config("TTS_KOKORO_LANG_CODE", "tts", "kokoro_lang_code", default="j")
    ).strip()
    or "j"
)
TTS_IRODORI_MODEL = (
    str(
        _env_or_config(
            "TTS_IRODORI_MODEL",
            "tts",
            "irodori_model",
            default="Aratako/Irodori-TTS-v4.1-Small",
        )
    ).strip()
    or "Aratako/Irodori-TTS-v4.1-Small"
)
TTS_IRODORI_REF_AUDIO = (
    str(
        _env_or_config("TTS_IRODORI_REF_AUDIO", "tts", "irodori_ref_audio") or ""
    ).strip()
    or None
)
TTS_IRODORI_REF_TEXT = (
    str(_env_or_config("TTS_IRODORI_REF_TEXT", "tts", "irodori_ref_text") or "").strip()
    or None
)
TTS_CACHE_MAX_BYTES = _positive_int(
    _env_or_config(
        "TTS_CACHE_MAX_BYTES", "tts", "cache_max_bytes", default=1024 * 1024 * 1024
    ),
    1024 * 1024 * 1024,
)
TTS_FIRST_CHUNK_TIMEOUT_SECONDS = _positive_int(
    _env_or_config(
        "TTS_FIRST_CHUNK_TIMEOUT_SECONDS",
        "tts",
        "first_chunk_timeout_seconds",
        default=10,
    ),
    10,
)
TTS_REQUEST_TIMEOUT_SECONDS = _positive_int(
    _env_or_config(
        "TTS_REQUEST_TIMEOUT_SECONDS", "tts", "request_timeout_seconds", default=120
    ),
    120,
)
# Long responses are truncated (with a spoken notice) instead of failing.
TTS_MAX_CHARS = _positive_int(
    _env_or_config("TTS_MAX_CHARS", "tts", "max_chars", default=12000), 12000
)

if IS_TEST_ENV:
    TTS_CACHE_DIR = TEST_WORKSPACE / "tts-cache"
else:
    _tts_cache_dir_raw = _env_or_config("TTS_CACHE_DIR", "tts", "cache_dir")
    if _tts_cache_dir_raw:
        TTS_CACHE_DIR = Path(str(_tts_cache_dir_raw)).expanduser()
    else:
        TTS_CACHE_DIR = Path("~/.config/obsidian-ai-hub/tts-cache").expanduser()


# --- Application-owned content store -----------------------------------------
# External Source content (reference/excerpt/full-text caches) is application
# data: it never enters the Vault. SQLite keeps the metadata and relative
# paths, and clients never supply absolute paths. Writers resolve paths through
# ``utils.contained_path`` and replace files atomically.
if IS_TEST_ENV:
    CONTENT_STORE_ROOT = TEST_WORKSPACE / "content-store"
else:
    _content_store_root_raw = _env_or_config(
        "OBSIDIAN_AI_HUB_CONTENT_STORE_ROOT", "content_store", "root"
    )
    if _content_store_root_raw:
        CONTENT_STORE_ROOT = Path(str(_content_store_root_raw)).expanduser()
    else:
        CONTENT_STORE_ROOT = Path(
            "~/.config/obsidian-ai-hub/content-store"
        ).expanduser()


# --- Speech-to-text (composer voice input) ----------------------------------

STT_ENABLED = _bool_value(
    _env_or_config("STT_ENABLED", "stt", "enabled", default=True), True
)
# Default (and the meaning of a missing ``provider``): in-process local Whisper.
# The provider is resolved (and validated) in ``stt.engine``.
STT_PROVIDER = (
    str(_env_or_config("STT_PROVIDER", "stt", "provider", default="local_whisper"))
    .strip()
    .lower()
    or "local_whisper"
)
STT_MODEL = (
    str(_env_or_config("STT_MODEL", "stt", "model", default="medium")).strip()
    or "medium"
)
STT_LANGUAGE = (
    str(_env_or_config("STT_LANGUAGE", "stt", "language", default="ja")).strip() or "ja"
)
# Whisper runs on Apple GPU by default; a failure is never silently retried on
# CPU because the result would differ in speed and quality.
STT_LOCAL_DEVICE = (
    str(_env_or_config("STT_LOCAL_DEVICE", "stt", "local_device", default="mps"))
    .strip()
    .lower()
    or "mps"
)
STT_IDLE_UNLOAD_SECONDS = _positive_int(
    _env_or_config(
        "STT_IDLE_UNLOAD_SECONDS", "stt", "idle_unload_seconds", default=900
    ),
    900,
)
STT_MAX_UPLOAD_BYTES = _positive_int(
    _env_or_config(
        "STT_MAX_UPLOAD_BYTES", "stt", "max_upload_bytes", default=25 * 1024 * 1024
    ),
    25 * 1024 * 1024,
)
STT_MAX_DURATION_SECONDS = _positive_int(
    _env_or_config(
        "STT_MAX_DURATION_SECONDS", "stt", "max_duration_seconds", default=300
    ),
    300,
)
STT_REQUEST_TIMEOUT_SECONDS = _positive_int(
    _env_or_config(
        "STT_REQUEST_TIMEOUT_SECONDS", "stt", "request_timeout_seconds", default=300
    ),
    300,
)
# Remote OpenAI-compatible endpoints reuse the OpenAI transcription shape.
STT_BASE_URL = str(
    _env_or_config("STT_BASE_URL", "stt", "base_url", default="")
).strip()
# Secrets never come from YAML: this one is read from the environment only.
STT_API_KEY = os.getenv("STT_API_KEY", "").strip()


# --- Text embeddings (Vault index + retrieval index) ------------------------
# A dedicated local service (obsidian_ai_hub.embedding_server) produces the
# vectors on config.EMBEDDING_BASE_URL, so the Web process never imports
# torch/transformers. The model name is stored as the fingerprint in both
# indexes; changing it requires rebuilding them.
EMBEDDING_BASE_URL = str(
    _env_or_config(
        "EMBEDDING_BASE_URL",
        "embedding",
        "base_url",
        default="http://127.0.0.1:8770",
    )
)
EMBEDDING_MODEL = str(
    _env_or_config(
        "EMBEDDING_MODEL",
        "embedding",
        "model",
        default="cl-nagoya/ruri-v3-310m",
    )
)
EMBEDDING_DIMENSION = _positive_int(
    _env_or_config("EMBEDDING_DIMENSION", "embedding", "dimension", default=768),
    768,
)
EMBEDDING_BATCH_SIZE = _positive_int(
    _env_or_config("EMBEDDING_BATCH_SIZE", "embedding", "batch_size", default=16),
    16,
)
EMBEDDING_TIMEOUT_SECONDS = _positive_int(
    _env_or_config(
        "EMBEDDING_TIMEOUT_SECONDS", "embedding", "timeout_seconds", default=120
    ),
    120,
)
EMBEDDING_SERVER_BATCH_SIZE = _positive_int(
    _env_or_config(
        "EMBEDDING_SERVER_BATCH_SIZE", "embedding", "server_batch_size", default=16
    ),
    16,
)
# Same policy as STT: a missing accelerator is an error, never a silent CPU
# fallback that would make the service quietly much slower.
EMBEDDING_SERVER_DEVICE = (
    str(
        _env_or_config(
            "EMBEDDING_SERVER_DEVICE", "embedding", "server_device", default="mps"
        )
    )
    .strip()
    .lower()
    or "mps"
)
EMBEDDING_LOCAL_FILES_ONLY = _bool_value(
    _env_or_config(
        "EMBEDDING_LOCAL_FILES_ONLY", "embedding", "local_files_only", default=True
    ),
    True,
)
# The service loads the model on first use and releases it when idle for this
# many seconds (same policy as STT).
EMBEDDING_IDLE_UNLOAD_SECONDS = _positive_int(
    _env_or_config(
        "EMBEDDING_IDLE_UNLOAD_SECONDS", "embedding", "idle_unload_seconds", default=900
    ),
    900,
)
# ruri models expect task prefixes; other models usually do not.
EMBEDDING_QUERY_PREFIX = str(
    _env_or_config("EMBEDDING_QUERY_PREFIX", "embedding", "query_prefix", default="")
)
EMBEDDING_DOCUMENT_PREFIX = str(
    _env_or_config(
        "EMBEDDING_DOCUMENT_PREFIX", "embedding", "document_prefix", default=""
    )
)

# --- Realtime voice conversation (GPT-Live) ---------------------------------

REALTIME_ENABLED = _bool_value(
    _env_or_config("REALTIME_ENABLED", "realtime", "enabled", default=True), True
)
REALTIME_MODEL = (
    str(_env_or_config("REALTIME_MODEL", "realtime", "model", default="gpt-live-1.2")).strip()
    or "gpt-live-1.2"
)
REALTIME_VOICE = (
    str(_env_or_config("REALTIME_VOICE", "realtime", "voice", default="harema")).strip()
    or "harema"
)
REALTIME_SPEECH_EAGERNESS = (
    str(_env_or_config("REALTIME_SPEECH_EAGERNESS", "realtime", "speech_eagerness", default="medium")).strip() or "medium"
)
REALTIME_IDLE_TIMEOUT_S = _positive_int(
    _env_or_config("REALTIME_IDLE_TIMEOUT_S", "realtime", "idle_timeout_s", default=60), 60
)
REALTIME_MAX_SESSION_MINUTES = _positive_int(
    _env_or_config("REALTIME_MAX_SESSION_MINUTES", "realtime", "max_session_minutes", default=60), 60
)
REALTIME_MAX_QUEUED_DELEGATIONS = _non_negative_int(
    _env_or_config("REALTIME_MAX_QUEUED_DELEGATIONS", "realtime", "max_queued_delegations", default=4), 4
)
REALTIME_VIDEO_ENABLED = _bool_value(
    _env_or_config("REALTIME_VIDEO_ENABLED", "realtime", "video", "enabled", default=True), True
)
REALTIME_ASK_USER_ENABLED = _bool_value(
    _env_or_config("REALTIME_ASK_USER_ENABLED", "realtime", "ask_user", "enabled", default=True), True
)
REALTIME_INSTRUCTIONS_ASSISTANT_NAME = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_ASSISTANT_NAME", "realtime", "instructions", "assistant_name",
        default=realtime_defaults.DEFAULT_ASSISTANT_NAME,
    )
).strip()
REALTIME_INSTRUCTIONS_USER_NAME = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_USER_NAME", "realtime", "instructions", "user_name",
        default=realtime_defaults.DEFAULT_USER_NAME,
    )
).strip()
REALTIME_INSTRUCTIONS_TONE = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_TONE", "realtime", "instructions", "tone",
        default=realtime_defaults.DEFAULT_TONE,
    )
).strip()
REALTIME_INSTRUCTIONS_SPEECH_PACE = (
    str(
        _env_or_config(
            "REALTIME_INSTRUCTIONS_SPEECH_PACE", "realtime", "instructions", "speech_pace",
            default=realtime_defaults.DEFAULT_SPEECH_PACE,
        )
    ).strip()
    or realtime_defaults.DEFAULT_SPEECH_PACE
)
REALTIME_INSTRUCTIONS_BACKCHANNEL_POLICY = (
    str(
        _env_or_config(
            "REALTIME_INSTRUCTIONS_BACKCHANNEL_POLICY", "realtime", "instructions", "backchannel_policy",
            default=realtime_defaults.DEFAULT_BACKCHANNEL_POLICY,
        )
    ).strip()
    or realtime_defaults.DEFAULT_BACKCHANNEL_POLICY
)
REALTIME_INSTRUCTIONS_INTERRUPTION_POLICY = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_INTERRUPTION_POLICY", "realtime", "instructions", "interruption_policy",
        default=realtime_defaults.DEFAULT_INTERRUPTION_POLICY,
    )
).strip()
REALTIME_INSTRUCTIONS_PATIENCE = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_PATIENCE", "realtime", "instructions", "patience",
        default=realtime_defaults.DEFAULT_PATIENCE,
    )
).strip()
REALTIME_INSTRUCTIONS_IN_PROGRESS_SPEECH = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_IN_PROGRESS_SPEECH", "realtime", "instructions", "in_progress_speech",
        default=realtime_defaults.DEFAULT_IN_PROGRESS_SPEECH,
    )
).strip()
REALTIME_INSTRUCTIONS_EXTRA = str(
    _env_or_config(
        "REALTIME_INSTRUCTIONS_EXTRA", "realtime", "instructions", "extra",
        default=realtime_defaults.DEFAULT_EXTRA,
    )
).strip()
