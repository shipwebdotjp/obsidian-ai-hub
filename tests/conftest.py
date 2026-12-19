import os

os.environ.setdefault("OAIHUB_SKIP_DOTENV", "1")

# Force the app config into isolated test mode before it is imported. Under
# ENV=test, config pops all _APP_ENV_VARS (LINE tokens, API keys, etc.) and
# never loads the production .env, so the pytest process cannot reach real
# external credentials (e.g. the LINE Push API). Operators may still override
# ENV explicitly.
if not os.environ.get("ENV"):
    os.environ["ENV"] = "test"

import tempfile
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from obsidian_ai_hub.utils import config as app_config

# The suite contains tests that intentionally exercise external services
# (Apple Reminders/EventKit, LLM clients, YouTube) by mocking the lower-level
# clients. Re-enable the external-access guard so those tests keep working.
# This is safe because config has already stripped real credentials from the
# process under ENV=test.
app_config.ALLOW_EXTERNAL_IN_TEST = True

_TESTING_ENV = "OBSIDIAN_AI_HUB_TESTING"
_PRODUCTION_DB_PATH_ENV = "OBSIDIAN_AI_HUB_TEST_PRODUCTION_DB_PATH"
_PRODUCTION_HEALTHCARE_DB_PATH_ENV = "OBSIDIAN_AI_HUB_TEST_PRODUCTION_HEALTHCARE_DB_PATH"
_test_db_bootstrap_dir: tempfile.TemporaryDirectory[str] | None = None
_original_memory_db_path: Path | None = None
_original_healthcare_db_path: Path | None = None
_original_env: dict[str, str | None] = {}

# Shared bearer token used by tests to authenticate API requests. All web API
# endpoints require bearer-token authentication, so tests pass this token to
# create_app and send it in the Authorization header.
TEST_API_TOKEN = "test-api-token"


def pytest_configure(config: pytest.Config) -> None:
    """Keep collection-time imports away from the configured production DB."""
    global _test_db_bootstrap_dir, _original_memory_db_path
    global _original_healthcare_db_path, _original_env

    _original_memory_db_path = Path(app_config.MEMORY_SQLITE_PATH)
    _original_healthcare_db_path = Path(app_config.HEALTHCARE_SQLITE_PATH)
    _original_env = {
        _TESTING_ENV: os.environ.get(_TESTING_ENV),
        _PRODUCTION_DB_PATH_ENV: os.environ.get(_PRODUCTION_DB_PATH_ENV),
        _PRODUCTION_HEALTHCARE_DB_PATH_ENV: os.environ.get(_PRODUCTION_HEALTHCARE_DB_PATH_ENV),
    }
    _test_db_bootstrap_dir = tempfile.TemporaryDirectory(
        prefix="obsidian-ai-hub-pytest-"
    )
    bootstrap_db = Path(_test_db_bootstrap_dir.name) / "collection.sqlite3"

    os.environ[_TESTING_ENV] = "1"
    os.environ[_PRODUCTION_DB_PATH_ENV] = str(
        _original_memory_db_path.expanduser().resolve()
    )
    if _original_healthcare_db_path is not None:
        os.environ[_PRODUCTION_HEALTHCARE_DB_PATH_ENV] = str(
            _original_healthcare_db_path.expanduser().resolve()
        )
    app_config.MEMORY_SQLITE_PATH = bootstrap_db
    app_config.HEALTHCARE_SQLITE_PATH = Path(_test_db_bootstrap_dir.name) / "healthcare.sqlite3"


def pytest_unconfigure(config: pytest.Config) -> None:
    """Restore the process configuration after pytest exits."""
    global _test_db_bootstrap_dir

    if _original_memory_db_path is not None:
        app_config.MEMORY_SQLITE_PATH = _original_memory_db_path
    if _original_healthcare_db_path is not None:
        app_config.HEALTHCARE_SQLITE_PATH = _original_healthcare_db_path
    for name, value in _original_env.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    if _test_db_bootstrap_dir is not None:
        _test_db_bootstrap_dir.cleanup()
        _test_db_bootstrap_dir = None


# If we are not on macOS, mock all macOS-specific dependencies globally for test collection and execution
if sys.platform != "darwin":
    mock_modules = [
        "objc",
        "AppKit",
        "Foundation",
        "EventKit",
        "Quartz",
        "Vision",
        "Cocoa",
        "ApplicationServices",
        "atomacos",
    ]
    for name in mock_modules:
        if name not in sys.modules:
            sys.modules[name] = MagicMock()


@pytest.fixture
def test_memory_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Configure a SQLite file unique to the current test."""
    db_file = tmp_path / "memory.sqlite3"
    monkeypatch.setattr(app_config, "MEMORY_SQLITE_PATH", db_file)
    return db_file


@pytest.fixture
def test_healthcare_db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Healthcare DB isolated to the current test (mirrors test_memory_db_path)."""
    db_file = tmp_path / "healthcare.sqlite3"
    monkeypatch.setattr(app_config, "HEALTHCARE_SQLITE_PATH", db_file)
    return db_file


@pytest.fixture
def api_token() -> str:
    """Bearer token used to authenticate API requests in tests."""
    return TEST_API_TOKEN


@pytest.fixture
def api_auth_headers(api_token: str) -> dict[str, str]:
    """Authorization header carrying the shared test bearer token."""
    return {"Authorization": f"Bearer {api_token}"}


@pytest.fixture(autouse=True)
def _isolate_sqlite_dbs(test_memory_db_path: Path, test_healthcare_db_path: Path):
    """Use temporary SQLite files for every test that touches memory/healthcare DBs."""
    # Keep the tests/e2e/conftest.py override name in sync when renaming.
    yield


@pytest.fixture(autouse=True)
def _patch_register_run_and_questions(monkeypatch):
    import obsidian_ai_hub.hitl.service as hitl_service
    import obsidian_ai_hub.hitl as hitl_module
    from obsidian_ai_hub.hitl.store import get_run

    orig_register = hitl_service.register_run_and_questions
    hitl_service._orig_register_run_and_questions = orig_register

    def wrapped_register(
        run_id,
        handler,
        checkpoint,
        question_set_id,
        questions_data,
        conn=None,
        title=None,
        description=None,
        display_type=None,
        completion_mode=None,
    ):
        import sqlite3
        import logging
        run_exists = False
        try:
            run_exists = get_run(run_id, conn) is not None
        except sqlite3.Error as e:
            logging.getLogger(__name__).warning("sqlite3.Error in wrapped_register run_exists check: %s", e)

        if not run_exists:
            if title is None:
                title = "Test Run Title"
            if display_type is None:
                display_type = "テスト"

        return orig_register(
            run_id=run_id,
            handler=handler,
            checkpoint=checkpoint,
            question_set_id=question_set_id,
            questions_data=questions_data,
            conn=conn,
            title=title,
            description=description,
            display_type=display_type,
            completion_mode=completion_mode,
        )

    monkeypatch.setattr(hitl_service, "register_run_and_questions", wrapped_register)
    monkeypatch.setattr(hitl_module, "register_run_and_questions", wrapped_register)


@pytest.fixture(autouse=True)
def _no_embedding_provider(monkeypatch: pytest.MonkeyPatch):
    """Never reach a real embedding server from tests.

    Production embeds through a local Ollama daemon, which may or may not be
    running on the machine executing the suite. Failing construction keeps the
    suite independent of that daemon and exercises the documented degraded
    path: vector writes are skipped and search falls back to token matching.
    Tests that need vectors patch ``retrieval.service.get_embedder_for_model``.
    """
    import obsidian_ai_hub.utils.embeddings as embeddings
    from obsidian_ai_hub.utils.http_embedding import EmbeddingError

    def _unavailable(*args, **kwargs):
        raise EmbeddingError("embedding provider disabled in tests")

    monkeypatch.setattr(embeddings, "HttpEmbedder", _unavailable)


@pytest.fixture(autouse=True)
def _filesystem_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect all writable application paths under tmp_path."""
    main_vault = tmp_path / "vaults" / "main"
    blog_vault = tmp_path / "vaults" / "blog"
    ai_vault = tmp_path / "vaults" / "ai"
    main_vault.mkdir(parents=True, exist_ok=True)
    blog_vault.mkdir(parents=True, exist_ok=True)
    ai_vault.mkdir(parents=True, exist_ok=True)

    test_registry = app_config.validate_vault_registry(
        {
            "vaults": {
                "main": {
                    "path": str(main_vault),
                    "display_name": "Test Personal",
                    "role": "primary",
                    "ai_access": "read",
                },
                "blog": {
                    "path": str(blog_vault),
                    "display_name": "Test Blog",
                    "ai_access": "write",
                },
                "ai": {
                    "path": str(ai_vault),
                    "display_name": "Test AI Workspace",
                    "ai_access": "write",
                },
            },
            "primary_vault": {
                "inbox": "inbox",
                "daily": "daily",
                "template": "template",
                "knowledge": "copilot/knowledge",
                "research": "research",
                "activity": "activity",
                "webclip": "webclip",
                "people": "people",
                "dashboard": "dashboard",
            },
        }
    )
    monkeypatch.setattr(app_config, "VAULT_REGISTRY", test_registry)
    monkeypatch.setattr(app_config, "REGISTRY_ERROR", None)
    monkeypatch.setattr(app_config, "PRIMARY_VAULT", test_registry.get_primary())
    monkeypatch.setattr(app_config, "PRIMARY_VAULT_PATH", main_vault)
    monkeypatch.setattr(app_config, "TODO_VAULT_ID", test_registry.todo_config.vault_id)
    monkeypatch.setattr(app_config, "TODO_NOTE_PATH", test_registry.todo_config.path)
    vault = main_vault

    monkeypatch.setattr(app_config, "VAULT_PATH", vault)
    monkeypatch.setattr(app_config, "INBOX_PATH", vault / app_config.INBOX_DIR_NAME)
    monkeypatch.setattr(app_config, "DAILY_PATH", vault / app_config.DAILY_DIR_NAME)
    monkeypatch.setattr(app_config, "PEOPLE_PATH", vault / app_config.PEOPLE_DIR_NAME)
    monkeypatch.setattr(app_config, "DASHBOARD_PATH", vault / app_config.DASHBOARD_DIR_NAME)
    monkeypatch.setattr(app_config, "ACTIVITY_PATH", vault / "activity")
    monkeypatch.setattr(
        app_config,
        "ACTIVITY_PILOT_DIR",
        tmp_path / "logs" / "activity_pilot",
    )
    monkeypatch.setattr(
        app_config, "ACTIVITY_CAMERA_FACTS_DIR", tmp_path / "logs" / "activity_camera"
    )
    monkeypatch.setattr(
        app_config, "ACTIVITY_EVIDENCE_DIR", tmp_path / "logs" / "activity_evidence"
    )
    monkeypatch.setattr(app_config, "RESEARCH_OUTPUT_DIR", vault / app_config.RESEARCH_DIR_NAME)
    monkeypatch.setattr(app_config, "KNOWLEDGE_SYNC_FOLDER", vault / app_config.KNOWLEDGE_DIR_NAME)
    monkeypatch.setattr(app_config, "WEBCLIP_PATH", vault / app_config.WEBCLIP_DIR_NAME)
    monkeypatch.setattr(app_config, "SCREENSHOT_PATH", vault / "screenshots")
    monkeypatch.setattr(app_config, "TEMPLATE_PATH", vault / app_config.DAILY_DIR_NAME / app_config.TEMPLATE_DIR_NAME / app_config.DAILY_TEMPLATE_FILENAME)
    monkeypatch.setattr(app_config, "WEEKLY_TEMPLATE_PATH", vault / app_config.DAILY_DIR_NAME / app_config.TEMPLATE_DIR_NAME / app_config.WEEKLY_TEMPLATE_FILENAME)
    monkeypatch.setattr(app_config, "MONTHLY_TEMPLATE_PATH", vault / app_config.DAILY_DIR_NAME / app_config.TEMPLATE_DIR_NAME / app_config.MONTHLY_TEMPLATE_FILENAME)
    monkeypatch.setattr(app_config, "RESEARCH_CANDIDATE_THEME_LIST_PATH", (vault / app_config.RESEARCH_DIR_NAME) / app_config.RESEARCH_CANDIDATE_THEME_LIST_FILENAME)

    monkeypatch.setattr(app_config, "AI_LOG_PATH", tmp_path / "ai-log")
    monkeypatch.setattr(app_config, "JOB_RUN_STATE_PATH", tmp_path / "last_run.json")
    monkeypatch.setattr(app_config, "KNOWLEDGE_SYNC_STATE_PATH", tmp_path / "knowledge_sync_state.json")
    monkeypatch.setattr(app_config, "VAULT_INDEX_SQLITE_PATH", tmp_path / "vault-index" / "search.sqlite")
    monkeypatch.setattr(app_config, "VAULT_INDEX_CHROMA_PATH", tmp_path / "vault-index" / "chroma")
    monkeypatch.setattr(app_config, "RETRIEVAL_CHROMA_PATH", tmp_path / "retrieval" / "chroma")
    monkeypatch.setattr(app_config, "LOCAL_MODEL_DIR", tmp_path / "local-models")
    monkeypatch.setattr(app_config, "CONTENT_STORE_ROOT", tmp_path / "content-store")
    monkeypatch.setattr(app_config, "PLUGINS_TOOLS_DIR", tmp_path / "plugins" / "tools")
    # HEALTHCARE_SQLITE_PATH is isolated per test via test_healthcare_db_path
    # fixture (autouse via _isolate_memory_db); only the export dir needs patching here.
    if hasattr(app_config, "HEALTHCARE_EXPORT_DIR"):
        monkeypatch.setattr(app_config, "HEALTHCARE_EXPORT_DIR", tmp_path / "healthcare_export")
    if hasattr(app_config, "HEALTHCARE_IMPORT_STAGING_DIR"):
        monkeypatch.setattr(
            app_config, "HEALTHCARE_IMPORT_STAGING_DIR", tmp_path / "healthcare" / "staging"
        )
    # Ensure plugin registry is reset for this test's isolated directory.
    # The directory does not exist yet (no plugins), so the reload is a no-op
    # and leaves only built-ins.  Tests that create plugins must call
    # registry.reload_plugins() after writing files.
    try:
        from obsidian_ai_hub.agents.registry import reload_plugins

        reload_plugins()
    except Exception:
        pass
    yield
    # Clear any custom tools that the test may have loaded so they do not
    # leak to the next test (the per-test tmp_path will be discarded).
    try:
        from obsidian_ai_hub.agents.registry import TOOL_DEFINITIONS, _BUILTIN_TOOL_IDS

        for tid in list(TOOL_DEFINITIONS.keys()):
            if tid not in _BUILTIN_TOOL_IDS:
                TOOL_DEFINITIONS.pop(tid, None)
        # Remove cached plugin modules so the next test gets a fresh import.
        import sys

        for name in list(sys.modules.keys()):
            if name.startswith("_oaih_plugin_"):
                sys.modules.pop(name, None)
    except Exception:
        pass
