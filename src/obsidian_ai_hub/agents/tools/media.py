"""Image generation and editing agent tools."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, List, Optional

from langchain_core.tools import BaseTool, tool

from obsidian_ai_hub.utils import execution_logger

from .common import EXPECTED_TOOL_EXCEPTIONS, _sanitize_unexpected_error
from .schemas import ImageEditInput, ImageGenerateInput

logger = logging.getLogger(__name__)

def _image_log_summary(refs: List[Dict[str, Any]]) -> str:
    media_ids = [
        str(ref["media_id"])
        for ref in refs
        if isinstance(ref, dict) and ref.get("media_id")
    ]
    return json.dumps(
        {"media_ids": media_ids, "count": len(media_ids)},
        ensure_ascii=False,
    )


def _make_image_generate_tool(trusted_ctx: Optional[Dict[str, Any]] = None) -> BaseTool:
    """Build the ``image_generate`` tool bound to the trusted run context.

    The provider call and file writes live in ``obsidian_ai_hub.media``; this
    factory only attaches the trusted session/run/task ids used for the
    ``generated_media`` row. Input validation is the shared
    ``ImageGenerateInput`` schema.
    """
    ctx = trusted_ctx if isinstance(trusted_ctx, dict) else {}

    @tool("image_generate", args_schema=ImageGenerateInput)
    def image_generate(
        prompt: str,
        size: Optional[str] = None,
        quality: Optional[str] = None,
        output_format: str = "png",
        count: int = 1,
        background: Optional[str] = None,
    ) -> str:
        """Generate images from a text prompt with the configured image model.

        Saves each image under the configured output directory and returns a
        JSON object with ``images`` references (``media_id``/``url``/...). The
        Agent/Workflow UI renders those references inline; use the returned
        ``media_id`` in later steps instead of re-reading raw bytes.
        """
        from obsidian_ai_hub.media import generation, store
        from obsidian_ai_hub.utils import config as app_config

        # Kept outside the try so a mid-loop save failure can still return the
        # references already persisted (the provider call is already paid for).
        refs: List[Dict[str, Any]] = []
        log_run_id: Optional[str] = None
        try:
            max_count = int(
                getattr(app_config, "IMAGE_GENERATION_MAX_COUNT", 4) or 4
            )
            if count > max_count:
                raise ValueError(f"count must be at most {max_count}")
            model = str(
                getattr(app_config, "IMAGE_GENERATION_MODEL", "")
                or "gpt-image-2.5-sunburst"
            )
            quality = _locked_quality(ctx, quality)
            log_run_id = f"img_{uuid.uuid4().hex}"
            execution_logger.start_command_run(
                log_run_id,
                "image.generate",
                {
                    "operation": "generate",
                    "prompt": prompt.strip(),
                    "model": model,
                    "size": size,
                    "quality": quality,
                    "output_format": output_format,
                    "count": count,
                    "background": background,
                    "session_id": _ctx_str(ctx, "session_id"),
                    "run_id": _ctx_str(ctx, "run_id"),
                    "task_id": _ctx_str(ctx, "task_id"),
                    "workflow_run_id": _ctx_str(ctx, "workflow_run_id"),
                },
            )
            images = generation.generate_images(
                prompt,
                model=model,
                size=size,
                quality=quality,
                output_format=output_format,
                background=background,
                count=count,
            )
            for image in images:
                width, height = generation.image_dimensions(image.data)
                metadata = (
                    {"revised_prompt": image.revised_prompt}
                    if image.revised_prompt
                    else None
                )
                refs.append(
                    store.save_generated_image(
                        image,
                        prompt=prompt.strip(),
                        model=model,
                        width=width,
                        height=height,
                        metadata=metadata,
                        session_id=_ctx_str(ctx, "session_id"),
                        run_id=_ctx_str(ctx, "run_id"),
                        task_id=_ctx_str(ctx, "task_id"),
                        workflow_run_id=_ctx_str(ctx, "workflow_run_id"),
                    )
                )
            execution_logger.succeed_command_run(
                log_run_id,
                _image_log_summary(refs),
            )
            return json.dumps(
                {
                    "summary": f"画像を{len(refs)}件生成し保存しました。",
                    "model": model,
                    "images": refs,
                },
                ensure_ascii=False,
            )
        except (
            ImportError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            OSError,
            *EXPECTED_TOOL_EXCEPTIONS,
        ) as exc:
            logger.warning("image_generate failed: %s", exc)
            if log_run_id:
                execution_logger.fail_command_run(
                    log_run_id,
                    exc,
                    summary=_image_log_summary(refs),
                )
            payload: Dict[str, Any] = {"error": str(exc)}
            if refs:
                payload["images"] = refs
            return json.dumps(payload, ensure_ascii=False)
        except Exception as exc:
            # Unexpected DB/IO failures stay in the server log; the caller gets
            # a sanitized message rather than internals (mirrors people_search).
            logger.exception("image_generate failed")
            if log_run_id:
                execution_logger.fail_command_run(
                    log_run_id,
                    exc,
                    summary=_image_log_summary(refs),
                )
            payload = {"error": _sanitize_unexpected_error(exc)}
            if refs:
                payload["images"] = refs
            return json.dumps(payload, ensure_ascii=False)

    return image_generate


def _ctx_str(ctx: Dict[str, Any], key: str) -> Optional[str]:
    value = ctx.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _locked_quality(ctx: Dict[str, Any], quality: Optional[str]) -> Optional[str]:
    """Force the configured quality for LLM-driven calls when locked.

    Agent chat and Task Agent let the LLM choose arguments
    (``llm_decides_params``), so when ``image_generation.lock_llm_quality`` is
    enabled their requested ``quality`` is ignored and replaced with
    ``image_generation.llm_quality``. Workflow capability nodes pass explicit
    inputs (``llm_decides_params`` False) and keep their chosen quality.
    """
    if not ctx.get("llm_decides_params"):
        return quality
    from obsidian_ai_hub.utils import config as app_config

    if not bool(getattr(app_config, "IMAGE_GENERATION_LOCK_LLM_QUALITY", True)):
        return quality
    return str(getattr(app_config, "IMAGE_GENERATION_LLM_QUALITY", "low") or "low")


def _make_image_edit_tool(trusted_ctx: Optional[Dict[str, Any]] = None) -> BaseTool:
    """Build the ``image_edit`` tool bound to the trusted run context.

    Resolves the source (current attachment / path / media id) into the media
    library via ``obsidian_ai_hub.media.ingest`` before calling the provider,
    so no client path or base64 payload reaches the generation call directly.
    """
    ctx = trusted_ctx if isinstance(trusted_ctx, dict) else {}

    @tool("image_edit", args_schema=ImageEditInput)
    def image_edit(
        prompt: str,
        use_current_attachment: bool = False,
        source_media_id: Optional[str] = None,
        source_path: Optional[str] = None,
        mask_media_id: Optional[str] = None,
        mask_path: Optional[str] = None,
        size: Optional[str] = None,
        quality: Optional[str] = None,
        output_format: str = "png",
        input_fidelity: Optional[str] = None,
        background: Optional[str] = None,
        count: int = 1,
    ) -> str:
        """Edit a source image with a text prompt and save the results.

        Returns a JSON object with ``images`` references like ``image_generate``.
        """
        from obsidian_ai_hub.agents import store as agent_store
        from obsidian_ai_hub.media import generation, ingest, store
        from obsidian_ai_hub.utils import config as app_config

        refs: List[Dict[str, Any]] = []
        log_run_id: Optional[str] = None
        try:
            max_count = int(
                getattr(app_config, "IMAGE_GENERATION_MAX_COUNT", 4) or 4
            )
            if count > max_count:
                raise ValueError(f"count must be at most {max_count}")
            model = str(
                getattr(app_config, "IMAGE_GENERATION_MODEL", "")
                or "gpt-image-2.5-sunburst"
            )
            session_id = _ctx_str(ctx, "session_id")
            run_id = _ctx_str(ctx, "run_id")
            task_id = _ctx_str(ctx, "task_id")
            prompt_text = prompt.strip()
            source_kind = (
                "attachment"
                if use_current_attachment
                else "path"
                if source_path
                else "media"
            )
            mask_id_for_log: Optional[str] = None

            if use_current_attachment:
                user_message_id = _ctx_str(ctx, "user_message_id")
                message = (
                    agent_store.get_message(user_message_id)
                    if user_message_id
                    else None
                )
                source = ingest.ingest_attachment(
                    (message or {}).get("attachments"),
                    prompt=prompt_text,
                    session_id=session_id,
                    run_id=run_id,
                    task_id=task_id,
                )
                if source is None:
                    raise ValueError(
                        "No image attachment was found in the current turn."
                    )
            elif source_path:
                source = ingest.ingest_path(
                    source_path,
                    prompt=prompt_text,
                    session_id=session_id,
                    run_id=run_id,
                    task_id=task_id,
                )
            else:
                source = ingest.ingest_media_id(str(source_media_id))

            source_bytes, source_mime = ingest.read_media_bytes(source["media_id"])

            mask_bytes: Optional[bytes] = None
            mask_mime: Optional[str] = None
            if mask_path:
                mask = ingest.ingest_path(
                    mask_path, session_id=session_id, run_id=run_id, task_id=task_id
                )
                mask_id_for_log = mask["media_id"]
                mask_bytes, mask_mime = ingest.read_media_bytes(mask["media_id"])
            elif mask_media_id:
                mask = ingest.ingest_media_id(mask_media_id)
                mask_id_for_log = mask["media_id"]
                mask_bytes, mask_mime = ingest.read_media_bytes(mask["media_id"])

            if mask_bytes is not None:
                # OpenAI edits require a PNG mask with the source dimensions.
                if mask_mime != "image/png":
                    raise ValueError("mask must be a PNG image")
                if generation.image_dimensions(mask_bytes) != generation.image_dimensions(
                    source_bytes
                ):
                    raise ValueError(
                        "mask dimensions must match the source image dimensions"
                    )

            quality = _locked_quality(ctx, quality)
            log_run_id = f"img_{uuid.uuid4().hex}"
            execution_logger.start_command_run(
                log_run_id,
                "image.edit",
                {
                    "operation": "edit",
                    "prompt": prompt_text,
                    "model": model,
                    "size": size,
                    "quality": quality,
                    "output_format": output_format,
                    "count": count,
                    "background": background,
                    "input_fidelity": input_fidelity,
                    "source_kind": source_kind,
                    "source_media_id": source["media_id"],
                    "mask_media_id": mask_id_for_log,
                    "session_id": session_id,
                    "run_id": run_id,
                    "task_id": task_id,
                    "workflow_run_id": _ctx_str(ctx, "workflow_run_id"),
                },
            )
            images = generation.edit_images(
                prompt_text,
                source_bytes,
                image_mime=source_mime,
                mask_data=mask_bytes,
                mask_mime=mask_mime,
                model=model,
                size=size,
                quality=quality,
                output_format=output_format,
                background=background,
                input_fidelity=input_fidelity,
                count=count,
            )
            for image in images:
                width, height = generation.image_dimensions(image.data)
                refs.append(
                    store.save_generated_image(
                        image,
                        prompt=prompt_text,
                        model=model,
                        source="generated",
                        metadata={
                            "operation": "edit",
                            "source_media_id": source["media_id"],
                        },
                        width=width,
                        height=height,
                        session_id=session_id,
                        run_id=run_id,
                        task_id=task_id,
                        workflow_run_id=_ctx_str(ctx, "workflow_run_id"),
                    )
                )
            execution_logger.succeed_command_run(
                log_run_id,
                _image_log_summary(refs),
            )
            return json.dumps(
                {
                    "summary": f"画像を{len(refs)}件編集し保存しました。",
                    "model": model,
                    "images": refs,
                },
                ensure_ascii=False,
            )
        except (
            ImportError,
            RuntimeError,
            ValueError,
            TypeError,
            KeyError,
            OSError,
            *EXPECTED_TOOL_EXCEPTIONS,
        ) as exc:
            logger.warning("image_edit failed: %s", exc)
            if log_run_id:
                execution_logger.fail_command_run(
                    log_run_id,
                    exc,
                    summary=_image_log_summary(refs),
                )
            payload: Dict[str, Any] = {"error": str(exc)}
            if refs:
                payload["images"] = refs
            return json.dumps(payload, ensure_ascii=False)
        except Exception as exc:
            logger.exception("image_edit failed")
            if log_run_id:
                execution_logger.fail_command_run(
                    log_run_id,
                    exc,
                    summary=_image_log_summary(refs),
                )
            payload = {"error": _sanitize_unexpected_error(exc)}
            if refs:
                payload["images"] = refs
            return json.dumps(payload, ensure_ascii=False)

    return image_edit
