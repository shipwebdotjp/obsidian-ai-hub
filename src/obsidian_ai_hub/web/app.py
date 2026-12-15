import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from obsidian_ai_hub.web.api import router as api_router

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

#: Allowance for multipart boundaries/headers around the Notebook upload cap.
_MULTIPART_OVERHEAD_BYTES = 64 * 1024
#: Allowance for JSON metadata/message text around the Agent attachment base64 payload.
_AGENT_RUN_JSON_OVERHEAD_BYTES = 2 * 1024 * 1024


class _UploadBodyTooLarge(Exception):
    pass


def _request_body_limit(scope) -> tuple[int, str] | None:
    if scope.get("type") != "http" or scope.get("method") != "POST":
        return None
    path = str(scope.get("path") or "")
    if path.endswith("/sources/upload"):
        from obsidian_ai_hub.documents import extraction as document_extraction

        return (
            document_extraction.MAX_FILE_BYTES + _MULTIPART_OVERHEAD_BYTES,
            "file_too_large: request body exceeds the upload limit",
        )
    if "/agent-sessions/" in path and path.endswith("/runs"):
        from obsidian_ai_hub.agents.attachments import (
            MAX_AGENT_ATTACHMENT_TOTAL_BYTES,
        )

        encoded = ((MAX_AGENT_ATTACHMENT_TOTAL_BYTES + 2) // 3) * 4
        return (
            encoded + _AGENT_RUN_JSON_OVERHEAD_BYTES,
            "file_too_large: request body exceeds the attachment limit",
        )
    return None


class _UploadBodyLimitMiddleware:
    """Bound raw HTTP bodies before multipart/JSON parsing.

    Starlette parses and spools uploads before the route runs and
    ``max_part_size`` does not bound file parts, so an authenticated client
    could otherwise stream an unbounded body (especially with chunked
    encoding and no Content-Length). This ASGI middleware enforces the cap on
    declared Content-Length and on every received body chunk for Notebook
    uploads and Agent run attachment payloads.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        limit_info = _request_body_limit(scope)
        if limit_info is None:
            await self.app(scope, receive, send)
            return
        limit, detail = limit_info
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers") or []
        }
        declared = headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    await JSONResponse(
                        status_code=413,
                        content={"detail": detail},
                    )(scope, receive, send)
                    return
            except ValueError:
                pass

        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    raise _UploadBodyTooLarge()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _UploadBodyTooLarge:
            await JSONResponse(
                status_code=413,
                content={"detail": detail},
            )(scope, receive, send)

# Populated at startup by main.py --serve. Default port/host are loopback.
HOST: str = DEFAULT_HOST
PORT: int = DEFAULT_PORT
TOKEN: str = os.getenv("OBSIDIAN_AI_HUB_API_TOKEN", "")

FRONTEND_DIST = Path(
    os.getenv(
        "OBSIDIAN_AI_HUB_FRONTEND_DIST",
        Path(__file__).resolve().parents[3] / "frontend" / "dist",
    )
)


def build_uvicorn_log_config() -> dict:
    """Uvicorn logging config with timestamps on access lines.

    The default access format carries no timestamp, which makes it impossible
    to tell pre-restart requests apart from current ones in the launchd logs
    (e.g. when dating a past 400). Imported lazily so module import never
    requires uvicorn.
    """
    import copy

    from uvicorn.config import LOGGING_CONFIG

    config = copy.deepcopy(LOGGING_CONFIG)
    access_formatter = config["formatters"]["access"]
    access_formatter["fmt"] = (
        '%(asctime)s %(client_addr)s - "%(request_line)s" %(status_code)s'
    )
    access_formatter["use_colors"] = False
    return config


def _configure_security(token: str) -> None:
    global TOKEN
    TOKEN = token
    if not TOKEN:
        raise RuntimeError(
            "OBSIDIAN_AI_HUB_API_TOKEN is required to serve the web API. "
            "Set it in the environment before launching. All API endpoints "
            "require bearer-token authentication."
        )


def create_app(
    host: str | None = None, port: int | None = None, token: str | None = None
) -> FastAPI:
    from obsidian_ai_hub.utils import config as app_config
    from obsidian_ai_hub.utils.config import (
        IS_TEST_ENV,
        _load_yaml_config,
        update_web_status,
        validate_vault_registry,
    )

    update_web_status("starting")
    try:
        current_config = _load_yaml_config()
        validate_vault_registry(
            current_config,
            is_test_env=IS_TEST_ENV,
            test_workspace=getattr(app_config, "TEST_WORKSPACE", None)
            if IS_TEST_ENV
            else None,
        )
    except Exception as exc:
        err_msg = str(exc)
        update_web_status("failed", error=err_msg)
        logger.error("Web server startup failed due to Vault Registry error: %s", err_msg)
        raise RuntimeError(f"Vault Registry validation failed: {err_msg}") from exc

    update_web_status("ready")

    if host is None:
        host = os.getenv("OBSIDIAN_AI_HUB_HOST", DEFAULT_HOST)
    if port is None:
        port = int(os.getenv("OBSIDIAN_AI_HUB_PORT", str(DEFAULT_PORT)))
    if token is None:
        token = os.getenv("OBSIDIAN_AI_HUB_API_TOKEN", "")
    _configure_security(token)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        from obsidian_ai_hub.research.runner import cleanup_stale_jobs

        try:
            cleanup_stale_jobs()
        except Exception:
            logger.exception("Research stale-job cleanup failed")

        # Pytest isolation (ENV=test) must not start background workers nor
        # touch recovery; tests drive execute_* explicitly.
        try:
            from obsidian_ai_hub.utils import config as app_config

            is_test = bool(getattr(app_config, "IS_TEST_ENV", False))
        except Exception:
            is_test = False
        if is_test:
            yield
            return

        from obsidian_ai_hub.runs.manager import run_worker_lifespan
        from obsidian_ai_hub.stt.service import reaper_lifespan

        from obsidian_ai_hub.web.services import notebooks as notebooks_service
        from obsidian_ai_hub.notebooks import fetch as notebook_fetch
        from obsidian_ai_hub.notebooks import fetch_worker as notebook_fetch_worker
        from obsidian_ai_hub.notebooks import representations as notebook_reps
        from obsidian_ai_hub.database import get_db_connection

        def _enqueue_notebook_fetch(
            notebook_id: str, source_id: str
        ) -> dict:
            job = notebook_fetch.enqueue_fetch(source_id, actor="human")
            return {"job_id": job["job_id"]}

        def _read_notebook_fetch_job(notebook_id: str, job_id: str) -> dict:
            job = notebook_fetch.get_fetch_job(job_id)
            if job is None:
                raise FileNotFoundError(f"fetch job not found: {job_id}")
            allowed = {
                item["source"]["source_id"]
                for item in notebooks_service.list_sources(notebook_id)["items"]
            }
            if job["source_id"] not in allowed:
                raise FileNotFoundError(f"fetch job not found: {job_id}")
            conn = get_db_connection()
            try:
                progress = notebook_reps.build_progress(conn, job["source_id"])
            finally:
                conn.close()
            return {"job_id": job_id, **progress}

        notebooks_service.configure_notebook_fetch(
            _enqueue_notebook_fetch, _read_notebook_fetch_job
        )

        async with (
            run_worker_lifespan(),
            reaper_lifespan(),
            notebook_fetch_worker.notebook_fetch_worker_lifespan(),
        ):
            yield

    app = FastAPI(
        title="obsidian-ai-hub Memory Review", version="0.1.0", lifespan=lifespan
    )
    # add_middleware prepends, so register the upload limiter first and CORS
    # second: CORS becomes the outer middleware and adds headers to 413s too.
    app.add_middleware(_UploadBodyLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv(
            "OBSIDIAN_AI_HUB_CORS_ORIGINS", "http://127.0.0.1:5173"
        ).split(","),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "auth_required": True,
        }

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/")
        def index():
            return FileResponse(FRONTEND_DIST / "index.html")

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse(status_code=404, content={"detail": "Not Found"})

            dist_root = FRONTEND_DIST.resolve()
            try:
                target = (dist_root / full_path).resolve()
            except (OSError, RuntimeError):
                target = None
            if (
                target is not None
                and target.is_file()
                and target.is_relative_to(dist_root)
            ):
                return FileResponse(target)
            return FileResponse(FRONTEND_DIST / "index.html")
    else:

        @app.get("/")
        def index_missing():
            return JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "frontend is not built. Run `make build-web` (or "
                        "`cd frontend && npm ci && npm run build`) and try again."
                    )
                },
            )

    return app


def run() -> None:
    import uvicorn

    uvicorn.run(
        create_app(host=HOST, port=PORT, token=TOKEN),
        host=HOST,
        port=PORT,
        log_level="info",
        log_config=build_uvicorn_log_config(),
    )
