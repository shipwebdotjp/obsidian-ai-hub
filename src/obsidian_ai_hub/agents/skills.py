"""Agent Skills capability: discovery, indexing, and safe skill tools."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml
from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

MAX_BODY_CHARS = 20_000
MAX_RESOURCE_CHARS = 20_000
MAX_PAGE_CHARS = 60_000
MAX_OUTPUT_CHARS = 20_000
MAX_SCRIPT_ARGS = 20
SCRIPT_TIMEOUT_SECONDS = 60
PYTHON_SCRIPT_TIMEOUT_SECONDS = 180
SKILL_OUTPUT_STREAMS = ("stdout", "stderr")
SKILL_RUN_RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_SKILL_RUN_DIRS = 200
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class SkillInfo:
    """Metadata and file location of an indexed skill."""

    def __init__(
        self,
        name: str,
        description: str,
        skill_dir: Path,
        skill_md_path: Path,
        body: Optional[str] = None,
    ):
        self.name = name
        self.description = description
        self.skill_dir = skill_dir
        self.skill_md_path = skill_md_path
        # Body captured once at discovery to avoid re-parse TOCTOU between
        # validation (get_skill) and injection (body access).
        self._cached_body: Optional[str] = body

    @property
    def body(self) -> str:
        """Return the body content of SKILL.md captured at discovery."""
        if self._cached_body is not None:
            return self._cached_body
        parsed = _parse_skill_md(self.skill_md_path)
        if not parsed:
            return ""
        return parsed[2]


class SkillIndex:
    """Frozen index of discovered skills from primary and secondary roots."""

    def __init__(self, skills: Dict[str, SkillInfo]):
        self.skills: Dict[str, SkillInfo] = skills

    def get_skill(self, name: str) -> Optional[SkillInfo]:
        """Get skill info by name."""
        return self.skills.get(name)

    def list_skills(self) -> List[SkillInfo]:
        """List all indexed skills sorted by name."""
        return sorted(self.skills.values(), key=lambda s: s.name)

    def get_catalog_summary(self) -> List[Dict[str, str]]:
        """Return name and short description for prompt catalog."""
        return [
            {"name": info.name, "description": info.description}
            for info in self.list_skills()
        ]


def _is_safe_symlink_or_path(target_path: Path, root_dir: Path) -> bool:
    """Ensure target_path (and any symlink target) is strictly inside root_dir."""
    try:
        resolved_root = root_dir.resolve(strict=True)
        resolved_target = target_path.resolve(strict=True)
        resolved_target.relative_to(resolved_root)
        return True
    except (ValueError, FileNotFoundError, OSError):
        return False


def _parse_skill_md(skill_md_path: Path) -> Optional[Tuple[str, str, str]]:
    """Parse SKILL.md frontmatter for name and description.

    Returns (name, description, body) or None if invalid.
    """
    try:
        content = skill_md_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Failed to read %s: %s", skill_md_path, exc)
        return None

    if not content.startswith("---"):
        logger.warning("SKILL.md at %s missing leading frontmatter '---'", skill_md_path)
        return None

    parts = content.split("---", 2)
    if len(parts) < 3:
        logger.warning("SKILL.md at %s has unclosed frontmatter", skill_md_path)
        return None

    raw_yaml = parts[1]
    body = parts[2].strip()

    try:
        meta = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        logger.warning("SKILL.md at %s has invalid YAML frontmatter: %s", skill_md_path, exc)
        return None

    if not isinstance(meta, dict):
        logger.warning("SKILL.md at %s frontmatter is not a dict", skill_md_path)
        return None

    name = meta.get("name")
    description = meta.get("description")

    if not isinstance(name, str) or not name.strip():
        logger.warning("SKILL.md at %s has missing or invalid 'name'", skill_md_path)
        return None

    if not isinstance(description, str) or not description.strip():
        logger.warning("SKILL.md at %s has missing or invalid 'description'", skill_md_path)
        return None

    return name.strip(), description.strip(), body


def discover_skills(
    primary_root: Optional[Path] = None,
    secondary_root: Optional[Path] = None,
) -> SkillIndex:
    """Discover and index Skills from primary and secondary roots.

    Secondary-root same-name Skill takes precedence over primary.
    Only Skills with valid frontmatter name and description are indexed.
    Invalid frontmatter, duplicates within root, and symlinks escaping root are excluded.
    """
    p_root = primary_root or getattr(config, "AGENT_SKILLS_PRIMARY_ROOT", Path("~/.agents/skills").expanduser())
    s_root = secondary_root or getattr(config, "AGENT_SKILLS_ROOT", Path("~/.config/obsidian-ai-hub/skills").expanduser())

    skills: Dict[str, SkillInfo] = {}

    def _scan_root(root: Path, is_secondary: bool) -> None:
        if not root.exists() or not root.is_dir():
            return

        try:
            entries = sorted(root.iterdir())
        except OSError as exc:
            logger.warning("Failed to list skills root %s: %s", root, exc)
            return

        seen_names_in_root: set[str] = set()

        for entry in entries:
            if not entry.is_dir():
                continue

            if not _is_safe_symlink_or_path(entry, root):
                logger.warning("Skill dir %s escapes root %s (symlink or traversal); skipping", entry, root)
                continue

            skill_md = entry / "SKILL.md"
            if not skill_md.exists() or not skill_md.is_file():
                continue

            if not _is_safe_symlink_or_path(skill_md, root):
                logger.warning("SKILL.md at %s escapes root %s; skipping", skill_md, root)
                continue

            parsed = _parse_skill_md(skill_md)
            if parsed is None:
                continue

            name, description, body = parsed

            if name in seen_names_in_root:
                logger.warning("Duplicate skill name '%s' in same root %s; skipping entry %s", name, root, entry)
                continue

            seen_names_in_root.add(name)

            if not is_secondary and name in skills:
                # Primary root skill loses if secondary root already provided same name
                continue

            skills[name] = SkillInfo(
                name=name,
                description=description,
                skill_dir=entry,
                skill_md_path=skill_md,
                body=body,
            )

    # Scan primary first, then secondary (secondary overwrites primary if same name)
    _scan_root(p_root, is_secondary=False)
    _scan_root(s_root, is_secondary=True)

    return SkillIndex(skills)


def _truncate_text(text: str, limit: int = 20_000) -> Tuple[str, bool]:
    """Truncate text to limit characters. Returns (truncated_text, was_truncated)."""
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n…(truncated)", True


def _page_text(
    text: str,
    offset: int,
    limit: Optional[int],
    default_limit: int,
) -> Dict[str, object]:
    """Return one resumable page of text plus pagination metadata.

    ``offset`` and ``limit`` are clamped so a caller cannot request an
    unbounded response. Text is sliced by characters, which is stable for the
    UTF-8 skill files this tool serves.
    """
    total = len(text)
    start = max(offset, 0)
    page_limit = min(limit if limit is not None else default_limit, MAX_PAGE_CHARS)
    page_limit = max(page_limit, 1)
    end = min(start + page_limit, total)
    return {
        "content": text[start:end],
        "offset": start,
        "limit": page_limit,
        "total_chars": total,
        "truncated": end < total,
        "next_offset": end if end < total else None,
    }


def _skill_run_root() -> Path:
    """Directory that holds persisted script outputs."""
    return Path(config.AGENT_SKILL_RUN_DIR).expanduser()


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _prune_skill_runs(root: Path, now: Optional[float] = None) -> None:
    """Best-effort cleanup of old persisted script outputs."""
    try:
        entries = [p for p in root.iterdir() if p.is_dir()]
    except FileNotFoundError:
        return
    except OSError as exc:
        logger.warning("Failed to list skill run outputs under %s: %s", root, exc)
        return

    current = time.time() if now is None else now
    keep: List[Path] = []
    for entry in entries:
        if current - _mtime(entry) > SKILL_RUN_RETENTION_SECONDS:
            shutil.rmtree(entry, ignore_errors=True)
        else:
            keep.append(entry)

    if len(keep) > MAX_SKILL_RUN_DIRS:
        keep.sort(key=_mtime)
        for entry in keep[: len(keep) - MAX_SKILL_RUN_DIRS]:
            shutil.rmtree(entry, ignore_errors=True)


def _persist_script_output(
    stdout: Optional[str],
    stderr: Optional[str],
) -> str:
    """Write the untruncated stdout/stderr of one run and return its run id."""
    root = _skill_run_root()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        root.chmod(0o700)
    except OSError as exc:
        logger.warning("Failed to tighten permissions on %s: %s", root, exc)

    for _ in range(5):
        run_id = f"{int(time.time())}-{secrets.token_hex(16)}"
        run_dir = root / run_id
        try:
            run_dir.mkdir(mode=0o700)
        except FileExistsError:
            continue
        try:
            run_dir.chmod(0o700)
            for stream, text in (("stdout", stdout), ("stderr", stderr)):
                if text is None:
                    continue
                path = run_dir / f"{stream}.txt"
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write(text)
                except BaseException:
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    raise
        except BaseException:
            shutil.rmtree(run_dir, ignore_errors=True)
            raise
        return run_id

    raise OSError("Failed to allocate a unique run id for skill script output.")


def _resolve_uv_executable() -> Optional[str]:
    """Resolve the uv executable from PATH.

    Returns None when uv is unavailable, so Python skill scripts fail with a
    structured result instead of being launched through another interpreter.
    """
    return shutil.which("uv")


# --- Input Schemas ---


class LoadSkillInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Skill name to load.")
    offset: int = Field(
        default=0,
        ge=0,
        description="Character offset to start reading from. Use next_offset from a previous response to continue.",
    )
    limit: Optional[int] = Field(
        default=None,
        ge=1,
        le=MAX_PAGE_CHARS,
        description=f"Maximum characters to return (default {MAX_BODY_CHARS}, max {MAX_PAGE_CHARS}).",
    )


class ReadSkillResourceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Skill name.")
    relative_path: str = Field(description="Path relative to skill directory (excluding SKILL.md and scripts/).")
    offset: int = Field(
        default=0,
        ge=0,
        description="Character offset to start reading from. Use next_offset from a previous response to continue.",
    )
    limit: Optional[int] = Field(
        default=None,
        ge=1,
        le=MAX_PAGE_CHARS,
        description=f"Maximum characters to return (default {MAX_RESOURCE_CHARS}, max {MAX_PAGE_CHARS}).",
    )


class RunSkillScriptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Skill name.")
    relative_path: str = Field(description="Script path relative to scripts/ directory under the skill.")
    args: List[str] = Field(default_factory=list, description="Array of string arguments (max 20).")


class ReadSkillScriptOutputInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_id: str = Field(
        description="stdout_output_id or stderr_output_id returned by run_skill_script."
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Character offset to start reading from. Use next_offset from a previous response to continue.",
    )
    limit: Optional[int] = Field(
        default=None,
        ge=1,
        le=MAX_PAGE_CHARS,
        description=f"Maximum characters to return (default {MAX_OUTPUT_CHARS}, max {MAX_PAGE_CHARS}).",
    )


# --- Tool Implementations ---


def _load_skill_impl(
    name: str,
    index: SkillIndex,
    offset: int = 0,
    limit: Optional[int] = None,
) -> str:
    info = index.skills.get(name)
    if not info:
        return json.dumps({"error": f"Skill '{name}' not found."}, ensure_ascii=False)

    parsed = _parse_skill_md(info.skill_md_path)
    if not parsed:
        return json.dumps({"error": f"Failed to parse SKILL.md for skill '{name}'."}, ensure_ascii=False)

    _, _, body = parsed
    if offset >= len(body) and body:
        return json.dumps(
            {
                "error": (
                    f"offset {offset} is beyond the end of SKILL.md "
                    f"(total_chars={len(body)})."
                )
            },
            ensure_ascii=False,
        )

    page = _page_text(body, offset, limit, MAX_BODY_CHARS)
    return json.dumps({"name": name, "path": "SKILL.md", **page}, ensure_ascii=False)


def _read_skill_resource_impl(
    name: str,
    relative_path: str,
    index: SkillIndex,
    offset: int = 0,
    limit: Optional[int] = None,
) -> str:
    info = index.skills.get(name)
    if not info:
        return json.dumps({"error": f"Skill '{name}' not found."}, ensure_ascii=False)

    rel_p = Path(relative_path.strip())

    # Reject path traversal or absolute paths
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return json.dumps({"error": "Path traversal or absolute path rejected."}, ensure_ascii=False)

    # Reject reading SKILL.md or anything under scripts/
    norm_parts = [p.lower() for p in rel_p.parts]
    if norm_parts and norm_parts[0] == "skill.md":
        return json.dumps({"error": "Reading SKILL.md via read_skill_resource is not allowed. Use load_skill instead."}, ensure_ascii=False)
    if norm_parts and norm_parts[0] == "scripts":
        return json.dumps({"error": "Reading files under scripts/ is not allowed."}, ensure_ascii=False)

    target = info.skill_dir / rel_p

    # Check containment within skill directory
    if not _is_safe_symlink_or_path(target, info.skill_dir):
        return json.dumps({"error": "Resource path escapes skill directory."}, ensure_ascii=False)

    if not target.exists() or not target.is_file():
        return json.dumps({"error": f"Resource file '{relative_path}' not found under skill '{name}'."}, ensure_ascii=False)

    try:
        content_bytes = target.read_bytes()
        # Check for UTF-8 decodability and binary/NUL bytes
        if b"\x00" in content_bytes:
            return json.dumps({"error": "Binary files are not supported."}, ensure_ascii=False)
        content_str = content_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return json.dumps({"error": "Resource file is not valid UTF-8 text."}, ensure_ascii=False)
    except Exception as exc:
        return json.dumps({"error": f"Failed to read resource file: {exc}"}, ensure_ascii=False)

    if offset >= len(content_str) and content_str:
        return json.dumps(
            {
                "error": (
                    f"offset {offset} is beyond the end of '{relative_path}' "
                    f"(total_chars={len(content_str)})."
                )
            },
            ensure_ascii=False,
        )

    page = _page_text(content_str, offset, limit, MAX_RESOURCE_CHARS)
    return json.dumps(
        {"name": name, "path": relative_path, **page},
        ensure_ascii=False,
    )


def _run_skill_script_impl(
    name: str,
    relative_path: str,
    args: List[str],
    index: SkillIndex,
) -> str:
    info = index.skills.get(name)
    if not info:
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": f"Skill '{name}' not found.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    # Validate args
    if not isinstance(args, list):
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": "Arguments must be a string array.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    if len(args) > MAX_SCRIPT_ARGS:
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": f"Maximum of {MAX_SCRIPT_ARGS} arguments allowed.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    for a in args:
        if not isinstance(a, str):
            return json.dumps(
                {
                    "success": False,
                    "exit_code": -1,
                    "stdout": "",
                    "stderr": "All script arguments must be strings.",
                    "truncated": False,
                    "timeout": False,
                },
                ensure_ascii=False,
            )

    rel_p = Path(relative_path.strip())

    # Reject path traversal or absolute paths
    if rel_p.is_absolute() or ".." in rel_p.parts:
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": "Path traversal or absolute path rejected.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    scripts_dir = info.skill_dir / "scripts"
    target = scripts_dir / rel_p

    if not _is_safe_symlink_or_path(target, scripts_dir):
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": "Script path escapes scripts/ directory.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    if not target.exists() or not target.is_file():
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": f"Script '{relative_path}' not found under scripts/ for skill '{name}'.",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    # Python scripts always run through uv, which resolves PEP 723 metadata in
    # an isolated environment. The executable bit and shebang are therefore not
    # entry markers for .py files.
    timeout_seconds = SCRIPT_TIMEOUT_SECONDS
    if target.suffix == ".py":
        uv_executable = _resolve_uv_executable()
        if uv_executable is None:
            return json.dumps(
                {
                    "success": False,
                    "exit_code": -1,
                    "stdout": "",
                    "stderr": "uv executable not found in PATH; Python skill scripts require uv.",
                    "truncated": False,
                    "timeout": False,
                },
                ensure_ascii=False,
            )
        cmd = [uv_executable, "run", "--no-project", "--", str(target)] + args
        timeout_seconds = PYTHON_SCRIPT_TIMEOUT_SECONDS
    else:
        # Reject non-executable files
        if not os.access(target, os.X_OK):
            return json.dumps(
                {
                    "success": False,
                    "exit_code": -1,
                    "stdout": "",
                    "stderr": f"Script '{relative_path}' is not executable.",
                    "truncated": False,
                    "timeout": False,
                },
                ensure_ascii=False,
            )

        # Check for shebang
        try:
            with open(target, "rb") as f:
                first_bytes = f.read(2)
                if first_bytes != b"#!":
                    return json.dumps(
                        {
                            "success": False,
                            "exit_code": -1,
                            "stdout": "",
                            "stderr": f"Script '{relative_path}' does not have a valid shebang (#!).",
                            "truncated": False,
                            "timeout": False,
                        },
                        ensure_ascii=False,
                    )
        except Exception as exc:
            return json.dumps(
                {
                    "success": False,
                    "exit_code": -1,
                    "stdout": "",
                    "stderr": f"Failed to inspect script shebang: {exc}",
                    "truncated": False,
                    "timeout": False,
                },
                ensure_ascii=False,
            )

        cmd = [str(target)] + args

    # Execute script without shell
    # cwd = skill directory, inherit process environment
    try:
        proc = subprocess.run(
            cmd,
            cwd=info.skill_dir,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
        stdout_raw = proc.stdout or ""
        stderr_raw = proc.stderr or ""
        exit_code = proc.returncode
        is_timeout = False
    except subprocess.TimeoutExpired as texc:
        stdout_raw = texc.stdout if isinstance(texc.stdout, str) else (texc.stdout.decode("utf-8", errors="replace") if texc.stdout else "")
        stderr_raw = texc.stderr if isinstance(texc.stderr, str) else (texc.stderr.decode("utf-8", errors="replace") if texc.stderr else "")
        exit_code = -1
        is_timeout = True
    except Exception as exc:
        return json.dumps(
            {
                "success": False,
                "exit_code": -1,
                "stdout": "",
                "stderr": f"Script execution failed: {exc}",
                "truncated": False,
                "timeout": False,
            },
            ensure_ascii=False,
        )

    stdout_trunc, out_t = _truncate_text(stdout_raw, MAX_OUTPUT_CHARS)
    stderr_trunc, err_t = _truncate_text(stderr_raw, MAX_OUTPUT_CHARS)
    was_truncated = out_t or err_t

    success = (exit_code == 0) and not is_timeout

    res = {
        "success": success,
        "exit_code": exit_code,
        "stdout": stdout_trunc,
        "stderr": stderr_trunc,
        "truncated": was_truncated,
        "timeout": is_timeout,
        "stdout_total_chars": len(stdout_raw),
        "stderr_total_chars": len(stderr_raw),
        "stdout_output_id": None,
        "stderr_output_id": None,
        "output_persistence_error": None,
    }

    if was_truncated:
        try:
            _prune_skill_runs(_skill_run_root())
            run_id = _persist_script_output(
                stdout_raw if out_t else None,
                stderr_raw if err_t else None,
            )
        except OSError as exc:
            logger.warning("Failed to persist skill script output: %s", exc)
            res["output_persistence_error"] = (
                f"Full output could not be saved: {exc}"
            )
        else:
            if out_t:
                res["stdout_output_id"] = f"{run_id}:stdout"
            if err_t:
                res["stderr_output_id"] = f"{run_id}:stderr"

    return json.dumps(res, ensure_ascii=False)


def _read_skill_script_output_impl(
    output_id: str,
    offset: int = 0,
    limit: Optional[int] = None,
) -> str:
    """Return one page of a persisted script output identified by output_id."""
    run_id, separator, stream = output_id.partition(":")
    if (
        not separator
        or stream not in SKILL_OUTPUT_STREAMS
        or not _RUN_ID_PATTERN.fullmatch(run_id)
    ):
        return json.dumps(
            {"error": "Invalid output_id. Use stdout_output_id or stderr_output_id from run_skill_script."},
            ensure_ascii=False,
        )

    root = _skill_run_root()
    target = root / run_id / f"{stream}.txt"
    try:
        resolved = target.resolve(strict=True)
        resolved.relative_to(root.resolve(strict=True))
    except (FileNotFoundError, ValueError):
        return json.dumps(
            {"error": f"Skill script output '{output_id}' was not found or has expired."},
            ensure_ascii=False,
        )
    except OSError as exc:
        return json.dumps(
            {"error": f"Failed to resolve skill script output '{output_id}': {exc}"},
            ensure_ascii=False,
        )

    try:
        content_str = resolved.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return json.dumps(
            {"error": "Skill script output is not valid UTF-8 text."},
            ensure_ascii=False,
        )
    except OSError as exc:
        return json.dumps(
            {"error": f"Failed to read skill script output: {exc}"},
            ensure_ascii=False,
        )

    if offset >= len(content_str) and content_str:
        return json.dumps(
            {
                "error": (
                    f"offset {offset} is beyond the end of '{output_id}' "
                    f"(total_chars={len(content_str)})."
                )
            },
            ensure_ascii=False,
        )

    page = _page_text(content_str, offset, limit, MAX_OUTPUT_CHARS)
    return json.dumps(
        {"output_id": output_id, "stream": stream, **page},
        ensure_ascii=False,
    )


def create_skill_tools(index: Optional[SkillIndex] = None) -> List[BaseTool]:
    """Create the 3 LangChain skill tools bound to a frozen SkillIndex."""
    frozen_index = index if index is not None else discover_skills()

    @tool(args_schema=LoadSkillInput)
    def load_skill(name: str, offset: int = 0, limit: Optional[int] = None) -> str:
        """Load SKILL.md body for a skill by name.

        Returns JSON with ``content`` and pagination fields. If ``next_offset``
        is not null, the body continues; call again with that offset.
        """
        return _load_skill_impl(name, frozen_index, offset=offset, limit=limit)

    @tool(args_schema=ReadSkillResourceInput)
    def read_skill_resource(
        name: str,
        relative_path: str,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> str:
        """Read a UTF-8 text resource under a skill directory (excluding SKILL.md and scripts/).

        Returns JSON with ``content`` and pagination fields. If ``next_offset``
        is not null, the file continues; call again with that offset.
        """
        return _read_skill_resource_impl(
            name, relative_path, frozen_index, offset=offset, limit=limit
        )

    @tool(args_schema=RunSkillScriptInput)
    def run_skill_script(name: str, relative_path: str, args: Optional[List[str]] = None) -> str:
        """Run a script under scripts/ for a skill.

        Python (.py) scripts run through `uv run --no-project`, regardless of
        executable bit or shebang; uv must be on PATH and resolves PEP 723
        dependencies in an isolated environment. Other scripts must be
        executable and start with a shebang, and run directly.
        """
        actual_args = args if args is not None else []
        return _run_skill_script_impl(name, relative_path, actual_args, frozen_index)

    @tool(args_schema=ReadSkillScriptOutputInput)
    def read_skill_script_output(
        output_id: str,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> str:
        """Read the untruncated output of an earlier run_skill_script call.

        Use ``stdout_output_id`` or ``stderr_output_id`` from that result.
        Returns JSON with ``content`` and pagination fields; continue with
        ``offset=next_offset`` until ``next_offset`` is null.
        """
        return _read_skill_script_output_impl(output_id, offset=offset, limit=limit)

    load_skill.name = "load_skill"  # type: ignore[attr-defined]
    read_skill_resource.name = "read_skill_resource"  # type: ignore[attr-defined]
    run_skill_script.name = "run_skill_script"  # type: ignore[attr-defined]
    read_skill_script_output.name = "read_skill_script_output"  # type: ignore[attr-defined]

    return [load_skill, read_skill_resource, run_skill_script, read_skill_script_output]
