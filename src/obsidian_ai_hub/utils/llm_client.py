from __future__ import annotations

import base64
import json
import mimetypes
import os
import random
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncGenerator, Sequence, Tuple, Optional, List, Dict
import logging

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    ToolMessage,
    BaseMessage,
    SystemMessage,
)
from langchain_core.tools import BaseTool
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

OPENCODE_SESSION_HEADER = "x-opencode-session"
OPENCODE_SESSION_ID_FALLBACK = "obsidian-ai-hub"
OPENCODE_USER_AGENT = "obsidian-ai-hub/1.0"


def _opencode_default_headers(
    session_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, str]:
    """OpenCode Go 用の default_headers を返す。

    安全で安定した識別子のみを使い、APIキー・ユーザー入力・プロンプト・
    個人情報は含めない。呼び出し側の既存 default_headers は保持し、
    不足分としてセッションヘッダーを補う。User-Agent は常に obsidian-ai-hub/1.0。
    """
    merged = dict(extra or {})
    merged["User-Agent"] = OPENCODE_USER_AGENT

    explicit_session = (session_id or "").strip()
    caller_session = str(merged.get(OPENCODE_SESSION_HEADER, "") or "").strip()
    config_session = str(getattr(config, "OPENCODE_SESSION_ID", "") or "").strip()

    effective_session = (
        explicit_session
        or caller_session
        or config_session
        or OPENCODE_SESSION_ID_FALLBACK
    )
    merged[OPENCODE_SESSION_HEADER] = effective_session
    return merged


# Reasoning model families whose API calls reject a non-default
# ``temperature`` ("Unsupported parameter: 'temperature'").  Keep in sync with
# the provider model matrix when new families appear (e.g. a future ``o5`` or
# ``gpt-7``).
_REASONING_O_SERIES = ("o1", "o3", "o4")
_REASONING_GPT_PREFIXES = ("gpt-5", "gpt-6")


def _temperature_kwargs(
    temperature: float,
    *,
    model: str,
    reasoning_effort: str | None = None,
) -> dict[str, float]:
    """Build the optional ``temperature`` kwarg for ``ChatOpenAI``.

    Reasoning models reject a non-default ``temperature`` ("Unsupported
    parameter: 'temperature' is not supported with this model").
    ``langchain-openai`` only strips it for ``gpt-5`` models, so we omit it
    ourselves for the reasoning families and let the provider apply its
    default.  Names containing ``chat`` and calls with reasoning disabled keep
    it.
    """
    name = (model or "").strip().lower().rsplit("/", 1)[-1]
    reasoning_disabled = (reasoning_effort or "").strip().lower() == "none"
    family = name.split("-", 1)[0]
    is_reasoning_model = (
        family in _REASONING_O_SERIES
        or name.startswith(_REASONING_GPT_PREFIXES)
        or "codex" in name.split("-")
    )
    if is_reasoning_model and "chat" not in name and not reasoning_disabled:
        logger.debug(
            "Omitting temperature for reasoning model %r (requested=%s)",
            model,
            temperature,
        )
        return {}
    return {"temperature": temperature}


@dataclass(frozen=True)
class ModelParameterConstraints:
    """Provider-side parameter constraints for one model.

    ``fixed_temperature`` pins the request ``temperature`` regardless of the
    caller's value or the client default.  Add a model here instead of writing
    a provider/model condition at each call site.
    """

    fixed_temperature: float | None = None


# Keyed by (provider, normalized model ID).  opencode_go's kimi-k3.1-pro
# accepts only temperature=1 and otherwise returns HTTP 400 invalid_request_error.
MODEL_PARAMETER_CONSTRAINTS: dict[tuple[str, str], ModelParameterConstraints] = {
    ("opencode_go", "kimi-k3.1-pro"): ModelParameterConstraints(
        fixed_temperature=1.0
    ),
}


def _normalized_model_id(model: str) -> str:
    """Return the bare lowercase model ID used for constraint lookup."""
    return (model or "").strip().rsplit("/", 1)[-1].lower()


def resolve_temperature(
    provider: str,
    model: str,
    temperature: float,
    *,
    warn: bool = True,
) -> float:
    """Return the temperature to send after applying model constraints.

    The warning includes only the provider, normalized model ID and the
    requested/applied values; it never contains prompts or credentials.
    """
    normalized_provider = (provider or "").strip().lower()
    normalized_model = _normalized_model_id(model)
    constraints = MODEL_PARAMETER_CONSTRAINTS.get(
        (normalized_provider, normalized_model)
    )
    if constraints is None or constraints.fixed_temperature is None:
        return temperature

    applied = constraints.fixed_temperature
    if warn and temperature != applied:
        logger.warning(
            "Applying fixed temperature for constrained model: "
            "provider=%s model=%s requested_temperature=%s applied_temperature=%s",
            normalized_provider,
            normalized_model,
            temperature,
            applied,
        )
    return applied


LLM_RETRY_MAX_ATTEMPTS = 4
LLM_RETRY_INITIAL_DELAY_SECONDS = 1.0
LLM_RETRY_MAX_DELAY_SECONDS = 30.0
LLM_RETRY_JITTER_RATIO = 0.25

# Transient error categories that are safe to retry.  Provider-side 5xx
# (``InternalServerError``), 429 rate limits, connection timeouts and
# connection failures can succeed on a later attempt; everything else is
# raised immediately.
_RETRYABLE_ERROR_KINDS = frozenset(
    {"server_error", "rate_limit", "timeout", "connection"}
)
# SDK exception names that unambiguously mean a provider-side 5xx, used when
# the exception carries no ``status_code`` (e.g. a wrapped or re-raised
# ``InternalServerError`` such as the summerize_day outage).
_SERVER_ERROR_NAMES = frozenset(
    {
        "InternalServerError",
        "ServiceUnavailableError",
        "BadGatewayError",
        "GatewayTimeoutError",
    }
)
_TIMEOUT_ERROR_NAMES = frozenset(
    {
        "APITimeoutError",
        "TimeoutException",
        "TimeoutError",
        "ReadTimeout",
        "ConnectTimeout",
        "WriteTimeout",
        "PoolTimeout",
    }
)
_CONNECTION_ERROR_NAMES = frozenset(
    {
        "APIConnectionError",
        "ConnectError",
        "TransportError",
        "RemoteProtocolError",
        "ConnectionError",
        "ConnectionResetError",
        "ConnectionAbortedError",
        "BrokenPipeError",
    }
)
_RATE_LIMIT_DELAY_MULTIPLIER = 2.0

_MAX_ERROR_BODY_CHARS = 800
_REQUEST_ID_HEADERS = (
    "x-request-id",
    "request-id",
    "x-opencode-request-id",
    "x-amzn-requestid",
)
_SECRET_TEXT_PATTERNS = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+/=]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(
        r"(?i)\b(token|api[_-]?key|apikey|password|secret|authorization)\b"
        r"[\"']?\s*[:=]\s*[\"']?[^\s\"',;]{6,}"
    ),
)

# Retry attempt state for the call currently in flight, so the per-attempt
# execution log can record which attempt produced a failure.
_llm_attempt_state: ContextVar[Tuple[int, Optional[int]]] = ContextVar(
    "llm_attempt_state", default=(1, None)
)


def _http_status_code(exc: BaseException) -> Optional[int]:
    """Return the provider HTTP status carried by an SDK/httpx exception."""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        return status
    return None


def _classify_llm_error(exc: BaseException) -> str:
    """Classify an LLM failure for retry and logging decisions.

    Returns one of ``server_error`` (HTTP 5xx), ``rate_limit`` (HTTP 429),
    ``timeout``, ``connection`` or ``other``.  The OpenAI/Anthropic SDKs and
    httpx all carry different class names, so both status codes and known
    exception names are inspected without importing the SDKs at module load.
    """
    status = _http_status_code(exc)
    if status is not None:
        if 500 <= status <= 599:
            return "server_error"
        if status == 429:
            return "rate_limit"

    name = type(exc).__name__
    if name in _SERVER_ERROR_NAMES:
        return "server_error"
    if isinstance(exc, TimeoutError) or name in _TIMEOUT_ERROR_NAMES:
        return "timeout"
    if isinstance(exc, ConnectionError) or name in _CONNECTION_ERROR_NAMES:
        return "connection"
    if isinstance(exc, OSError):
        return "connection"
    return "other"


def _extract_request_id(exc: BaseException) -> Optional[str]:
    """Return the provider request ID from the SDK exception or its response."""
    request_id = getattr(exc, "request_id", None)
    if isinstance(request_id, str) and request_id.strip():
        return request_id.strip()

    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        for header in _REQUEST_ID_HEADERS:
            try:
                value = headers.get(header)
            except Exception:
                value = None
            if value:
                return str(value).strip()
    return None


def _redact_secrets(text: str) -> str:
    redacted = text
    for pattern in _SECRET_TEXT_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def _safe_response_body_summary(exc: BaseException) -> Optional[str]:
    """Return a redacted, bounded summary of the provider response body."""
    body = getattr(exc, "body", None)
    if body is None:
        response = getattr(exc, "response", None)
        if response is not None:
            try:
                body = response.text
            except Exception:
                body = None
    if body is None:
        return None

    if isinstance(body, (dict, list)):
        from obsidian_ai_hub.utils.execution_logger import mask_sensitive_dict

        try:
            body = json.dumps(mask_sensitive_dict(body), ensure_ascii=False)
        except (TypeError, ValueError):
            body = str(body)
    else:
        body = str(body)

    summary = " ".join(_redact_secrets(body).split())
    if len(summary) > _MAX_ERROR_BODY_CHARS:
        summary = summary[:_MAX_ERROR_BODY_CHARS] + "...[truncated]"
    return summary or None


def _llm_error_diagnostics(
    exc: BaseException,
    *,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    attempt: Optional[int] = None,
    max_attempts: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the persisted failure diagnostics for one LLM call attempt.

    Only non-secret operational data is included: provider/model, HTTP status,
    the SDK request ID, the attempt number and a redacted response-body
    summary, so the provider can be contacted with a concrete request.
    """
    return {
        "provider": provider,
        "model": model,
        "error_kind": _classify_llm_error(exc),
        "http_status": _http_status_code(exc),
        "request_id": _extract_request_id(exc),
        "attempt": attempt,
        "max_attempts": max_attempts,
        "response_body": _safe_response_body_summary(exc),
    }


def _retry_delay(
    attempt: int,
    *,
    initial_delay: float,
    max_delay: float,
    jitter_ratio: float,
    error_kind: str,
) -> float:
    """Exponential backoff with a cap and random jitter."""
    base = initial_delay * (2 ** (attempt - 1))
    if error_kind == "rate_limit":
        base *= _RATE_LIMIT_DELAY_MULTIPLIER
    delay = min(max_delay, base)
    if jitter_ratio > 0:
        delay = min(max_delay, delay + random.uniform(0, delay * jitter_ratio))
    return delay


def _with_exponential_backoff(
    func,
    *,
    max_attempts: int | None = None,
    initial_delay: float | None = None,
    max_delay: float | None = None,
    jitter_ratio: float | None = None,
    provider: str | None = None,
    model: str | None = None,
):
    """Run ``func`` with bounded exponential backoff for transient LLM errors.

    Retries provider 5xx errors (``InternalServerError``), 429 rate limits,
    connection timeouts and connection failures.  Non-transient errors are
    re-raised immediately.  Each retry is logged with the provider, model,
    error kind, HTTP status and request ID so a recurrence can be reported to
    the provider with a concrete request identifier.
    """
    attempts_limit = (
        max_attempts if max_attempts is not None else LLM_RETRY_MAX_ATTEMPTS
    )
    base_delay = (
        initial_delay
        if initial_delay is not None
        else LLM_RETRY_INITIAL_DELAY_SECONDS
    )
    delay_cap = (
        max_delay if max_delay is not None else LLM_RETRY_MAX_DELAY_SECONDS
    )
    jitter = jitter_ratio if jitter_ratio is not None else LLM_RETRY_JITTER_RATIO

    last_error: Exception | None = None

    for attempt in range(1, attempts_limit + 1):
        token = _llm_attempt_state.set((attempt, attempts_limit))
        try:
            return func()
        except Exception as exc:
            last_error = exc
            error_kind = _classify_llm_error(exc)
            diagnostics = _llm_error_diagnostics(
                exc,
                provider=provider,
                model=model,
                attempt=attempt,
                max_attempts=attempts_limit,
            )

            if attempt >= attempts_limit or error_kind not in _RETRYABLE_ERROR_KINDS:
                logger.error(
                    "LLM request failed after %d/%d attempt(s): provider=%s model=%s "
                    "error_kind=%s http_status=%s request_id=%s response_body=%s error=%s",
                    attempt,
                    attempts_limit,
                    provider,
                    model,
                    error_kind,
                    diagnostics["http_status"],
                    diagnostics["request_id"],
                    diagnostics["response_body"],
                    exc,
                )
                raise

            delay = _retry_delay(
                attempt,
                initial_delay=base_delay,
                max_delay=delay_cap,
                jitter_ratio=jitter,
                error_kind=error_kind,
            )
            logger.warning(
                "LLM request attempt %d/%d failed (%s); retrying in %.2fs: "
                "provider=%s model=%s http_status=%s request_id=%s error=%s",
                attempt,
                attempts_limit,
                error_kind,
                delay,
                provider,
                model,
                diagnostics["http_status"],
                diagnostics["request_id"],
                exc,
            )
            time.sleep(delay)
        finally:
            _llm_attempt_state.reset(token)

    if last_error is not None:
        raise last_error
    raise RuntimeError("LLM request failed unexpectedly")


def _content_to_stream_delta(content: Any) -> str:
    """Return displayable message content without changing token boundaries.

    Unlike :func:`_content_to_text`, this helper deliberately preserves leading
    and trailing whitespace.  A streamed chunk can be a single space or a
    punctuation suffix, so trimming it would make the live response differ
    from the final persisted response.
    """
    if content is None:
        return ""

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if text is not None:
                    parts.append(str(text))
        return "".join(parts)

    return str(content)


def _content_to_text(content: Any) -> str:
    """
    LangChain の AIMessage.content は str のこともあれば、
    provider によって list[dict] 形式になることもあるため、文字列化する。
    """
    return _content_to_stream_delta(content).strip()


def _extract_system_prompt(messages: Sequence[BaseMessage]) -> Optional[str]:
    """Return the joined text of the SystemMessages actually sent, if any.

    Deriving the system prompt from the outgoing messages keeps the execution
    log accurate no matter which caller assembled them.
    """
    parts: list[str] = []
    for message in messages:
        if isinstance(message, SystemMessage):
            text = _content_to_stream_delta(message.content)
            if text:
                parts.append(text)
    if not parts:
        return None
    return "\n\n".join(parts)


def _prepare_messages(
    provider: str,
    prompt: str,
    files: Sequence[Path | str] | None = None,
    system_prompt: str | None = None,
) -> list[BaseMessage]:
    """
    画像を含むマルチモーダルメッセージを構築する。
    """
    messages: list[BaseMessage] = []
    if system_prompt and provider != "local":
        messages.append(SystemMessage(content=system_prompt))

    if provider == "local":
        logger.warning(
            "Multimodal is not supported for provider 'local'. Using prompt only."
        )
        full_prompt = prompt
        if system_prompt:
            full_prompt = f"{system_prompt}\n\n{prompt}"
        messages.append(HumanMessage(content=full_prompt))
        return messages

    if not files:
        messages.append(HumanMessage(content=prompt))
        return messages

    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]

    for f in files:
        p = Path(f)
        if not p.exists():
            raise FileNotFoundError(f"File not found: {f}")

        mime_type, _ = mimetypes.guess_type(str(p))
        if not mime_type:
            mime_type = "application/octet-stream"

        with open(p, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode("utf-8")

        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{encoded_string}"},
            }
        )

    messages.append(HumanMessage(content=content))
    return messages


def _extract_llm_metadata(
    message: Any,
) -> Tuple[Optional[int], Optional[int], Optional[int], Optional[str]]:
    prompt_tokens = None
    completion_tokens = None
    total_tokens = None
    finish_reason = None

    # Try usage_metadata if present
    usage = getattr(message, "usage_metadata", None)
    if isinstance(usage, dict):
        prompt_tokens = usage.get("input_tokens") or usage.get("prompt_tokens")
        completion_tokens = usage.get("output_tokens") or usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")

    # Try response_metadata if present
    meta = getattr(message, "response_metadata", None) or {}
    if isinstance(meta, dict):
        finish_reason = meta.get("finish_reason")
        if (
            not finish_reason
            and "choices" in meta
            and isinstance(meta["choices"], list)
            and len(meta["choices"]) > 0
        ):
            choice = meta["choices"][0]
            if isinstance(choice, dict):
                finish_reason = choice.get("finish_reason")

        token_usage = meta.get("token_usage")
        if isinstance(token_usage, dict):
            if prompt_tokens is None:
                prompt_tokens = token_usage.get("prompt_tokens") or token_usage.get(
                    "input_tokens"
                )
            if completion_tokens is None:
                completion_tokens = token_usage.get(
                    "completion_tokens"
                ) or token_usage.get("output_tokens")
            if total_tokens is None:
                total_tokens = token_usage.get("total_tokens")

    def safe_int(v):
        if v is None:
            return None
        try:
            return int(v)
        except (ValueError, TypeError):
            return None

    return (
        safe_int(prompt_tokens),
        safe_int(completion_tokens),
        safe_int(total_tokens),
        finish_reason,
    )


_UNSET = object()


def _get_effective_run_id(run_id: Any) -> Optional[str]:
    from obsidian_ai_hub.utils import execution_logger

    if run_id is _UNSET:
        return execution_logger.current_run_id.get()
    return run_id


def _logged_invoke(
    llm: Any,
    messages: list,
    provider: str,
    model: str,
    temperature: float,
    max_tokens: int,
    prompt_for_log: str,
    run_id: Any = _UNSET,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[AIMessage, str]:
    import uuid
    from obsidian_ai_hub.utils import execution_logger

    call_id = str(uuid.uuid4())
    effective_run_id = _get_effective_run_id(run_id)
    temperature = resolve_temperature(provider, model, temperature, warn=False)

    execution_logger.start_llm_call(
        call_id=call_id,
        run_id=effective_run_id,
        provider=provider,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        prompt=prompt_for_log,
        system_prompt=_extract_system_prompt(messages),
        tool_calls=tool_calls,
    )

    try:
        message = llm.invoke(messages)
        prompt_tokens, completion_tokens, total_tokens, finish_reason = (
            _extract_llm_metadata(message)
        )
        response_text = _content_to_text(message.content)

        if finish_reason == "length":
            logger.warning(
                "LLM output was truncated (finish_reason=length): provider=%s model=%s "
                "max_tokens=%s; the response may be incomplete.",
                provider,
                model,
                max_tokens,
            )

        effective_tool_calls = tool_calls
        msg_tool_calls = getattr(message, "tool_calls", None)
        if msg_tool_calls and not effective_tool_calls:
            effective_tool_calls = [
                {
                    "call_id": tc.get("id") or f"call_{i}",
                    "provider_call_id": tc.get("id"),
                    "tool_name": tc.get("name", ""),
                    "args": tc.get("args", {}),
                    "status": "requested",
                }
                for i, tc in enumerate(msg_tool_calls)
            ]

        execution_logger.succeed_llm_call(
            call_id=call_id,
            response=response_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            finish_reason=finish_reason,
            tool_calls=effective_tool_calls,
        )
        return message, call_id
    except Exception as e:
        attempt, max_attempts = _llm_attempt_state.get()
        execution_logger.fail_llm_call(
            call_id,
            e,
            tool_calls=tool_calls,
            diagnostics=_llm_error_diagnostics(
                e,
                provider=provider,
                model=model,
                attempt=attempt,
                max_attempts=max_attempts,
            ),
        )
        raise


async def _logged_ainvoke(
    llm: Any,
    messages: list,
    provider: str,
    model: str,
    temperature: float,
    max_tokens: int,
    prompt_for_log: str,
    run_id: Any = _UNSET,
    tool_calls: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[AIMessage, str]:
    import uuid
    from obsidian_ai_hub.utils import execution_logger

    call_id = str(uuid.uuid4())
    effective_run_id = _get_effective_run_id(run_id)
    temperature = resolve_temperature(provider, model, temperature, warn=False)

    execution_logger.start_llm_call(
        call_id=call_id,
        run_id=effective_run_id,
        provider=provider,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        prompt=prompt_for_log,
        system_prompt=_extract_system_prompt(messages),
        tool_calls=tool_calls,
    )

    try:
        message = await llm.ainvoke(messages)
        prompt_tokens, completion_tokens, total_tokens, finish_reason = (
            _extract_llm_metadata(message)
        )
        response_text = _content_to_text(message.content)

        if finish_reason == "length":
            logger.warning(
                "LLM output was truncated (finish_reason=length): provider=%s model=%s "
                "max_tokens=%s; the response may be incomplete.",
                provider,
                model,
                max_tokens,
            )

        effective_tool_calls = tool_calls
        msg_tool_calls = getattr(message, "tool_calls", None)
        if msg_tool_calls and not effective_tool_calls:
            effective_tool_calls = [
                {
                    "call_id": tc.get("id") or f"call_{i}",
                    "provider_call_id": tc.get("id"),
                    "tool_name": tc.get("name", ""),
                    "args": tc.get("args", {}),
                    "status": "requested",
                }
                for i, tc in enumerate(msg_tool_calls)
            ]

        execution_logger.succeed_llm_call(
            call_id=call_id,
            response=response_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            finish_reason=finish_reason,
            tool_calls=effective_tool_calls,
        )
        return message, call_id
    except Exception as e:
        attempt, max_attempts = _llm_attempt_state.get()
        execution_logger.fail_llm_call(
            call_id,
            e,
            tool_calls=tool_calls,
            diagnostics=_llm_error_diagnostics(
                e,
                provider=provider,
                model=model,
                attempt=attempt,
                max_attempts=max_attempts,
            ),
        )
        raise


def _ai_message_from_chunk(chunk: AIMessageChunk) -> AIMessage:
    """Convert an aggregated stream chunk into the normal agent message type."""
    payload = chunk.model_dump()
    payload["type"] = "ai"
    return AIMessage(**payload)


async def _logged_astream(
    llm: Any,
    messages: list,
    provider: str,
    model: str,
    temperature: float,
    max_tokens: int,
    prompt_for_log: str,
    run_id: Any = _UNSET,
    out_call_info: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[AIMessageChunk, None]:
    """Stream an LLM call while recording the same execution-log lifecycle.

    The caller receives each ``AIMessageChunk`` immediately.  This wrapper
    independently aggregates those chunks so the execution log is completed
    with the final content, usage and finish reason only after the provider
    stream has finished successfully.
    """
    import uuid
    from obsidian_ai_hub.utils import execution_logger

    call_id = str(uuid.uuid4())
    effective_run_id = _get_effective_run_id(run_id)
    temperature = resolve_temperature(provider, model, temperature, warn=False)

    if out_call_info is not None:
        out_call_info["call_id"] = call_id

    execution_logger.start_llm_call(
        call_id=call_id,
        run_id=effective_run_id,
        provider=provider,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        prompt=prompt_for_log,
        system_prompt=_extract_system_prompt(messages),
    )

    aggregate: AIMessageChunk | None = None
    try:
        try:
            stream = llm.astream(messages)
        except AttributeError as exc:
            raise RuntimeError(
                f"LLM provider '{provider}' model '{model}' does not support async token streaming."
            ) from exc

        async for chunk in stream:
            if not isinstance(chunk, AIMessageChunk):
                raise RuntimeError(
                    f"LLM provider '{provider}' model '{model}' returned an unsupported stream chunk "
                    f"type: {type(chunk).__name__}."
                )
            aggregate = chunk if aggregate is None else aggregate + chunk
            yield chunk

        if aggregate is None:
            raise RuntimeError(
                f"LLM provider '{provider}' model '{model}' completed without an AI message chunk."
            )

        prompt_tokens, completion_tokens, total_tokens, finish_reason = (
            _extract_llm_metadata(aggregate)
        )
        response_text = _content_to_stream_delta(aggregate.content)

        if finish_reason == "length":
            logger.warning(
                "LLM output was truncated (finish_reason=length): provider=%s model=%s "
                "max_tokens=%s; the response may be incomplete.",
                provider,
                model,
                max_tokens,
            )

        tool_calls = None
        msg_tool_calls = getattr(aggregate, "tool_calls", None)
        if msg_tool_calls:
            tool_calls = [
                {
                    "call_id": tc.get("id") or f"call_{i}",
                    "provider_call_id": tc.get("id"),
                    "tool_name": tc.get("name", ""),
                    "args": tc.get("args", {}),
                    "status": "requested",
                }
                for i, tc in enumerate(msg_tool_calls)
            ]

        execution_logger.succeed_llm_call(
            call_id=call_id,
            response=response_text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            finish_reason=finish_reason,
            tool_calls=tool_calls,
        )
    except Exception as exc:
        attempt, max_attempts = _llm_attempt_state.get()
        execution_logger.fail_llm_call(
            call_id,
            exc,
            diagnostics=_llm_error_diagnostics(
                exc,
                provider=provider,
                model=model,
                attempt=attempt,
                max_attempts=max_attempts,
            ),
        )
        raise


def generate_llm_response(
    provider: str,
    model: str,
    prompt: str,
    temperature: float = 0.7,
    max_tokens: int = 16384,
    files: Sequence[Path | str] | None = None,
    system_prompt: str | None = None,
    session_id: str | None = None,
    out_call_info: dict | None = None,
) -> str:
    """
    指定のモデルとプロンプトで OpenAI/Gemini/Local/Ollama を呼び出し、
    生成されたテキストを返す。

    既存コードとの互換性のため、戻り値は str のままにしている。
    ``out_call_info`` を渡すと、実行ログの ``call_id`` が書き込まれる。
    """
    config.ensure_external_allowed("LLM API call")
    messages = _prepare_messages(provider, prompt, files, system_prompt=system_prompt)
    logger.info(f"Prepared messages for LLM: {messages}")
    extra_options: dict[str, Any] = {}
    if session_id is not None:
        extra_options["session_id"] = session_id

    llm = create_langchain_llm(
        provider=provider,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        **extra_options,
    )

    def _call() -> str:
        message, call_id = _logged_invoke(
            llm, messages, provider, model, temperature, max_tokens, prompt
        )
        if out_call_info is not None:
            out_call_info["call_id"] = call_id
            out_call_info["finish_reason"] = _extract_llm_metadata(message)[3]
        logger.info(f"LLM response: {message}")
        return _content_to_text(message.content)

    return _with_exponential_backoff(_call, provider=provider, model=model)


def generate_llm_response_with_tools(
    provider: str,
    model: str,
    prompt: str,
    tools: Sequence[BaseTool],
    temperature: float = 0.7,
    max_tokens: int = 16384,
    max_iterations: int = 10,
    files: Sequence[Path | str] | None = None,
    system_prompt: str | None = None,
    session_id: str | None = None,
) -> str:
    """
    ツール呼び出しをサポートしたLLMレスポンス生成。
    LLMがツール呼び出しを要求する限りループし、最終的なテキスト回答を返す。
    """
    config.ensure_external_allowed("LLM API call with tools")
    messages = _prepare_messages(provider, prompt, files, system_prompt=system_prompt)

    openai_tool_options = {}
    if provider == "openai":
        openai_tool_options = {
            "use_responses_api": True,
            "store": False,
        }

    extra_options: dict[str, Any] = {}
    if session_id is not None:
        extra_options["session_id"] = session_id

    llm = create_langchain_llm(
        provider=provider,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        **openai_tool_options,
        **extra_options,
    )

    llm_with_tools = llm.bind_tools(list(tools))
    tools_by_name = {tool.name: tool for tool in tools}

    from obsidian_ai_hub.utils import execution_logger

    iterations = 0
    while iterations < max_iterations:
        iterations += 1

        def _call():
            return _logged_invoke(
                llm_with_tools,
                messages,
                provider,
                model,
                temperature,
                max_tokens,
                prompt,
            )

        ai_msg, call_id = _with_exponential_backoff(
            _call, provider=provider, model=model
        )
        messages.append(ai_msg)

        tool_calls = getattr(ai_msg, "tool_calls", None)
        if not tool_calls:
            return _content_to_text(ai_msg.content)

        logged_tool_calls = [
            {
                "call_id": tc.get("id") or f"call_{iterations}_{i}",
                "provider_call_id": tc.get("id"),
                "tool_name": tc.get("name", ""),
                "args": tc.get("args", {}),
                "status": "running",
            }
            for i, tc in enumerate(tool_calls)
        ]
        execution_logger.update_llm_call_tool_calls(call_id, logged_tool_calls)

        for i, tool_call in enumerate(tool_calls):
            tool_name = tool_call["name"]
            tc_id = tool_call.get("id") or f"call_{iterations}_{i}"
            if tool_name not in tools_by_name:
                logged_tool_calls[i]["status"] = "skipped"
                logged_tool_calls[i]["error"] = f"Unknown tool called by LLM: {tool_name}"
                execution_logger.update_llm_call_tool_calls(call_id, logged_tool_calls)
                raise RuntimeError(f"Unknown tool called by LLM: {tool_name}")

            try:
                result = tools_by_name[tool_name].invoke(tool_call["args"])
                logger.debug(
                    f"Tool called: {tool_name} with args {tool_call['args']} returned result: {result}"
                )
                logged_tool_calls[i]["status"] = "succeeded"
                logged_tool_calls[i]["result"] = result
                execution_logger.update_llm_call_tool_calls(call_id, logged_tool_calls)
                messages.append(
                    ToolMessage(
                        content=json.dumps({"result": result}, ensure_ascii=False),
                        tool_call_id=tc_id,
                    )
                )
            except Exception as exc:
                logged_tool_calls[i]["status"] = "failed"
                logged_tool_calls[i]["error"] = str(exc)
                execution_logger.update_llm_call_tool_calls(call_id, logged_tool_calls)
                raise

    def _final_call():
        return _logged_invoke(
            llm, messages, provider, model, temperature, max_tokens, prompt
        )

    final_ai_msg, _ = _with_exponential_backoff(
        _final_call, provider=provider, model=model
    )
    return _content_to_text(final_ai_msg.content)


def create_langchain_llm(
    provider: str,
    model: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    *,
    use_responses_api: bool | None = None,
    store: bool | None = None,
    reasoning_effort: str | None = None,
    default_headers: dict[str, Any] | None = None,
    session_id: str | None = None,
):
    """
    provider 名から LangChain の ChatModel / LLM を生成する。

    - openai: ChatOpenAI
    - gemini: ChatGoogleGenerativeAI
    - ollama: ChatOllama
    - local: LlamaCpp
    - opencode_go: ChatOpenAI / ChatAnthropic

    max_tokens: ChatOpenAI では alias により max_completion_tokens /
      Responses API では max_output_tokens へ自動マッピングされる。
      Ollama では num_predict へマッピングされる。
    reasoning_effort: ChatOpenAI では reasoning_effort (Responses APIでは
      reasoning.effort へ正規化)、Ollama では reasoning へマッピング。
      ``"none"`` (大文字小文字を問わない) は Thinking 無効として
      Ollama の ``reasoning=False`` (``think=false``) へ変換する。
    temperature: モデル制約 (``MODEL_PARAMETER_CONSTRAINTS``) があれば、
      呼び出し元の指定値より優先して適用する。
    """
    temperature = resolve_temperature(provider, model, temperature)
    cleaned_effort = reasoning_effort.strip() if isinstance(reasoning_effort, str) and reasoning_effort.strip() else None

    if provider == "openai":
        openai_options: dict[str, Any] = {}
        if use_responses_api is not None:
            openai_options["use_responses_api"] = use_responses_api
        if store is not None:
            openai_options["store"] = store
        if cleaned_effort is not None:
            openai_options["reasoning_effort"] = cleaned_effort
        return create_openai_llm(model, temperature, max_tokens, **openai_options)

    if provider == "gemini":
        return create_gemini_llm(model, temperature, max_tokens)

    if provider == "ollama":
        return create_ollama_llm(
            model, temperature, max_tokens, reasoning=cleaned_effort
        )

    if provider == "local":
        return create_local_llama_llm(model, temperature, max_tokens)

    if provider == "opencode_go":
        opencode_options: dict[str, Any] = {}
        if cleaned_effort is not None:
            opencode_options["reasoning_effort"] = cleaned_effort
        if default_headers is not None:
            opencode_options["default_headers"] = default_headers
        if session_id is not None:
            opencode_options["session_id"] = session_id
        return create_opencode_go_llm(model, temperature, max_tokens, **opencode_options)

    raise ValueError(f"Unknown provider: {provider}")


def create_opencode_go_llm(
    model: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    *,
    reasoning_effort: str | None = None,
    default_headers: dict[str, Any] | None = None,
    session_id: str | None = None,
):
    """OpenCode Go 用 LangChain ChatModel を返す。"""
    temperature = resolve_temperature("opencode_go", model, temperature)
    api_key = config.OPENCODE_API_KEY
    if not api_key:
        raise RuntimeError("Environment variable OPENCODE_API_KEY is not set")

    openai_prefixes = ("gpt-", "glm-", "kimi-", "deepseek-", "mimo-", "grok-")
    anthropic_prefixes = ("minimax-", "qwen3.7-", "qwen3.6-")

    headers = _opencode_default_headers(session_id=session_id, extra=default_headers)

    if model.startswith(openai_prefixes):
        try:
            from langchain_openai import ChatOpenAI
        except ImportError:
            raise RuntimeError(
                "langchain-openai is required for provider 'opencode_go' with OpenAI-compatible models. "
                "Install with: pip install -U langchain-openai"
            )
        options: dict[str, Any] = {}
        if model.startswith("gpt-"):
            options["use_responses_api"] = True
        if reasoning_effort is not None:
            options["reasoning_effort"] = reasoning_effort
        options["default_headers"] = headers

        return ChatOpenAI(
            model=model,
            api_key=api_key,
            base_url="https://opencode.ai/zen/go/v1",
            max_tokens=max_tokens,
            max_retries=0,
            **_temperature_kwargs(
                temperature,
                model=model,
                reasoning_effort=reasoning_effort,
            ),
            **options,
        )
    elif model.startswith(anthropic_prefixes):
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError:
            raise RuntimeError(
                "langchain-anthropic is required for provider 'opencode_go' with Anthropic-compatible models. "
                "Install with: pip install -U langchain-anthropic"
            )
        return ChatAnthropic(
            model=model,
            anthropic_api_key=api_key,
            base_url="https://opencode.ai/zen/go/v1",
            temperature=temperature,
            max_tokens=max_tokens,
            max_retries=0,
            default_headers=headers,
        )
    else:
        raise RuntimeError(f"Unsupported model ID for opencode_go: {model}")


def create_openai_llm(
    model: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    *,
    use_responses_api: bool | None = None,
    store: bool | None = None,
    reasoning_effort: str | None = None,
):
    """OpenAI 用 LangChain ChatModel を返す。"""
    try:
        from langchain_openai import ChatOpenAI
    except ImportError:
        raise RuntimeError(
            "langchain-openai is required for provider 'openai'. "
            "Install with: pip install -U langchain-openai"
        )

    api_key = config.OPENAI_API_KEY
    if not api_key:
        raise RuntimeError("Environment variable OPENAI_API_KEY is not set")

    options: dict[str, Any] = {}
    if use_responses_api is not None:
        options["use_responses_api"] = use_responses_api
    if store is not None:
        options["store"] = store
    if reasoning_effort is not None:
        options["reasoning_effort"] = reasoning_effort

    return ChatOpenAI(
        model=model,
        api_key=api_key,
        max_tokens=max_tokens,
        max_retries=0,  # 外側の _with_exponential_backoff に任せる
        **_temperature_kwargs(
            temperature,
            model=model,
            reasoning_effort=reasoning_effort,
        ),
        **options,
    )


def create_gemini_llm(model: str, temperature: float = 0.7, max_tokens: int = 512):
    """Gemini 用 LangChain ChatModel を返す。"""
    try:
        from langchain_google_genai import ChatGoogleGenerativeAI
    except ImportError:
        raise RuntimeError(
            "langchain-google-genai is required for provider 'gemini'. "
            "Install with: pip install -U langchain-google-genai"
        )

    api_key = config.GEMINI_API_KEY
    if not api_key:
        raise RuntimeError("Environment variable GEMINI_API_KEY is not set")

    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=api_key,
        temperature=temperature,
        max_tokens=max_tokens,
        max_retries=0,
    )


def _normalize_ollama_reasoning(reasoning: str | bool | None) -> bool | str | None:
    """Ollama の ``reasoning`` (``think``) 指定を正規化する。

    ``"none"`` (大文字小文字・前後空白を問わない) は Thinking 無効の合言葉
    として ``False`` へ変換する。それ以外の文字列は前後空白を除いて素通し
    (``"low"`` / ``"medium"`` / ``"high"`` 等のレベル対応モデル用) し、空文字
    は ``None`` (既定動作) に畳む。真偽値はそのまま返す。
    """
    if reasoning is None:
        return None
    if isinstance(reasoning, bool):
        return reasoning
    cleaned = reasoning.strip()
    if not cleaned:
        return None
    if cleaned.lower() == "none":
        return False
    return cleaned


def create_ollama_llm(
    model: str,
    temperature: float = 0.7,
    max_tokens: int = 512,
    *,
    reasoning: str | bool | None = None,
):
    """Ollama 用 LangChain ChatModel を返す。

    ``reasoning=False`` は Thinking 無効 (``think=false``)、``None`` はモデル
    既定に委ねる。``reasoning="none"`` も無効として扱う。
    """
    try:
        from langchain_ollama import ChatOllama
    except ImportError:
        raise RuntimeError(
            "langchain-ollama is required for provider 'ollama'. "
            "Install with: pip install -U langchain-ollama"
        )

    options: dict[str, Any] = {}
    normalized = _normalize_ollama_reasoning(reasoning)
    if normalized is not None:
        options["reasoning"] = normalized

    return ChatOllama(
        model=model,
        temperature=temperature,
        num_predict=max_tokens,
        validate_model_on_init=True,
        **options,
    )


# --- Local llama-cpp-python support ---


def _find_model_file_in_dir(dir_path: Path | None) -> Path | None:
    """
    指定ディレクトリからローカルモデルファイルを探して最初に見つかったもののパスを返す。
    サポートする拡張子: .gguf, .ggml, .bin, .safetensors, .pth, .pt
    """
    if not dir_path or not dir_path.exists():
        return None
    exts = ("*.gguf", "*.ggml", "*.bin", "*.safetensors", "*.pth", "*.pt")
    for ext in exts:
        for p in dir_path.glob(ext):
            if p.is_file():
                return p
    # no match
    return None


def create_local_llama_llm(
    model: str | None, temperature: float = 0.7, max_tokens: int = 512
):
    """llama-cpp-python を LangChain 経由で呼び出す。"""
    try:
        from langchain_community.llms import LlamaCpp
    except ImportError:
        raise RuntimeError(
            "langchain-community and llama-cpp-python are required for provider 'local'. "
            "Install with: pip install -U langchain-community llama-cpp-python"
        )

    model_path: Path | None = None
    if model:
        p = Path(model)
        if p.is_dir():
            model_path = _find_model_file_in_dir(p)
        else:
            model_path = p
    else:
        model_path = _find_model_file_in_dir(config.LOCAL_MODEL_DIR)

    if not model_path or not model_path.exists():
        raise RuntimeError(
            f"Local model not found. Provided model: {model}. "
            f"Searched default dir: {config.LOCAL_MODEL_DIR}"
        )

    n_threads = min(4, os.cpu_count() or 1)

    return LlamaCpp(
        model_path=str(model_path),
        temperature=temperature,
        max_tokens=max_tokens,
        n_ctx=2048,
        n_threads=n_threads,
        verbose=False,
    )
