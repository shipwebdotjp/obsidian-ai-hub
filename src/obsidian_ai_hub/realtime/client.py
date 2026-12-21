from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Protocol, cast

import httpx

if TYPE_CHECKING:
    from openai.types.live.media_session_config_param import MediaSessionConfigParam


class CreateOutcomeUnknown(Exception):
    pass


class CreateFailed(Exception):
    pass


class LiveClient(Protocol):
    async def create_webrtc_session(self, session_config: dict, sdp_offer: str) -> tuple[str, str]:
        ...

    def connect_sideband(self, session_id: str):
        ...


class OpenAILiveClient:
    """Thin adapter over the openai SDK Live resources. Replaceable in tests."""

    def __init__(self, api_key: str):
        self._api_key = api_key
        self._client = None

    def _sdk(self):
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(api_key=self._api_key, timeout=30.0, max_retries=0)
        return self._client

    async def create_webrtc_session(self, session_config: dict, sdp_offer: str) -> tuple[str, str]:
        from openai import APIStatusError

        try:
            resp = await self._sdk().live.create(
                session=cast("MediaSessionConfigParam", session_config),
                transport={"type": "webrtc", "sdp": sdp_offer},
            )
        except APIStatusError as exc:
            raise CreateFailed(str(exc)) from exc
        except (httpx.TimeoutException, httpx.ConnectError, asyncio.TimeoutError) as exc:
            raise CreateOutcomeUnknown(str(exc)) from exc
        except Exception as exc:
            # Transport-level failures leave the outcome unknown; do not retry.
            raise CreateOutcomeUnknown(str(exc)) from exc
        try:
            return resp.session.id, resp.transport.sdp
        except Exception as exc:
            # The remote session was already created; outcome is unknown to us.
            raise CreateOutcomeUnknown(str(exc)) from exc

    def connect_sideband(self, session_id: str):
        # max_retries=0: reconnect policy (3s window) is owned by the manager.
        return self._sdk().live.sideband.connect(session_id=session_id, max_retries=0)
