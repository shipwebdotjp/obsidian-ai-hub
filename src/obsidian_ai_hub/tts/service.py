"""Turn one assistant message into playable audio.

The split here is deliberate: :func:`prepare` resolves the message and its
cache state without touching the engine, and :class:`SpeechStream` only runs
when the cache missed. Notification and mobile entry points (Phase 2) can reuse
``normalize → synthesize`` without going through a message id.

Operation-scenario contract (see ``docs/development-quality-playbook.md``):

| 段階 | 入力と正本 | 識別子 | 永続化 | 次に読む主体 | 停止・失敗時 | 不可逆操作 |
| --- | --- | --- | --- | --- | --- | --- |
| 要求 | `session_id` + `message_id`。本文の正本は `agent_messages.content` | `message_id` | なし | 応答 | 不正は例外（route が 400/404） | なし |
| 正規化 | DB の Markdown | `NORM_VERSION` + テキスト | なし | 合成 | 空なら `MessageNotSpeakable`（409） | なし |
| プロバイダ解決 | サーバー設定の provider / base_url / model / voice | `EngineIdentity`（秘密を含まない） | なし | 照会 | 未知 provider・不正 URL は `TtsConfigError`（503） | なし |
| 照会 | キー | sha256 | 既存ファイル | 応答 | 破損は miss 扱い。hit なら上流へ送らない | なし |
| 合成 | 正規化テキスト + `EngineIdentity` | — | 一時ファイル | 応答 | 初回チャンクの失敗は 502/504。自動リトライしない | 外部プロバイダでは本文の送信 |
| 確定 | 完成した音声 | キー | `<cache>/<xx>/<key>.mp3` | 次回の照会 | 途中終了では `abort()`（残さない） | アプリ外ファイル書込み |
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator, Optional

import anyio

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.tts import cache
from obsidian_ai_hub.tts.engine import (
    EngineIdentity,
    SpeechEngine,
    TtsEngineError,
    engine_identity,
)
from obsidian_ai_hub.tts.normalize import (
    NORM_VERSION,
    SEGMENT_VERSION,
    normalize_for_speech,
    split_segments,
)
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

GENERATION_SPEED = 1.0
READ_CHUNK_BYTES = 64 * 1024


class TtsDisabled(RuntimeError):
    """TTS is turned off in configuration."""


class SpeechMessageNotFound(LookupError):
    """The message does not exist or does not belong to the given session."""


class SpeechMessageNotAssistant(ValueError):
    """Only assistant messages can be read aloud."""


class SpeechNotSpeakable(ValueError):
    """The message has no readable text (for example, only a code block)."""


@dataclass(frozen=True)
class SegmentPlan:
    """One sentence-sized unit: the cache entry and the playback step."""

    index: int
    text: str
    key: str
    cached_path: Optional[Path]


@dataclass(frozen=True)
class SpeechPlan:
    session_id: Optional[str]
    message_id: Optional[str]
    segments: tuple[SegmentPlan, ...]
    identity: EngineIdentity
    root: Path

    @property
    def cache_hit(self) -> bool:
        return bool(self.segments) and all(
            segment.cached_path is not None for segment in self.segments
        )


def _segment_plan(
    index: int, text: str, identity: EngineIdentity, root: Path
) -> SegmentPlan:
    key = cache.cache_key(
        norm_version=NORM_VERSION,
        segment_version=SEGMENT_VERSION,
        provider=identity.provider,
        engine=identity.engine,
        endpoint=identity.endpoint,
        model=identity.model,
        voice=identity.voice,
        settings=identity.settings,
        speed=GENERATION_SPEED,
        text=text,
    )
    return SegmentPlan(
        index=index, text=text, key=key, cached_path=cache.lookup(root, key)
    )


def _plan_for_normalized(
    normalized: str,
    *,
    session_id: Optional[str],
    message_id: Optional[str],
) -> SpeechPlan:
    segments = split_segments(normalized)
    if not segments:
        raise SpeechNotSpeakable("no speakable text")
    identity = engine_identity()
    root = cache.cache_root()
    return SpeechPlan(
        session_id=session_id,
        message_id=message_id,
        segments=tuple(
            _segment_plan(index, text, identity, root)
            for index, text in enumerate(segments)
        ),
        identity=identity,
        root=root,
    )


def prepare(session_id: str, message_id: str) -> SpeechPlan:
    """Resolve *message_id* to speakable segments and their cache state."""
    if not config.TTS_ENABLED:
        raise TtsDisabled("tts is disabled")

    message = agent_store.get_message(message_id)
    if message is None or message.get("session_id") != session_id:
        raise SpeechMessageNotFound("message not found")
    if message.get("role") != "assistant":
        raise SpeechMessageNotAssistant("only assistant messages can be spoken")

    text = normalize_for_speech(
        str(message.get("content") or ""), max_chars=int(config.TTS_MAX_CHARS)
    )
    return _plan_for_normalized(text, session_id=session_id, message_id=message_id)


def prepare_text(text: str) -> SpeechPlan:
    """Resolve client text to segments (progressive playback).

    The server remains the authority for normalization, segmentation and the
    cache key; the client only decides *when* to send a candidate.
    """
    if not config.TTS_ENABLED:
        raise TtsDisabled("tts is disabled")
    normalized = normalize_for_speech(text, max_chars=int(config.TTS_MAX_CHARS))
    return _plan_for_normalized(normalized, session_id=None, message_id=None)


class _SegmentStream:
    """One segment: a cached file or a freshly synthesized, cached stream."""

    def __init__(
        self,
        segment: SegmentPlan,
        root: Path,
        engine: Optional[SpeechEngine],
    ) -> None:
        self._segment = segment
        self._root = root
        self._engine = engine
        self._iterator: Optional[AsyncIterator[bytes]] = None
        self._writer: Optional[cache.CacheWriter] = None
        self._file = None
        self._cached_handle = None
        self._first: bytes = b""
        self._completed = False
        self._finished = False

    async def start(self) -> None:
        """Open a cached file or pull the first synthesized chunk."""
        segment = self._segment
        if segment.cached_path is not None:
            try:
                handle = segment.cached_path.open("rb")
            except OSError:
                logger.info(
                    "TTS cache entry disappeared; regenerating %s", segment.key
                )
            else:
                try:
                    first = await anyio.to_thread.run_sync(
                        handle.read, READ_CHUNK_BYTES
                    )
                except OSError:
                    logger.info(
                        "TTS cache read failed; regenerating %s", segment.key
                    )
                    first = b""
                if first:
                    self._cached_handle = handle
                    self._first = first
                    return
                try:
                    handle.close()
                except OSError:
                    logger.debug("Failed to close TTS cache handle", exc_info=True)

        if self._engine is None:
            raise TtsEngineError("no speech engine configured")
        self._iterator = self._engine.stream(segment.text)
        try:
            self._first = await self._iterator.__anext__()
        except StopAsyncIteration:
            raise TtsEngineError("speech engine returned no audio") from None
        await self._open_writer()

    async def _open_writer(self) -> None:
        """Best-effort cache write; a cache failure must not break playback."""
        try:
            self._writer = cache.CacheWriter(self._root, self._segment.key)
            self._file = self._writer.__enter__()
        except (OSError, ValueError):
            logger.warning("TTS cache write is unavailable", exc_info=True)
            self._writer = None
            self._file = None
            return
        try:
            self._file.write(self._first)
        except OSError:
            logger.warning("TTS cache write failed", exc_info=True)
            self._writer.abort()
            self._writer = None
            self._file = None

    async def chunks(self) -> AsyncIterator[bytes]:
        yield self._first
        try:
            if self._cached_handle is not None:
                while True:
                    chunk = await anyio.to_thread.run_sync(
                        self._cached_handle.read, READ_CHUNK_BYTES
                    )
                    if not chunk:
                        break
                    yield chunk
            else:
                assert self._iterator is not None
                async for chunk in self._iterator:
                    if self._file is not None:
                        try:
                            self._file.write(chunk)
                        except OSError:
                            logger.warning(
                                "TTS cache write failed mid-stream", exc_info=True
                            )
                            self._drop_writer()
                    yield chunk
                self._completed = True
        finally:
            await self._finish()

    def _drop_writer(self) -> None:
        if self._writer is not None:
            self._writer.abort()
        self._writer = None
        self._file = None

    async def aclose(self) -> None:
        await self._finish()

    async def _finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        if self._cached_handle is not None:
            try:
                self._cached_handle.close()
            except OSError:
                logger.debug("Failed to close TTS cache handle", exc_info=True)
            self._cached_handle = None
        if self._iterator is not None:
            try:
                await self._iterator.aclose()  # type: ignore[attr-defined]
            except BaseException:  # noqa: BLE001 - upstream close is best effort
                logger.debug("Failed to close TTS upstream stream", exc_info=True)
            self._iterator = None
        if self._writer is not None:
            if self._completed:
                try:
                    self._writer.commit()
                except OSError:
                    logger.warning("Failed to commit TTS cache entry", exc_info=True)
                    self._writer.abort()
            else:
                self._writer.abort()
            self._writer = None
            self._file = None


class SpeechStream:
    """Compose the segments of one message (or text) into a single mp3 stream.

    ``start()`` initializes the first segment so engine failures still surface
    as HTTP errors before the response body begins. Each segment is cached
    independently when it completes; a disconnect removes only the unfinished
    segment, and earlier segments stay reusable.
    """

    def __init__(self, plan: SpeechPlan, engine: Optional[SpeechEngine] = None) -> None:
        self._plan = plan
        self._engine = engine
        self._index = 0
        self._current: Optional[_SegmentStream] = None

    async def start(self) -> None:
        await self._open_next()
        if self._current is None:
            raise TtsEngineError("no speech segments")

    async def _open_next(self) -> None:
        if self._index >= len(self._plan.segments):
            self._current = None
            return
        segment = self._plan.segments[self._index]
        self._index += 1
        stream = _SegmentStream(segment, self._plan.root, self._engine)
        await stream.start()
        self._current = stream

    async def chunks(self) -> AsyncIterator[bytes]:
        try:
            while self._current is not None:
                try:
                    async for chunk in self._current.chunks():
                        yield chunk
                except TtsEngineError as exc:
                    # The status line is already sent. Raising here aborts the
                    # body and browsers surface it as "Load failed" (Safari);
                    # end the body normally so received audio still plays.
                    logger.warning("TTS segment failed mid-response: %s", exc)
                    await self._current.aclose()
                    self._current = None
                    break
                self._current = None
                try:
                    await self._open_next()
                except TtsEngineError as exc:
                    # A later segment could not even start (timeout/unavailable).
                    # Keep the response successful; earlier segments are cached
                    # and the client can retry the message.
                    logger.warning("TTS segment unavailable mid-response: %s", exc)
                    break
        finally:
            if self._current is not None:
                await self._current.aclose()
                self._current = None
            # Enforce even when the client stopped early: earlier segments may
            # already have committed files. Best-effort, off the event loop.
            try:
                await anyio.to_thread.run_sync(
                    cache.enforce_limit,
                    self._plan.root,
                    int(config.TTS_CACHE_MAX_BYTES),
                )
            except OSError:
                logger.warning("Failed to enforce TTS cache limit", exc_info=True)
