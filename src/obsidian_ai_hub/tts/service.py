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
from typing import AsyncIterator, BinaryIO, Optional

import anyio

from obsidian_ai_hub.agents import store as agent_store
from obsidian_ai_hub.tts import cache
from obsidian_ai_hub.tts.engine import (
    EngineIdentity,
    SpeechEngine,
    TtsEngineError,
    engine_identity,
)
from obsidian_ai_hub.tts.normalize import NORM_VERSION, normalize_for_speech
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
class SpeechPlan:
    session_id: str
    message_id: str
    text: str
    identity: EngineIdentity
    key: str
    root: Path
    cached_path: Optional[Path]

    @property
    def cache_hit(self) -> bool:
        return self.cached_path is not None


def prepare(session_id: str, message_id: str) -> SpeechPlan:
    """Resolve *message_id* to speakable text and its cache state."""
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
    if not text.strip():
        raise SpeechNotSpeakable("no speakable text")

    identity = engine_identity()
    key = cache.cache_key(
        norm_version=NORM_VERSION,
        provider=identity.provider,
        engine=identity.engine,
        endpoint=identity.endpoint,
        model=identity.model,
        voice=identity.voice,
        settings=identity.settings,
        speed=GENERATION_SPEED,
        text=text,
    )
    root = cache.cache_root()
    return SpeechPlan(
        session_id=session_id,
        message_id=message_id,
        text=text,
        identity=identity,
        key=key,
        root=root,
        cached_path=cache.lookup(root, key),
    )


def open_cached(plan: SpeechPlan) -> Optional[BinaryIO]:
    """Open the cached audio, or return ``None`` when it is gone.

    The handle is opened by the caller *before* the streaming response starts,
    so an LRU eviction between lookup and open cannot surface as a 500 in the
    middle of a response body.
    """
    if plan.cached_path is None:
        return None
    try:
        return plan.cached_path.open("rb")
    except OSError:
        logger.info("TTS cache entry disappeared; regenerating %s", plan.key)
        return None


async def stream_cached(handle: BinaryIO) -> AsyncIterator[bytes]:
    # File reads run off the event loop: cached audio can be several MB and
    # must not stall concurrent agent requests.
    try:
        while True:
            chunk = await anyio.to_thread.run_sync(handle.read, READ_CHUNK_BYTES)
            if not chunk:
                return
            yield chunk
    finally:
        try:
            handle.close()
        except OSError:
            logger.debug("Failed to close TTS cache handle", exc_info=True)


class SpeechStream:
    """Stream synthesized audio while committing the cache only on completion.

    ``start()`` pulls the first chunk so that engine failures still surface as
    HTTP errors before the response body begins. Everything after that is a
    plain byte stream; if the client disconnects, the unfinished file is
    removed and nothing is cached.
    """

    def __init__(self, plan: SpeechPlan, engine: Optional[SpeechEngine] = None) -> None:
        self._plan = plan
        self._engine = engine
        self._iterator: Optional[AsyncIterator[bytes]] = None
        self._writer: Optional[cache.CacheWriter] = None
        self._file = None
        self._first: bytes = b""
        self._completed = False

    async def start(self) -> None:
        if self._engine is None:
            raise TtsEngineError("no speech engine configured")
        self._iterator = self._engine.stream(self._plan.text)
        try:
            self._first = await self._iterator.__anext__()
        except StopAsyncIteration:
            raise TtsEngineError("speech engine returned no audio") from None
        await self._open_writer()

    async def _open_writer(self) -> None:
        """Best-effort cache write; a cache failure must not break playback."""
        try:
            self._writer = cache.CacheWriter(self._plan.root, self._plan.key)
            self._file = self._writer.__enter__()
        except (OSError, ValueError):
            # A containment failure or unwritable cache must degrade to
            # no-cache streaming, never abort playback.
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
            assert self._iterator is not None
            async for chunk in self._iterator:
                if self._file is not None:
                    try:
                        self._file.write(chunk)
                    except OSError:
                        logger.warning("TTS cache write failed mid-stream", exc_info=True)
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

    async def _finish(self) -> None:
        try:
            if self._iterator is not None:
                try:
                    await self._iterator.aclose()  # type: ignore[attr-defined]
                except BaseException:  # noqa: BLE001 - upstream close is best effort
                    logger.debug("Failed to close TTS upstream stream", exc_info=True)
                self._iterator = None
        finally:
            # The partial file must be removed even when the request is
            # cancelled while the upstream stream is being closed.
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

            if self._completed:
                try:
                    # Walking up to 1 GiB of files must not stall the loop.
                    await anyio.to_thread.run_sync(
                        cache.enforce_limit,
                        self._plan.root,
                        int(config.TTS_CACHE_MAX_BYTES),
                    )
                except OSError:
                    logger.warning("Failed to enforce TTS cache limit", exc_info=True)
