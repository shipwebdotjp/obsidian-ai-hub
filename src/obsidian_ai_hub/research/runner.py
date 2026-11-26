from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import math
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional, Sequence

from obsidian_ai_hub.research.vault_context import (
    VaultNote,
    parse_vault_results,
    render_vault_notes,
    rewrite_vault_links,
)
from obsidian_ai_hub.utils import config, llm_client, prompt

if TYPE_CHECKING:
    from obsidian_ai_hub.hitl.dispatcher import HitlResult

_research_executor = ThreadPoolExecutor(max_workers=1)

logger = logging.getLogger(__name__)

INVALID_FILENAME_CHARS = '/\\:*?"<>|'
MAX_FILENAME_BYTES = 120
RESEARCH_MODE_INTERNAL = "internal"
RESEARCH_MODE_WEB = "web"
RESEARCH_MODE_DEEP = "deep"
RESEARCH_MODE_PROJECT = "project"
RESEARCH_MODE_ALIASES = {
    "quick-first": RESEARCH_MODE_INTERNAL,
    "web-first": RESEARCH_MODE_DEEP,
    "coding": RESEARCH_MODE_PROJECT,
    "codebase": RESEARCH_MODE_PROJECT,
}

MAX_CONTEXT_CHARS = 1200

# ``output_style`` is a free-form CLI/UI value. Known values map to concrete
# length and structure instructions so "long" is not passed to the model as a
# bare token; unknown values are forwarded unchanged for backward compatibility.
OUTPUT_STYLE_INSTRUCTIONS = {
    "short": "本文は1,000〜1,600字。見出しは2〜4個。表は0〜1個。",
    "medium": "本文は2,000〜3,500字。見出しは3〜5個。表は必要なら1〜2個。",
    "long": "本文は10,000字を目安（8,000〜12,000字）。見出しは5〜8個。表は必要なら2〜3個。",
}

PROJECT_ROUTE_CONFIDENCE_THRESHOLD = 0.85


@dataclass
class ResearchRouteDecision:
    mode: str
    project_id: Optional[int] = None
    confidence: Optional[float] = None


@dataclass
class ResolvedResearchRoute:
    mode: str
    project_id: Optional[int]
    context: str
    vault_notes: list[VaultNote] = field(default_factory=list)


@dataclass
class ResearchReport:
    title: str
    mode: str
    markdown: str


@dataclass
class ResearchRunResult:
    success_count: int = 0
    error_count: int = 0
    error_topics: Optional[list[str]] = None

    def __post_init__(self) -> None:
        if self.error_topics is None:
            self.error_topics = []


def _normalize_optional_text(text: Optional[str]) -> str:
    return text.strip() if isinstance(text, str) and text.strip() else ""


def _resolve_output_style_text(output_style: Optional[str]) -> str:
    """Return the prompt instruction for a configured ``output_style`` value.

    Known short labels become concrete length/structure instructions. Unknown
    free-form values are preserved as-is, and an empty value falls back to the
    configured default style.
    """
    normalized = _normalize_optional_text(output_style)
    if not normalized:
        normalized = _normalize_optional_text(config.RESEARCH_DEFAULT_OUTPUT_STYLE)
    if not normalized:
        return ""
    return OUTPUT_STYLE_INSTRUCTIONS.get(normalized.lower(), normalized)


def _normalize_research_mode(mode: str) -> str:
    normalized = mode.strip().lower()
    normalized = RESEARCH_MODE_ALIASES.get(normalized, normalized)
    if normalized in {
        RESEARCH_MODE_INTERNAL,
        RESEARCH_MODE_WEB,
        RESEARCH_MODE_DEEP,
        RESEARCH_MODE_PROJECT,
    }:
        return normalized
    return RESEARCH_MODE_INTERNAL


def _normalize_router_decision(text: str) -> Optional[str]:
    normalized = text.strip().lower()
    if not normalized:
        return None

    if normalized.startswith("deep"):
        return RESEARCH_MODE_DEEP
    if normalized.startswith("web"):
        return RESEARCH_MODE_WEB
    if normalized.startswith("internal"):
        return RESEARCH_MODE_INTERNAL

    tokens = [token for token in re.split(r"[^a-z]+", normalized) if token]
    if tokens:
        first = tokens[0]
        if first == "deep":
            return RESEARCH_MODE_DEEP
        if first == "web":
            return RESEARCH_MODE_WEB
        if first == "internal":
            return RESEARCH_MODE_INTERNAL

    if "deep" in normalized:
        return RESEARCH_MODE_DEEP
    if "web" in normalized and "internal" not in normalized:
        return RESEARCH_MODE_WEB
    if (
        "internal" in normalized
        and "web" not in normalized
        and "deep" not in normalized
    ):
        return RESEARCH_MODE_INTERNAL
    return None


def _strict_router_mode(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    normalized = RESEARCH_MODE_ALIASES.get(normalized, normalized)
    if normalized in {
        RESEARCH_MODE_INTERNAL,
        RESEARCH_MODE_WEB,
        RESEARCH_MODE_DEEP,
        RESEARCH_MODE_PROJECT,
    }:
        return normalized
    return None


def _load_json_object(text: str) -> Optional[dict]:
    stripped = text.strip()
    if not stripped:
        return None
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped).strip()
    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict):
        return parsed
    match = re.search(r"\{.*\}", stripped, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _coerce_project_choice(
    project_id: object,
    confidence: object,
    candidate_ids: set[int],
) -> Optional[tuple[int, float]]:
    if isinstance(project_id, bool):
        return None
    if isinstance(project_id, float):
        if not project_id.is_integer():
            return None
        project_id = int(project_id)
    try:
        resolved_id = int(project_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if resolved_id not in candidate_ids:
        return None
    if isinstance(confidence, bool):
        return None
    try:
        resolved_confidence = float(confidence)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if (
        not math.isfinite(resolved_confidence)
        or resolved_confidence < PROJECT_ROUTE_CONFIDENCE_THRESHOLD
    ):
        return None
    return resolved_id, resolved_confidence


def _parse_router_response(
    text: str, candidate_ids: set[int]
) -> Optional[ResearchRouteDecision]:
    """Parse a router response into a decision.

    Accepts the structured JSON contract first, then falls back to the legacy
    single-word response. A structured ``project`` choice is only accepted when
    its integer id is in ``candidate_ids`` and its confidence clears the
    threshold; otherwise the response is treated as unusable.
    """
    payload = _load_json_object(text)
    if payload is not None:
        mode = _strict_router_mode(payload.get("mode"))
        if mode is None:
            return None
        if mode == RESEARCH_MODE_PROJECT:
            choice = _coerce_project_choice(
                payload.get("project_id"),
                payload.get("confidence"),
                candidate_ids,
            )
            if choice is None:
                return None
            project_id, confidence = choice
            return ResearchRouteDecision(
                mode=RESEARCH_MODE_PROJECT,
                project_id=project_id,
                confidence=confidence,
            )
        return ResearchRouteDecision(mode=mode)

    legacy_mode = _normalize_router_decision(text)
    if legacy_mode is None:
        return None
    return ResearchRouteDecision(mode=legacy_mode)


def _list_project_router_candidates() -> list[dict]:
    """Return registered projects that are valid Git repositories.

    Only id, name, goal, description and keywords are exposed to the router;
    filesystem paths and code content are never sent.
    """
    from obsidian_ai_hub.coding.backend import validate_git_repo
    from obsidian_ai_hub.web.services.projects import list_projects

    try:
        projects = list_projects()
    except Exception:
        logger.exception("Failed to list projects for research routing")
        return []

    candidates: list[dict] = []
    for project in projects:
        path = project.get("project_path")
        if not path:
            continue
        try:
            validate_git_repo(path)
        except Exception:
            continue
        candidates.append(
            {
                "project_id": project.get("project_id"),
                "name": project.get("display_name")
                or project.get("normalized_name")
                or "",
                "goal": project.get("goal") or "",
                "description": project.get("description") or "",
                "keywords": project.get("keywords") or [],
            }
        )
    return candidates


def _format_project_candidates(candidates: Sequence[dict]) -> str:
    if not candidates:
        return "(該当プロジェクトなし)"
    blocks: list[str] = []
    for candidate in candidates:
        lines = [f"- id: {candidate.get('project_id')} | 名称: {candidate.get('name')}"]
        goal = _normalize_optional_text(candidate.get("goal"))
        if goal:
            lines.append(f"  目的: {goal}")
        description = _normalize_optional_text(candidate.get("description"))
        if description:
            lines.append(f"  説明: {description}")
        keywords = ", ".join(
            str(keyword) for keyword in candidate.get("keywords") or [] if keyword
        )
        if keywords:
            lines.append(f"  キーワード: {keywords}")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def build_web_research_router_prompt(
    theme: str,
    *,
    why_now: Optional[str] = None,
    direction: Optional[str] = None,
    projects_text: Optional[str] = None,
) -> str:
    why_now_text = _normalize_optional_text(why_now) or "(なし)"
    direction_text = _normalize_optional_text(direction) or "(なし)"
    projects_text = _normalize_optional_text(projects_text) or "(該当プロジェクトなし)"

    return prompt.render_prompt(
        config.RESEARCH_ROUTER_PROMPT_PATH,
        {
            "theme": theme,
            "why_now_text": why_now_text,
            "direction_text": direction_text,
            "projects_text": projects_text,
            # Compat: custom templates may still reference ${context_text}.
            # Collected context is never supplied to the router.
            "context_text": "",
        },
    )


def route_research_topic(
    theme: str,
    *,
    why_now: Optional[str] = None,
    direction: Optional[str] = None,
) -> ResearchRouteDecision:
    candidates = _list_project_router_candidates()
    p = build_web_research_router_prompt(
        theme,
        why_now=why_now,
        direction=direction,
        projects_text=_format_project_candidates(candidates),
    )
    try:
        response = llm_client.generate_llm_response(
            provider=config.RESEARCH_ROUTER_PROVIDER,
            model=config.RESEARCH_ROUTER_MODEL,
            prompt=p,
            temperature=0.0,
            max_tokens=512,
        )
    except Exception:
        logger.exception("Failed to route research topic with LLM")
        return ResearchRouteDecision(mode=RESEARCH_MODE_INTERNAL)

    candidate_ids = {
        int(candidate["project_id"])
        for candidate in candidates
        if candidate.get("project_id") is not None
    }
    decision = _parse_router_response(response, candidate_ids)
    if decision is None:
        logger.warning(
            "Unclear research routing decision from LLM: %s", response.strip()
        )
        return ResearchRouteDecision(mode=RESEARCH_MODE_INTERNAL)

    return decision


def _load_activity_context() -> str:
    from obsidian_ai_hub.research import db

    max_notes = max(0, config.RESEARCH_CONTEXT_MAX_NOTES)
    if max_notes == 0:
        return ""

    try:
        entries = db.list_recent_activity_days(
            days=config.RESEARCH_CONTEXT_LOOKBACK_DAYS
        )
    except Exception:
        logger.exception("Failed to load activity context")
        return ""

    if not entries:
        return ""

    blocks: list[str] = []
    for e in entries:
        summary = (e.get("summary") or "")[:MAX_CONTEXT_CHARS]
        category = e.get("category") or ""
        keywords = ", ".join(e.get("keywords", []) or [])
        date_str = e.get("activity_date", "")
        lines = [f"- {date_str} | {summary}"]
        if category:
            lines.append(f"  category: {category}")
        if keywords:
            kw_trunc = keywords[:MAX_CONTEXT_CHARS]
            lines.append(f"  keywords: {kw_trunc}")
        blocks.append("\n".join(lines))

        if len(blocks) >= max_notes:
            break

    return "\n\n".join(blocks)


def _load_vault_notes(theme: str) -> list[VaultNote]:
    try:
        from obsidian_ai_hub.handler.obsidian_vault_retriever import (
            search_obsidian_vault,
        )

        raw = search_obsidian_vault.invoke({"query": theme, "k": 5})
    except Exception:
        logger.exception("Failed to retrieve context from Obsidian Vault search")
        return []

    if not isinstance(raw, str) or not raw.strip() or '"error":' in raw:
        return []

    notes = parse_vault_results(raw)
    # Generated research reports are syntheses of other sources; using them as
    # Vault context makes a rerun cite the previous run instead of notes.
    prefix = f"{config.RESEARCH_DIR_NAME}/"
    return [note for note in notes if not note.relative_path.startswith(prefix)]


def collect_research_context(
    theme: str,
    explicit_context: Optional[str] = None,
    *,
    include_activity: bool = True,
    include_vault: bool = True,
    vault_notes: Optional[list[VaultNote]] = None,
) -> str:
    """Collect optional background for the research prompt.

    Deep research excludes recent activity logs and Vault results from the
    query: GPT Researcher treats the whole query as the research topic, so
    background material becomes search subtopics and distorts the initial web
    search. Deep research receives Vault notes separately at report writing
    time. Internal and web modes keep the (capped) activity notes and formatted
    Vault notes in the prompt.
    """
    sections: list[str] = []

    explicit_text = _normalize_optional_text(explicit_context)
    if explicit_text:
        sections.append("## ユーザーの補足\n" + explicit_text)

    if include_activity:
        activity_text = _load_activity_context()
        if activity_text:
            sections.append("## 最近のアクティビティ\n" + activity_text)

    if include_vault:
        notes = list(vault_notes) if vault_notes is not None else _load_vault_notes(theme)
        vault_text = render_vault_notes(notes)
        if vault_text:
            sections.append(vault_text)

    return "\n\n".join(sections).strip()


def build_research_prompt(
    theme: str,
    *,
    mode: str = RESEARCH_MODE_INTERNAL,
    context: Optional[str] = None,
    output_style: Optional[str] = None,
    why_now: Optional[str] = None,
    direction: Optional[str] = None,
    project_label: Optional[str] = None,
) -> str:
    context_text = _normalize_optional_text(context)
    why_now_text = _normalize_optional_text(why_now)
    direction_text = _normalize_optional_text(direction)
    direction_section = f"\n## 調査方向:\n{direction_text}\n" if direction_text else ""
    why_now_section = f"\n## 調べたい背景:\n{why_now_text}\n" if why_now_text else ""
    context_section = f"\n## 参考文脈:\n{context_text}\n" if context_text else ""

    output_style_text = _resolve_output_style_text(output_style)
    normalized_mode = _normalize_research_mode(mode)

    if normalized_mode == RESEARCH_MODE_PROJECT:
        return prompt.render_prompt(
            config.RESEARCH_PROJECT_PROMPT_PATH,
            {
                "theme": theme,
                "direction_section": direction_section,
                "why_now_section": why_now_section,
                "context_section": "",
                "project_section": "",
                "output_style_text": output_style_text,
            },
        )

    if normalized_mode == RESEARCH_MODE_WEB:
        search_results = _run_web_search_with_raw_theme(theme)
        logger.debug(
            "Web research search results for theme '%s': %s", theme, search_results
        )
        return prompt.render_prompt(
            config.RESEARCH_WEB_PROMPT_PATH,
            {
                "output_style_text": output_style_text,
                "theme": theme,
                "direction_section": direction_section,
                "why_now_section": why_now_section,
                "context_section": context_section,
                "search_results": search_results,
            },
        )

    if normalized_mode == RESEARCH_MODE_DEEP:
        return prompt.render_prompt(
            config.RESEARCH_DEEP_PROMPT_PATH,
            {
                "theme": theme,
                "direction_section": direction_section,
                "why_now_section": why_now_section,
                "context_section": context_section,
                "output_style_text": output_style_text,
                # Compat: custom deep templates may still reference this
                # placeholder. The default deep template no longer does.
                "code_research_section": "",
            },
        )

    return prompt.render_prompt(
        config.RESEARCH_INTERNAL_PROMPT_PATH,
        {
            "theme": theme,
            "direction_section": direction_section,
            "why_now_section": why_now_section,
            "context_section": context_section,
            "output_style_text": output_style_text,
        },
    )


def build_title_prompt(theme: str) -> str:
    return prompt.render_prompt(
        config.RESEARCH_TITLE_PROMPT_PATH,
        {
            "theme": theme,
            # Compat: custom templates may still reference these placeholders.
            # Collected context and the final research prompt are never supplied.
            "expanded_prompt": "",
            "context_text": "",
        },
    )


def generate_research_title(theme: str) -> str:
    if len(theme) < 100:
        return theme.strip()
    title = llm_client.generate_llm_response(
        provider=config.RESEARCH_TITLE_GENERATION_PROVIDER,
        model=config.RESEARCH_TITLE_GENERATION_MODEL,
        prompt=build_title_prompt(theme),
        temperature=0.0,
        max_tokens=512,
    ).strip()
    title = title.strip().strip('"').strip("'")
    if not title:
        title = theme
    return title


def _gpt_researcher_llm_kwargs_json() -> Optional[str]:
    """Return the JSON-encoded ``LLM_KWARGS`` for GPT Researcher.

    Reads ``research.deep.gpt_researcher.llm_kwargs`` (already validated at
    config load) and fails explicitly on a non-map or non-JSON-serializable
    value so a misconfiguration never reaches the API silently.
    """
    raw = config.RESEARCH_GPT_RESEARCHER_LLM_KWARGS
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise RuntimeError(
            "Invalid configuration: research.deep.gpt_researcher.llm_kwargs "
            f"must be a mapping, got {type(raw).__name__}"
        )
    try:
        return json.dumps(raw)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "Invalid configuration: research.deep.gpt_researcher.llm_kwargs "
            f"must be JSON-serializable: {exc}"
        ) from exc


def _effective_retriever(retriever: str, mcp_configs: Sequence[dict]) -> str:
    """Drop the ``mcp`` retriever when no MCP server is enabled.

    GPT Researcher would otherwise build an MCP retriever with an empty server
    list and log an error on every research query.
    """
    if mcp_configs:
        return retriever
    parts = [part.strip() for part in retriever.split(",") if part.strip()]
    return ",".join(part for part in parts if part.lower() != "mcp")


@contextmanager
def _gpt_researcher_environment(mcp_configs: Optional[list[dict]] = None):
    if mcp_configs is None:
        mcp_configs = _build_gpt_researcher_mcp_configs()
    values = {
        "RETRIEVER": _effective_retriever(
            config.RESEARCH_GPT_RESEARCHER_RETRIEVER, mcp_configs
        ),
        "FAST_LLM": config.RESEARCH_GPT_RESEARCHER_FAST_LLM,
        "SMART_LLM": config.RESEARCH_GPT_RESEARCHER_SMART_LLM,
        "STRATEGIC_LLM": config.RESEARCH_GPT_RESEARCHER_STRATEGIC_LLM,
        "EMBEDDING": config.RESEARCH_GPT_RESEARCHER_EMBEDDING,
        "SMART_TOKEN_LIMIT": config.RESEARCH_GPT_RESEARCHER_SMART_TOKEN_LIMIT,
        "BROWSE_CHUNK_MAX_LENGTH": config.RESEARCH_GPT_RESEARCHER_BROWSE_CHUNK_MAX_LENGTH,
        "LANGUAGE": config.RESEARCH_GPT_RESEARCHER_LANGUAGE,
        "LLM_KWARGS": _gpt_researcher_llm_kwargs_json(),
    }
    previous = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# Single source of truth for the empty-report failure marker. All empty
# provider outputs raise ``"<source> returned an empty report"`` (including
# the pre-existing Coding CLI / coding-agent messages) and the job-level
# empty-report logging branch tests this marker, so rewording only requires
# changing this constant.
_EMPTY_REPORT_SUFFIX = "returned an empty report"


def _is_empty_report_error(exc: BaseException) -> bool:
    return _EMPTY_REPORT_SUFFIX in str(exc)


def _require_non_empty_report(body: Optional[str], source: str) -> str:
    """Strip a provider body and fail explicitly when it is empty.

    Empty output must never become a successful artifact: callers turn the
    ``RuntimeError("<source> returned an empty report")`` into a failed job
    without Vault persistence or candidate auto-approval.
    """
    text = (body or "").strip()
    if not text:
        raise RuntimeError(f"{source} {_EMPTY_REPORT_SUFFIX}")
    return text


def _model_names_for_mode(mode: str) -> dict:
    """Return configured model names relevant to *mode* for logging.

    Only model names are included; prompts, API keys and report bodies are
    never logged.
    """
    if mode == "auto":
        return {
            "smart_llm": config.RESEARCH_GPT_RESEARCHER_SMART_LLM,
            "fast_llm": config.RESEARCH_GPT_RESEARCHER_FAST_LLM,
            "strategic_llm": config.RESEARCH_GPT_RESEARCHER_STRATEGIC_LLM,
            "internal": f"{config.RESEARCH_INTERNAL_PROVIDER}:{config.RESEARCH_INTERNAL_MODEL}",
            "web": f"{config.RESEARCH_WEB_PROVIDER}:{config.RESEARCH_WEB_MODEL}",
        }
    if mode == RESEARCH_MODE_INTERNAL:
        return {
            "model": f"{config.RESEARCH_INTERNAL_PROVIDER}:{config.RESEARCH_INTERNAL_MODEL}"
        }
    if mode == RESEARCH_MODE_WEB:
        return {
            "model": f"{config.RESEARCH_WEB_PROVIDER}:{config.RESEARCH_WEB_MODEL}"
        }
    return {
        "smart_llm": config.RESEARCH_GPT_RESEARCHER_SMART_LLM,
        "fast_llm": config.RESEARCH_GPT_RESEARCHER_FAST_LLM,
        "strategic_llm": config.RESEARCH_GPT_RESEARCHER_STRATEGIC_LLM,
    }


def _source_for_mode(mode: str) -> str:
    """Return the artifact ``source`` persisted for *mode*.

    Matches the frontmatter ``source`` written by ``build_markdown`` so job
    completion logs correlate with stored Vault files by source.
    """
    return {
        RESEARCH_MODE_INTERNAL: "internal-llm",
        RESEARCH_MODE_WEB: "tavily-search",
        RESEARCH_MODE_DEEP: "gpt-researcher",
        RESEARCH_MODE_PROJECT: "coding-agent+gpt-researcher",
    }.get(mode, "internal-llm")


def _build_gpt_researcher_role(output_style: Optional[str] = None) -> str:
    """Build the fixed role prompt for GPT Researcher report writing.

    Supplying ``agent`` and ``role`` stops GPT Researcher from deriving an
    "impartial / methodical" role prompt from the query, and gives the report a
    stable writing contract (conclusion first, consolidated caveats, short
    Japanese sentences). The source-citation format is left to GPT
    Researcher's default report prompt.
    """
    role_path = config.RESEARCH_DEEP_ROLE_PROMPT_PATH
    if not role_path.exists():
        raise FileNotFoundError(f"Prompt template not found at {role_path}")
    role = role_path.read_text(encoding="utf-8").strip()
    style_text = _resolve_output_style_text(output_style)
    if style_text:
        role = f"{role}\n\n## 長さと構成\n{style_text}"
    return role


def _with_vault_context(vault_notes: Sequence[VaultNote], context):
    """Prepend rendered Vault notes to GPT Researcher's report context."""
    vault_text = render_vault_notes(vault_notes)
    if not vault_text:
        return context
    if not context:
        return vault_text
    if isinstance(context, list):
        return [
            {
                "title": "Vaultの参考記録",
                "url": "",
                "content": vault_text,
            },
            *context,
        ]
    return f"{vault_text}\n\n{context}"


async def _run_gpt_researcher(
    query: str,
    *,
    output_style: Optional[str] = None,
    vault_notes: Optional[Sequence[VaultNote]] = None,
) -> str:
    mcp_configs = _build_gpt_researcher_mcp_configs()
    logger.info(
        "GPT Researcher started source=gpt-researcher query_len=%d "
        "vault_notes=%d mcp_servers=%s models=%s",
        len(query or ""),
        len(vault_notes or []),
        ",".join(server["name"] for server in mcp_configs) or "off",
        _model_names_for_mode(RESEARCH_MODE_DEEP),
    )
    try:
        from gpt_researcher import GPTResearcher
    except Exception as exc:
        raise RuntimeError(
            "gpt_researcher package is required for research agent"
        ) from exc

    with _gpt_researcher_environment(mcp_configs=mcp_configs):
        researcher = GPTResearcher(
            query=query,
            report_type="research_report",
            agent="Research Editor",
            role=_build_gpt_researcher_role(output_style),
            mcp_configs=mcp_configs,
            verbose=False,
        )
        await researcher.conduct_research()
        if vault_notes:
            report = await researcher.write_report(
                ext_context=_with_vault_context(vault_notes, researcher.context)
            )
        else:
            report = await researcher.write_report()
    return (report or "").strip()


def _build_gpt_researcher_mcp_configs() -> list[dict]:
    """Build the MCP server configs passed to GPT Researcher.

    Each server can be disabled under
    ``research.deep.gpt_researcher.mcp`` (``my_knowledge_search`` /
    ``last30days``). ``last30days`` is registered only when it is enabled and
    ``last30days_mcp_bin`` is set. ``args`` must be a list: GPT Researcher
    forwards it as-is to the stdio client.
    """
    mcp_configs: list[dict] = []

    if config.RESEARCH_GPT_RESEARCHER_MCP_KNOWLEDGE_SEARCH_ENABLED:
        mcp_script = config.RESEARCH_VECTORSEARCH_MCP_SCRIPT
        if mcp_script and not os.path.isabs(mcp_script):
            mcp_script = os.path.join(config.RESEARCH_VECTORSEARCH_DIR, mcp_script)
        mcp_configs.append(
            {
                "name": "my_knowledge_search",
                "command": "uv",
                "args": [
                    "--directory",
                    config.RESEARCH_VECTORSEARCH_DIR,
                    "run",
                    mcp_script,
                ],
            }
        )

    last30days_bin = config.RESEARCH_GPT_RESEARCHER_LAST30DAYS_MCP_BIN
    if config.RESEARCH_GPT_RESEARCHER_MCP_LAST30DAYS_ENABLED and last30days_bin:
        mcp_configs.append(
            {
                "name": "last30days",
                "command": os.path.expanduser(last30days_bin),
                "args": [],
                "env": {"LAST30DAYS_MCP_ALLOW_BROWSER_COOKIES": "true"},
            }
        )

    return mcp_configs


def _run_web_search(query: str) -> str:
    try:
        from obsidian_ai_hub.handler.web_search import web_search
    except Exception as exc:
        raise RuntimeError("web_search tool is required for web research") from exc

    try:
        results = web_search.invoke({"query": query, "k": 5})
    except Exception as exc:
        raise RuntimeError("web_search failed") from exc

    return (results or "").strip()


def _run_web_search_with_raw_theme(theme: str) -> str:
    rendered_prompt = prompt.render_prompt(
        config.RESEARCH_QUERY_GENERATION_PROMPT_PATH, {"theme": theme}
    )
    search_query = llm_client.generate_llm_response(
        provider=config.RESEARCH_QUERY_GENERATION_PROVIDER,
        model=config.RESEARCH_QUERY_GENERATION_MODEL,
        prompt=rendered_prompt,
        temperature=0.0,
        max_tokens=512,
    ).strip()
    logger.info("Generated Tavily search query for theme '%s'", theme)
    return _run_web_search(search_query)


def conduct_research(
    prompt: str,
    *,
    mode: str = RESEARCH_MODE_INTERNAL,
    output_style: Optional[str] = None,
    project_id: Optional[int] = None,
    vault_notes: Optional[Sequence[VaultNote]] = None,
) -> str:
    output_style = (
        _normalize_optional_text(output_style) or config.RESEARCH_DEFAULT_OUTPUT_STYLE
    )
    normalized_mode = _normalize_research_mode(mode)

    if normalized_mode == RESEARCH_MODE_INTERNAL:
        body = llm_client.generate_llm_response(
            provider=config.RESEARCH_INTERNAL_PROVIDER,
            model=config.RESEARCH_INTERNAL_MODEL,
            prompt=prompt,
            temperature=0.2,
            max_tokens=8000,
        )
        return _require_non_empty_report(body, "internal-llm")

    if normalized_mode == RESEARCH_MODE_WEB:
        from obsidian_ai_hub.handler.web_search import web_search
        from obsidian_ai_hub.handler.web_extract import web_extract

        body = llm_client.generate_llm_response_with_tools(
            provider=config.RESEARCH_WEB_PROVIDER,
            model=config.RESEARCH_WEB_MODEL,
            prompt=prompt,
            tools=[web_search, web_extract],
            temperature=0.2,
            max_tokens=8000,
            max_iterations=3,
        )
        return _require_non_empty_report(body, "tavily-search")

    if normalized_mode == RESEARCH_MODE_PROJECT:
        if project_id is None:
            raise ValueError("project research mode requires a project_id")
        from obsidian_ai_hub.research.coding_research import (
            run_project_research_report,
        )

        return run_project_research_report(prompt, project_id=project_id)

    report = asyncio.run(
        _run_gpt_researcher(
            prompt,
            output_style=output_style,
            vault_notes=vault_notes,
        )
    )
    return _require_non_empty_report(report, "GPT Researcher")


def build_markdown(
    title: str,
    body: str,
    generated_at: Optional[str] = None,
    *,
    source: str = "gpt-researcher",
    output_style: Optional[str] = None,
) -> str:
    if generated_at is None:
        generated_at = datetime.now(timezone.utc).astimezone().isoformat()

    frontmatter = [
        "---\n",
        f"title: {title}\n",
        "status: researched\n",
        f"generated_at: {generated_at}\n",
        f"source: {source}\n",
        f"output_style: {output_style or config.RESEARCH_DEFAULT_OUTPUT_STYLE}\n",
        "---\n",
        "\n",
    ]
    body_text = body.rstrip()
    if body_text:
        body_text += "\n"
    return "".join(frontmatter) + body_text


def make_research_filename(title: str) -> str:
    safe = title.translate({ord(char): "_" for char in INVALID_FILENAME_CHARS})
    safe = safe.strip()
    if not safe:
        return "untitled.md"
    return f"{_truncate_filename_base(safe)}.md"


def _truncate_filename_base(base: str) -> str:
    encoded = base.encode("utf-8")
    if len(encoded) <= MAX_FILENAME_BYTES:
        return base

    trimmed = encoded[:MAX_FILENAME_BYTES]
    while trimmed:
        try:
            return trimmed.decode("utf-8")
        except UnicodeDecodeError:
            trimmed = trimmed[:-1]
    return "untitled"


def write_lines_atomic(path: Path, lines: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=str(path.parent),
        delete=False,
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.writelines(lines)
            tmp.flush()
            os.fsync(tmp.fileno())
        except Exception:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise


def save_markdown(path: Path, content: str) -> None:
    write_lines_atomic(path, [content])


def _resolve_project_label(project_id: Optional[int]) -> Optional[str]:
    if project_id is None:
        return None
    try:
        from obsidian_ai_hub.web.services.projects import get_project_detail

        project = get_project_detail(int(project_id))
    except Exception:
        logger.exception("Failed to resolve project %s for research", project_id)
        return None
    if not project:
        return None
    name = project.get("display_name") or project.get("normalized_name") or ""
    path = project.get("project_path") or ""
    if name and path:
        return f"{name} ({path})"
    return name or path or None


def resolve_research_route(
    theme: str,
    *,
    direction: Optional[str] = None,
    why_now: Optional[str] = None,
    mode: str = "auto",
    context: Optional[str] = None,
    project_id: Optional[int] = None,
) -> ResolvedResearchRoute:
    """Resolve the execution mode and project for a theme.

    In ``auto`` mode an explicit ``project_id`` wins. Otherwise the router may
    return a high-confidence registered Git project, in which case the mode is
    overridden to ``project``. Any unusable router response falls back to the
    normal routing result.
    """
    resolved_mode = mode
    resolved_project_id = project_id
    if mode == "auto":
        if project_id is not None:
            resolved_mode = RESEARCH_MODE_PROJECT
        else:
            decision = route_research_topic(
                theme,
                why_now=why_now,
                direction=direction,
            )
            resolved_mode = decision.mode
            if decision.mode == RESEARCH_MODE_PROJECT:
                resolved_project_id = decision.project_id

    normalized_mode = _normalize_research_mode(resolved_mode)
    vault_notes: list[VaultNote] = []
    if normalized_mode == RESEARCH_MODE_PROJECT:
        if resolved_project_id is None:
            raise ValueError("project research mode requires a project_id")
        combined_context = ""
    else:
        vault_notes = _load_vault_notes(theme)
        if normalized_mode == RESEARCH_MODE_DEEP:
            # Keep Vault material out of the search query; it is injected into
            # the report context only.
            combined_context = collect_research_context(
                theme,
                context,
                include_activity=False,
                include_vault=False,
                vault_notes=vault_notes,
            )
        else:
            combined_context = collect_research_context(
                theme, context, vault_notes=vault_notes
            )

    logger.info(
        "Resolved research mode for theme '%s': %s (project=%s)",
        theme,
        normalized_mode,
        resolved_project_id,
    )
    return ResolvedResearchRoute(
        mode=normalized_mode,
        project_id=resolved_project_id,
        context=combined_context,
        vault_notes=vault_notes,
    )


def _produce_research_report(
    theme: str,
    route: ResolvedResearchRoute,
    *,
    direction: Optional[str] = None,
    why_now: Optional[str] = None,
    output_style: Optional[str] = None,
) -> ResearchReport:
    title = generate_research_title(theme)

    if route.mode == RESEARCH_MODE_PROJECT:
        # Stage 1: Coding CLI read-only investigation
        p1 = build_research_prompt(
            theme,
            mode=RESEARCH_MODE_PROJECT,
            direction=direction,
            why_now=why_now,
            output_style=output_style,
            project_label=_resolve_project_label(route.project_id),
        )
        code_investigation_result = conduct_research(
            p1,
            mode=RESEARCH_MODE_PROJECT,
            output_style=output_style,
            project_id=route.project_id,
        )
        if not code_investigation_result or not code_investigation_result.strip():
            logger.warning(
                "Research produced an empty report mode=%s source=%s body_len=0 models=%s",
                route.mode,
                _source_for_mode(route.mode),
                _model_names_for_mode(route.mode),
            )
            raise RuntimeError(f"Coding CLI {_EMPTY_REPORT_SUFFIX}")

        # Stage 2: Deep research with GPT Researcher using code investigation result
        deep_template_path = config.RESEARCH_PROJECT_DEEP_PROMPT_PATH
        if not deep_template_path.exists():
            raise FileNotFoundError(f"Prompt template not found at {deep_template_path}")
        with open(deep_template_path, "r", encoding="utf-8") as f:
            deep_template_text = f.read()
        if "code_research_section" not in deep_template_text:
            raise ValueError(
                f"Prompt template '{deep_template_path.name}' is missing required placeholder '${{code_research_section}}' for project research mode."
            )

        direction_text = _normalize_optional_text(direction)
        direction_section = f"\n## 調査方向:\n{direction_text}\n" if direction_text else ""
        why_now_text = _normalize_optional_text(why_now)
        why_now_section = f"\n## 調べたい背景:\n{why_now_text}\n" if why_now_text else ""
        output_style_text = _resolve_output_style_text(output_style)
        code_research_section = f"\n\n## コード調査結果:\n{code_investigation_result.strip()}"

        p2 = prompt.render_prompt(
            deep_template_path,
            {
                "theme": theme,
                "direction_section": direction_section,
                "why_now_section": why_now_section,
                "context_section": "",
                "output_style_text": output_style_text,
                "code_research_section": code_research_section,
            },
        )

        report_body = asyncio.run(
            _run_gpt_researcher(p2, output_style=output_style)
        )
        report_body = (report_body or "").strip()
        if not report_body:
            logger.warning(
                "Research produced an empty report mode=%s source=%s body_len=0 models=%s",
                route.mode,
                _source_for_mode(route.mode),
                _model_names_for_mode(route.mode),
            )
            raise RuntimeError(f"GPT Researcher {_EMPTY_REPORT_SUFFIX}")

        source = _source_for_mode(route.mode)
    else:
        p = build_research_prompt(
            theme,
            mode=route.mode,
            context=route.context,
            output_style=output_style,
            why_now=why_now,
            direction=direction,
            project_label=_resolve_project_label(route.project_id),
        )
        report_body = conduct_research(
            p,
            mode=route.mode,
            output_style=output_style,
            project_id=route.project_id,
            vault_notes=route.vault_notes,
        )
        # Artifact source is the single source of truth for logging; the
        # human-readable error name is derived from it for the exception only.
        source = _source_for_mode(route.mode)
        error_source = {"gpt-researcher": "GPT Researcher"}.get(source, source)
        # Defensive re-validation: mocked conduct_research in tests (or a
        # future provider path) must not let an empty body become an artifact.
        try:
            report_body = _require_non_empty_report(report_body, error_source)
        except RuntimeError:
            logger.warning(
                "Research produced an empty report mode=%s source=%s body_len=0 models=%s",
                route.mode,
                source,
                _model_names_for_mode(route.mode),
            )
            raise

    if route.vault_notes:
        report_body = rewrite_vault_links(report_body, route.vault_notes)

    body = f"## テーマ\n{theme}\n\n## 調査結果レポート\n{report_body}"
    markdown = build_markdown(title, body, source=source, output_style=output_style)
    logger.info(
        "Research report ready mode=%s source=%s body_len=%d markdown_len=%d models=%s",
        route.mode,
        source,
        len(report_body),
        len(markdown),
        _model_names_for_mode(route.mode),
    )

    return ResearchReport(title=title, mode=route.mode, markdown=markdown)


def _persist_resolved_project(
    theme_id: str,
    job_id: str,
    previous_project_id: Optional[int],
) -> Callable[[ResolvedResearchRoute], None]:
    """Build a callback that persists an auto-selected project before execution.

    The theme and job rows are updated in the same transaction so a job never
    runs the coding agent without a matching persisted project scope.
    """

    def _persist(route: ResolvedResearchRoute) -> None:
        if route.mode != RESEARCH_MODE_PROJECT:
            return
        if _same_project_scope(route.project_id, previous_project_id):
            return
        from obsidian_ai_hub.research import db

        db.assign_project(theme_id, job_id, route.project_id)
        logger.info(
            "Persisted auto-selected project %s for theme %s (job=%s)",
            route.project_id,
            theme_id,
            job_id,
        )

    return _persist


def run_research(
    theme: str,
    *,
    direction: Optional[str] = None,
    why_now: Optional[str] = None,
    mode: str = "auto",
    context: Optional[str] = None,
    output_style: Optional[str] = None,
    project_id: Optional[int] = None,
    on_route_resolved: Optional[
        Callable[[ResolvedResearchRoute], None]
    ] = None,
) -> ResearchReport:
    route = resolve_research_route(
        theme,
        direction=direction,
        why_now=why_now,
        mode=mode,
        context=context,
        project_id=project_id,
    )
    if on_route_resolved is not None:
        on_route_resolved(route)
    return _produce_research_report(
        theme,
        route,
        direction=direction,
        why_now=why_now,
        output_style=output_style,
    )


def run_theme_research(
    theme_id: str,
    mode: str = "auto",
    output_style: Optional[str] = None,
) -> Optional[dict]:
    from obsidian_ai_hub.research import db

    theme_obj = db.get_theme(theme_id)
    if theme_obj is None:
        logger.error("Theme not found: %s", theme_id)
        return None

    job = db.create_job(theme_id, project_id=theme_obj.get("project_id"))
    job_id = job["job_id"]

    logger.info(
        "Research job started job_id=%s requested_mode=%s models=%s",
        job_id,
        mode,
        _model_names_for_mode(mode),
    )
    try:
        db.update_job(job_id, status="running")
        report = run_research(
            theme=theme_obj["theme"],
            direction=theme_obj.get("direction"),
            why_now=theme_obj.get("why_now"),
            mode=mode,
            output_style=output_style,
            project_id=theme_obj.get("project_id"),
            on_route_resolved=_persist_resolved_project(
                theme_id, job_id, theme_obj.get("project_id")
            ),
        )
        db.update_job(
            job_id,
            status="succeeded",
            generated_title=report.title,
            mode=report.mode,
            markdown=report.markdown,
        )
        logger.info(
            "Research succeeded for theme '%s' (job=%s)", theme_obj["theme"], job_id
        )
        logger.info(
            "Research job completed job_id=%s mode=%s source=%s markdown_len=%d models=%s",
            job_id,
            report.mode,
            _source_for_mode(report.mode),
            len(report.markdown or ""),
            _model_names_for_mode(report.mode),
        )
    except Exception as exc:
        logger.exception("Research failed for theme '%s'", theme_obj["theme"])
        if _is_empty_report_error(exc):
            logger.warning(
                "Research produced an empty report job_id=%s requested_mode=%s body_len=0 models=%s",
                job_id,
                mode,
                _model_names_for_mode(mode),
            )
        db.update_job(
            job_id,
            status="failed",
            error=str(exc),
        )

    return db.latest_job(theme_id)


def cleanup_stale_jobs() -> None:
    from obsidian_ai_hub.research import db

    conn = db._get_db()
    try:
        with conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT job_id FROM research_jobs WHERE status IN ('pending', 'running')"
            )
            jobs = cursor.fetchall()
            for row in jobs:
                job_id = row["job_id"]
                cursor.execute(
                    "UPDATE research_jobs SET status = 'failed', error = ?, finished_at = ? WHERE job_id = ?",
                    ("サーバー再起動により中断", db.get_current_timestamp(), job_id),
                )
            if jobs:
                logger.info("Cleaned up %d stale jobs on startup", len(jobs))
    except Exception:
        logger.exception("Failed to clean up stale jobs on startup")
    finally:
        conn.close()


def _same_project_scope(left: Optional[int], right: Optional[int]) -> bool:
    if left is None or right is None:
        return left is None and right is None
    try:
        return int(left) == int(right)
    except (TypeError, ValueError):
        return False


def get_or_create_theme_and_job(
    theme: str,
    mode: str = "auto",
    context: Optional[str] = None,
    output_style: Optional[str] = None,
    project_id: Optional[int] = None,
) -> tuple[dict, dict]:
    from obsidian_ai_hub.research import db

    if not theme or not theme.strip():
        raise ValueError("Theme must not be empty or blank")

    normalized = db.normalize_theme_key(theme)
    existing = db.find_exact_duplicate(normalized)

    if (
        existing
        and existing.get("status") == "approved"
        and _same_project_scope(existing.get("project_id"), project_id)
    ):
        theme_id = existing["theme_id"]
        theme_rec = existing
        logger.info("Reusing existing approved theme %s for re-research", theme_id)
    else:
        theme_rec = db.create_theme(
            theme=theme.strip(),
            direction=context or None,
            why_now=context or None,
            kind="explore",
            confidence=1.0,
            status="candidate",
            project_id=project_id,
        )
        theme_id = theme_rec["theme_id"]

    job_rec = db.create_job(theme_id, project_id=theme_rec.get("project_id"))

    theme_rec["latest_job"] = {
        "job_id": job_rec["job_id"],
        "status": job_rec["status"],
        "generated_title": job_rec.get("generated_title"),
        "mode": job_rec.get("mode"),
        "error": job_rec.get("error"),
        "started_at": job_rec.get("started_at"),
        "finished_at": job_rec.get("finished_at"),
        "project_id": job_rec.get("project_id"),
    }

    return theme_rec, job_rec


def _claim_research_job(job_id: str) -> Optional[dict]:
    """Atomically claim a pending research job.

    Uses a conditional UPDATE that only affects rows whose status is
    ``'pending'``, and inspects the affected-row count to determine
    ownership. Returns the updated job dict on success, or ``None`` if
    the job did not exist or was already claimed by another caller.
    """
    from obsidian_ai_hub.research import db as research_db

    conn = research_db.get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE research_jobs SET status = 'running' WHERE job_id = ? AND status = 'pending'",
            (job_id,),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None
        conn.commit()
        return research_db.get_job(job_id, conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute_research_job_sync(
    theme_id: str,
    job_id: str,
    mode: str = "auto",
    output_style: Optional[str] = None,
    context: Optional[str] = None,
) -> dict:
    from obsidian_ai_hub.research import db

    job = _claim_research_job(job_id)
    if job is None:
        logger.warning(
            "Job %s could not be claimed (already claimed or nonexistent), refusing to re-run.",
            job_id,
        )
        return db.get_job(job_id) or {}

    theme_obj = db.get_theme(theme_id)
    if theme_obj is None:
        err_msg = f"Theme {theme_id} not found"
        logger.error(err_msg)
        db.update_job(job_id, status="failed", error=err_msg)
        return db.get_job(job_id)

    logger.info(
        "Research job started job_id=%s requested_mode=%s models=%s",
        job_id,
        mode,
        _model_names_for_mode(mode),
    )
    try:
        report = run_research(
            theme=theme_obj["theme"],
            direction=theme_obj.get("direction"),
            why_now=theme_obj.get("why_now"),
            mode=mode,
            context=context,
            output_style=output_style,
            project_id=theme_obj.get("project_id"),
            on_route_resolved=_persist_resolved_project(
                theme_id, job_id, theme_obj.get("project_id")
            ),
        )

        db.update_job(
            job_id,
            status="succeeded",
            generated_title=report.title,
            mode=report.mode,
            markdown=report.markdown,
        )
        logger.info(
            "Research succeeded for theme '%s' (job=%s)", theme_obj["theme"], job_id
        )
        logger.info(
            "Research job completed job_id=%s mode=%s source=%s markdown_len=%d models=%s",
            job_id,
            report.mode,
            _source_for_mode(report.mode),
            len(report.markdown or ""),
            _model_names_for_mode(report.mode),
        )

        try:
            save_research_to_vault(theme_id, job_id=job_id)

            if theme_obj.get("status") == "candidate":
                db.set_status(theme_id, "approved", reviewed_by="system")
                logger.info("Theme %s status set to approved", theme_id)

        except Exception as save_exc:
            save_err = f"Failed to save research to vault: {str(save_exc)}"
            logger.exception(save_err)
            db.update_job(job_id, status="failed", error=save_err)

    except Exception as exc:
        err_msg = str(exc) or "Research process failed"
        logger.exception("Research failed for theme '%s'", theme_obj["theme"])
        if _is_empty_report_error(exc):
            logger.warning(
                "Research produced an empty report job_id=%s requested_mode=%s body_len=0 models=%s",
                job_id,
                mode,
                _model_names_for_mode(mode),
            )
        db.update_job(job_id, status="failed", error=err_msg)

    return db.get_job(job_id)


def submit_research_job_bg(
    theme_id: str,
    job_id: str,
    mode: str = "auto",
    output_style: Optional[str] = None,
    context: Optional[str] = None,
):
    future = _research_executor.submit(
        execute_research_job_sync, theme_id, job_id, mode, output_style, context
    )

    def done_callback(fut):
        try:
            fut.result()
        except Exception as exc:
            logger.exception(
                "Background research job %s failed with uncaught exception", job_id
            )
            from obsidian_ai_hub.research import db

            db.update_job(job_id, status="failed", error=str(exc))

    future.add_done_callback(done_callback)
    return future


def save_research_to_vault(theme_id: str, job_id: Optional[str] = None) -> Optional[Path]:
    from obsidian_ai_hub.research import db

    theme_obj = db.get_theme(theme_id)
    if theme_obj is None:
        logger.error("Theme not found: %s", theme_id)
        return None

    if job_id:
        job = db.get_job(job_id)
    else:
        job = db.latest_job(theme_id)

    if job is None or job.get("status") != "succeeded" or not job.get("markdown"):
        logger.error("No successful research job")
        return None

    # Idempotent: already published with existing file — skip
    if job.get("output_path") and job.get("is_published") == 1:
        existing_file = Path(job["output_path"])
        if existing_file.exists():
            logger.info("Vault output already published at %s, skipping.", existing_file)
            return existing_file
        else:
            logger.warning("output_path is set but file missing: %s, rewriting.", existing_file)

    # Always use <safe_title>_<job_id>.md for deterministic output
    title = job.get("generated_title") or theme_obj["theme"]
    filename = make_research_filename(title)
    output_dir = config.RESEARCH_OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)

    stem = output_dir / filename
    stem_path = stem.with_suffix("")
    job_id_slug = job["job_id"].replace(":", "_").replace("/", "_")
    output_path = output_dir / f"{stem_path.name}_{job_id_slug}.md"

    db.update_job(job["job_id"], output_path=str(output_path))

    save_markdown(output_path, job["markdown"])
    db.update_job(job["job_id"], is_published=1)
    logger.info("Saved research to Vault: %s", output_path)
    return output_path


def main(
    theme: Optional[str] = None,
    *,
    context: Optional[str] = None,
    mode: str = "auto",
    output_style: Optional[str] = None,
    project_id: Optional[int] = None,
) -> ResearchRunResult:

    result = ResearchRunResult()
    if theme is None:
        logger.error(
            "--research-agent --theme <theme> is required (queue mode removed)"
        )
        return result

    try:
        theme_rec, job_rec = get_or_create_theme_and_job(
            theme=theme,
            mode=mode,
            context=context,
            output_style=output_style,
            project_id=project_id,
        )

        job = execute_research_job_sync(
            theme_id=theme_rec["theme_id"],
            job_id=job_rec["job_id"],
            mode=mode,
            output_style=output_style,
        )

        if job and job.get("status") == "succeeded":
            result.success_count += 1
        else:
            logger.error("Research failed for theme '%s'", theme)
            result.error_count += 1
            result.error_topics.append(theme)
    except Exception:
        logger.exception("Failed to process research theme: %s", theme)
        result.error_count += 1
        result.error_topics.append(theme or "(unknown)")

    logger.info(
        "Research agent finished: success=%s error=%s",
        result.success_count,
        result.error_count,
    )
    if result.error_topics:
        logger.info("Failed topics: %s", ", ".join(result.error_topics))

    return result


def run_approved_suggestion(ctx) -> "HitlResult":
    from obsidian_ai_hub.hitl.dispatcher import HitlResult
    from obsidian_ai_hub.hitl.service import update_checkpoint
    from obsidian_ai_hub.research import db
    import json

    answer = ctx.answers_by_question_key.get("action")
    if not answer:
        answer = ctx.answers_by_question_key.get("approve")
    if not answer:
        return HitlResult.fail("Action answer not found in active question set answers.")

    if isinstance(answer, dict):
        answer = answer.get("value", answer)

    comment = None
    raw_answer = None
    if getattr(ctx, "raw_answers_by_question_key", None) is not None:
        raw_answer = ctx.raw_answers_by_question_key.get("action") or ctx.raw_answers_by_question_key.get("approve")
    else:
        # Fallback to DB lookup
        from obsidian_ai_hub.hitl.store import get_questions_by_set, get_run
        run = get_run(ctx.run_id, conn=ctx.conn)
        if run and run.get("active_question_set_id"):
            questions = get_questions_by_set(ctx.run_id, run["active_question_set_id"], conn=ctx.conn)
            for q in questions:
                if q["question_key"] in ("action", "approve"):
                    raw_answer = q["answer"]
                    break

    if isinstance(raw_answer, dict):
        comment = raw_answer.get("comment")

    if comment and not comment.strip():
        comment = None

    cp = {}
    if ctx.checkpoint:
        try:
            cp = json.loads(ctx.checkpoint)
        except (json.JSONDecodeError, TypeError):
            pass
    theme_id = cp.get("theme_id") or ctx.checkpoint

    # Legacy rjob_ checkpoints: extract theme_id from the referenced job
    if theme_id and isinstance(theme_id, str) and theme_id.startswith("rjob_"):
        legacy_job = db.get_job(theme_id, conn=ctx.conn)
        if not legacy_job:
            return HitlResult.fail(f"Legacy checkpoint {ctx.checkpoint} references nonexistent job")
        theme_id = legacy_job["theme_id"]
        # Migrate to new JSON format
        new_cp = json.dumps({"theme_id": theme_id, "phase": "awaiting_approval"})
        update_checkpoint(ctx.run_id, checkpoint=new_cp, conn=ctx.conn)
        cp = {"theme_id": theme_id, "phase": "awaiting_approval"}

    if not theme_id:
        return HitlResult.fail(f"Invalid or missing theme_id in checkpoint: {ctx.checkpoint}")

    # Normalize the single-select action into approve/reject plus an optional
    # rejection reason. Legacy scalar values ("approve" / "reject") stay valid.
    status = None
    decision = None
    reason = None
    if answer == "approve":
        status = "approved"
        decision = "approved"
    elif answer == "reject":
        status = "rejected"
        decision = "rejected"
    elif isinstance(answer, str) and answer.startswith("reject:"):
        status = "rejected"
        decision = "rejected"
        reason = answer.split(":", 1)[1].strip()
        if reason not in db.ALLOWED_FEEDBACK_REASONS:
            reason = "other"
    else:
        return HitlResult.fail(f"Invalid action choice: {answer}")

    # Save the theme status and the user feedback in the same DB operation.
    saved = db.set_theme_feedback(
        theme_id,
        status=status,
        decision=decision,
        reason=reason,
        comment=comment,
        reviewed_by="user",
        conn=ctx.conn,
    )
    if saved is None:
        return HitlResult.fail(f"Theme {theme_id} not found when saving feedback")

    if decision == "rejected":
        return HitlResult.complete(checkpoint=json.dumps({**cp, "phase": "rejected"}))

    job_id = cp.get("job_id")

    if not job_id:
        theme_obj = db.get_theme(theme_id, conn=ctx.conn)
        job = db.create_job(
            theme_id,
            conn=ctx.conn,
            project_id=(theme_obj or {}).get("project_id"),
        )
        job_id = job["job_id"]
        new_cp = json.dumps({"theme_id": theme_id, "job_id": job_id, "phase": "job_created"})
        update_checkpoint(ctx.run_id, checkpoint=new_cp, conn=ctx.conn)
        cp = {"theme_id": theme_id, "job_id": job_id, "phase": "job_created"}

    job = db.get_job(job_id)
    js = job.get("status") if job else None

    if js == "succeeded":
        save_research_to_vault(theme_id, job_id)
        new_cp = json.dumps({"theme_id": theme_id, "job_id": job_id, "phase": "published"})
        update_checkpoint(ctx.run_id, checkpoint=new_cp, conn=ctx.conn)
        return HitlResult.complete(checkpoint=new_cp)

    if js == "running":
        return HitlResult.fail("Research job already running elsewhere", checkpoint=ctx.checkpoint)

    if js == "failed":
        return HitlResult.fail(f"Research job previously failed: {job.get('error', 'unknown')}", checkpoint=ctx.checkpoint)

    if js is None:
        return HitlResult.fail(f"Research job {job_id} not found", checkpoint=ctx.checkpoint)

    # js == "pending" — run research
    job = execute_research_job_sync(theme_id, job_id, context=comment)
    js = job.get("status") if job else None

    if js == "succeeded":
        new_cp = json.dumps({"theme_id": theme_id, "job_id": job_id, "phase": "published"})
        update_checkpoint(ctx.run_id, checkpoint=new_cp, conn=ctx.conn)
        return HitlResult.complete(checkpoint=new_cp)
    else:
        error_msg = job.get("error") if job else "Research execution failed"
        return HitlResult.fail(error_msg, checkpoint=ctx.checkpoint)
