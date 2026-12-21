"""LLM streaming, message construction and tool-call validation helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Sequence

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage

from obsidian_ai_hub.agents.attachments import (
    document_attachment_text,
    is_image_attachment,
    truncate_document_text,
)
from obsidian_ai_hub.utils import config
from obsidian_ai_hub.utils.llm_client import (
    _ai_message_from_chunk,
    _content_to_stream_delta,
    _logged_astream,
)
from obsidian_ai_hub.utils.prompt import render_prompt

from .common import DEFAULT_AGENT_MAX_TOKENS, logger, runtime_facade

def _truncate(text: str, limit: int, suffix: str) -> str:
    """Truncate text at code-point boundary; str slicing is already safe."""
    if len(text) <= limit:
        return text
    return text[:limit] + suffix


def _format_sse(data: Dict[str, Any]) -> str:
    """Format data dict as SSE string payload."""
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _tool_chunk_value(chunk: Any, key: str) -> Any:
    """Read a LangChain ``ToolCallChunk`` field without parsing its args."""
    if isinstance(chunk, dict):
        return chunk.get(key)
    return getattr(chunk, key, None)


def _tool_chunk_index(chunk: Any) -> Optional[int]:
    """Return a provider tool-call index when it is a valid integer."""
    index = runtime_facade()._tool_chunk_value(chunk, "index")
    if isinstance(index, int) and not isinstance(index, bool):
        return index
    return None


def _call_key(iteration: int, index: int) -> str:
    """Stable live-only identity for a provider tool-call stream."""
    return f"{iteration}:{index}"


def generate_session_title(
    user_content: str,
    assistant_content: str,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    prompt_path: Optional[Any] = None,
) -> str:
    """Generate a short session title based on initial user and assistant exchange.

    Uses specified or configured provider, model, and prompt template.
    Returns clean title string (max 30 chars).
    """
    prov = (provider or "").strip() or getattr(config, "AGENT_TITLE_GENERATION_PROVIDER", "openai")
    mdl = (model or "").strip() or getattr(config, "AGENT_TITLE_GENERATION_MODEL", "gpt-5.4-mini")
    raw_path = prompt_path or getattr(config, "AGENT_TITLE_PROMPT_PATH", None)
    tmpl_path = Path(raw_path) if raw_path is not None else None

    if tmpl_path is None or not tmpl_path.exists():
        # Fallback inline template if file is missing
        prompt = (
            "ユーザーとアシスタントの最初の会話に基づいて、15文字前後の短い日本語タイトルを1つ作成してください。"
            "タイトル以外の余計な文字を含めないでください。\n\n"
            f"ユーザー: {user_content}\nアシスタント: {assistant_content}"
        )
    else:
        ctx = {
            "user_message": user_content,
            "assistant_message": assistant_content,
        }
        prompt = render_prompt(tmpl_path, ctx)

    raw_title = runtime_facade().generate_llm_response(
        provider=prov,
        model=mdl,
        prompt=prompt,
        temperature=0.7,
        max_tokens=256,
    )

    clean = raw_title.strip().strip('"\'「」')
    # If LLM produces multi-line response, take the first non-empty line
    lines = [line.strip() for line in clean.splitlines() if line.strip()]
    first_line = lines[0] if lines else clean
    return runtime_facade()._truncate(first_line, 30, "")


def _build_user_message(
    provider: str,
    text: str,
    attachments: Optional[Sequence[Dict[str, Any]]] = None,
    *,
    document_char_budget: Optional[int] = None,
) -> HumanMessage:
    """Build a ``HumanMessage`` for a user turn, including attachments.

    Extracted document attachments are appended to the text content for every
    provider (including text-only ``local``). Images become multimodal
    ``image_url`` blocks for non-``local`` providers; ``local`` drops images
    with a warning, matching ``llm_client._prepare_messages`` behaviour.
    ``document_char_budget`` caps historical document text re-injected across
    prior turns while keeping the most recent turns first.
    """
    safe_text = text or ""
    if not attachments:
        return HumanMessage(content=safe_text)

    remaining_doc_chars = document_char_budget
    document_texts: list[str] = []
    image_blocks: list[Dict[str, Any]] = []
    dropped_images = 0
    for item in attachments:
        if not isinstance(item, dict):
            continue
        if is_image_attachment(item):
            if provider == "local":
                # Do not copy/build base64 data URLs that this provider drops.
                dropped_images += 1
                continue
            mime_type = str(item.get("mime_type") or "").strip()
            data = str(item.get("data") or "").strip()
            image_blocks.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime_type};base64,{data}"},
                }
            )
            continue
        document_text = document_attachment_text(item)
        if document_text:
            if remaining_doc_chars is None:
                document_texts.append(document_text)
            elif remaining_doc_chars > 0:
                clipped = truncate_document_text(document_text, remaining_doc_chars)
                document_texts.append(clipped)
                remaining_doc_chars -= len(clipped)
            else:
                name = str(item.get("name") or "").strip() or "添付ファイル"
                document_texts.append(f"[添付ファイル: {name}]\n（内容は省略されました）")
            continue
        # Skip malformed attachments instead of feeding the LLM a bogus block.
        logger.warning("Skipping attachment with missing content or type.")

    if dropped_images:
        logger.warning(
            "Provider 'local' does not support multimodal input; dropping %d "
            "image attachment(s) from this user turn.",
            dropped_images,
        )

    text_parts = [safe_text, *document_texts] if safe_text else document_texts
    composed_text = "\n\n".join(text_parts)
    if not image_blocks:
        return HumanMessage(content=composed_text)
    return HumanMessage(
        content=[{"type": "text", "text": composed_text}, *image_blocks]
    )


async def _stream_llm_turn(
    llm: Any,
    messages: List[BaseMessage],
    provider: str,
    model: str,
    iteration: int,
    prompt_for_log: str,
    max_tokens: int = DEFAULT_AGENT_MAX_TOKENS,
    out_call_info: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[tuple[str, Any], None]:
    """Yield live text/tool-detection events, then one aggregated AI message.

    Tool-call chunks are used only to identify a call for the UI.  Their JSON
    arguments are never parsed here; execution is based exclusively on the
    fully aggregated ``AIMessage.tool_calls`` emitted at the end.
    """
    facade = runtime_facade()
    aggregate: Optional[AIMessageChunk] = None
    detected_call_keys: set[str] = set()

    async for chunk in _logged_astream(
        llm,
        messages,
        provider,
        model,
        temperature=0.7,
        max_tokens=max_tokens,
        prompt_for_log=prompt_for_log,
        out_call_info=out_call_info,
    ):
        aggregate = chunk if aggregate is None else aggregate + chunk

        delta = _content_to_stream_delta(chunk.content)
        if delta:
            yield "text", delta

        for tool_chunk in getattr(chunk, "tool_call_chunks", None) or []:
            index = facade._tool_chunk_index(tool_chunk)
            name = facade._tool_chunk_value(tool_chunk, "name")
            if index is None or not isinstance(name, str) or not name:
                continue

            call_key = facade._call_key(iteration, index)
            if call_key not in detected_call_keys:
                detected_call_keys.add(call_key)
                yield (
                    "tool_call_detected",
                    {
                        "type": "tool_call_detected",
                        "call_key": call_key,
                        "tool_name": name,
                        "iteration": iteration,
                    },
                )

    if aggregate is None:
        # _logged_astream normally raises this itself.  Keeping this guard at
        # the conversion boundary makes the invariant explicit for callers.
        raise RuntimeError("LLM stream completed without an AI message chunk.")

    yield "complete", _ai_message_from_chunk(aggregate)


def _validated_tool_calls(
    ai_msg: AIMessage,
    tools_by_name: Dict[str, Any],
    iteration: int,
) -> List[Dict[str, Any]]:
    """Validate complete tool calls before any tool is allowed to execute.

    ``AIMessage.tool_calls`` is LangChain's completed, parsed representation.
    Raw ``tool_call_chunks`` are inspected only for completeness and stable
    call-key matching; partial JSON is never interpreted by this application.
    """
    facade = runtime_facade()
    raw_tool_chunks = list(getattr(ai_msg, "tool_call_chunks", None) or [])
    invalid_tool_calls = list(getattr(ai_msg, "invalid_tool_calls", None) or [])
    if invalid_tool_calls:
        raise ValueError("LLM returned an invalid or incomplete tool call.")

    raw_tool_calls = list(getattr(ai_msg, "tool_calls", None) or [])
    if not raw_tool_calls:
        if raw_tool_chunks:
            raise ValueError("LLM returned an incomplete tool call.")
        return []

    call_keys: List[Optional[str]] = [None] * len(raw_tool_calls)
    if raw_tool_chunks:
        indexes: List[int] = []
        for chunk in raw_tool_chunks:
            index = facade._tool_chunk_index(chunk)
            if index is None:
                raise ValueError(
                    "LLM returned a tool-call chunk without a provider index."
                )
            raw_args = facade._tool_chunk_value(chunk, "args")
            if not isinstance(raw_args, str):
                raise ValueError(
                    "LLM returned tool-call arguments in an unsupported format."
                )
            try:
                # LangChain can expose a partial-json fallback as ``args: {}``
                # even after a malformed stream has ended.  This check only
                # establishes completion; execution still uses tool_calls.
                if not isinstance(json.loads(raw_args), dict):
                    raise ValueError("LLM returned non-object tool-call arguments.")
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "LLM returned invalid or incomplete tool-call JSON."
                ) from exc
            indexes.append(index)

        if len(set(indexes)) != len(indexes) or len(indexes) != len(raw_tool_calls):
            raise ValueError(
                "LLM returned an incomplete or ambiguous tool call stream."
            )
        call_keys = [facade._call_key(iteration, index) for index in indexes]

    # First reject duplicate provider IDs.  Missing IDs are assigned below,
    # after all complete calls have passed validation.
    seen_ids: set[str] = set()
    for call in raw_tool_calls:
        if not isinstance(call, dict):
            raise ValueError("LLM returned a malformed tool call.")
        call_id = call.get("id")
        if call_id is None or call_id == "":
            continue
        if not isinstance(call_id, str) or call_id in seen_ids:
            raise ValueError("LLM returned duplicate or invalid tool-call IDs.")
        seen_ids.add(call_id)

    validated_calls: List[Dict[str, Any]] = []
    for position, raw_call in enumerate(raw_tool_calls):
        name = raw_call.get("name")
        args = raw_call.get("args")
        if not isinstance(name, str) or not name:
            raise ValueError("LLM returned a tool call without a name.")
        if name not in tools_by_name:
            raise ValueError(f"LLM requested an unavailable tool: {name}")
        if not isinstance(args, dict):
            raise ValueError(f"LLM returned non-object arguments for tool '{name}'.")

        call_id = raw_call.get("id")
        if call_id is None or call_id == "":
            provider_index = (
                call_keys[position].split(":", 1)[1]
                if call_keys[position]
                else str(position)
            )
            call_id = f"call_{iteration}_{provider_index}"
            suffix = 1
            while call_id in seen_ids:
                call_id = f"call_{iteration}_{provider_index}_{suffix}"
                suffix += 1
            seen_ids.add(call_id)

        validated_calls.append(
            {
                "name": name,
                "args": args,
                "id": call_id,
                "call_key": call_keys[position],
            }
        )

    return validated_calls


def _resolve_run_tool_ids(
    raw_tool_ids: Sequence[str],
    *,
    session_source: str,
    disable_ask_user: bool = False,
) -> list[str]:
    """Resolve tool IDs for one run, including realtime ask_user configuration."""
    tool_ids = list(raw_tool_ids)
    is_realtime = session_source == "realtime"
    realtime_ask_user_enabled = True
    if is_realtime:
        from obsidian_ai_hub.realtime.config import get_realtime_config

        realtime_ask_user_enabled = get_realtime_config().ask_user_enabled
    _disable_ask = disable_ask_user or (is_realtime and not realtime_ask_user_enabled)
    if _disable_ask:
        tool_ids = [t for t in tool_ids if t != "ask_user"]
    elif "ask_user" not in tool_ids:
        tool_ids.append("ask_user")
    return tool_ids
