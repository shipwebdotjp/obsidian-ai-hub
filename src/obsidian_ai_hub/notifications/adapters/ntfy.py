from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

import httpx

from obsidian_ai_hub.notifications.models import NotificationEvent
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)

_TOPIC_PATTERN = re.compile(r"^[-_A-Za-z0-9]{1,64}$")
_ACTION_PRIORITY = 4
_FAILURE_PRIORITY = 3
_ACTION_TAGS = ["warning"]
_FAILURE_TAGS = ["rotating_light"]
_TIMEOUT_SECONDS = 10


def is_valid_ntfy_topic(topic: str) -> bool:
    return bool(_TOPIC_PATTERN.match(topic))


def _click_url(event: NotificationEvent) -> Optional[str]:
    base_url = config.OBSIDIAN_AI_HUB_WEB_URL.rstrip("/")
    if not base_url:
        return None
    relative_link = event.click_relative_link()
    if relative_link.startswith("/"):
        return f"{base_url}{relative_link}"
    return f"{base_url}/{relative_link}"


def _message_text(event: NotificationEvent) -> str:
    body = event.body.strip()
    link = _click_url(event)
    if body and link:
        return f"対象: {body}\n{link}"
    if body:
        return f"対象: {body}"
    if link:
        return link
    return event.title


def send_ntfy_result(event: NotificationEvent) -> str:
    """Send an ntfy notification and return a delivery status string.

    Possible return values: 'sent', 'failed', 'not_configured'. Never raises
    exceptions, and logs warnings without the topic, token, or message body.
    """
    topic = config.NTFY_TOPIC.strip()
    if not topic:
        logger.warning("ntfy notification skipped: NTFY_TOPIC is not configured")
        return "not_configured"
    if not is_valid_ntfy_topic(topic):
        logger.warning("ntfy notification skipped: NTFY_TOPIC is invalid")
        return "not_configured"
    base_url = (config.NTFY_URL or "https://ntfy.sh").rstrip("/")
    payload: Dict[str, Any] = {
        "topic": topic,
        "title": event.title,
        "message": _message_text(event),
        "priority": _ACTION_PRIORITY if event.category == "action_required" else _FAILURE_PRIORITY,
        "tags": _ACTION_TAGS if event.category == "action_required" else _FAILURE_TAGS,
    }
    click = _click_url(event)
    if click:
        payload["click"] = click

    headers: Dict[str, str] = {}
    token = config.NTFY_TOKEN.strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        response = httpx.post(
            f"{base_url}/",
            json=payload,
            headers=headers,
            timeout=_TIMEOUT_SECONDS,
        )
        if 200 <= response.status_code < 300:
            return "sent"
        logger.warning("ntfy notification failed: status_code=%s", response.status_code)
        return "failed"
    except Exception as exc:
        logger.warning("ntfy notification failed: %s", type(exc).__name__)
        return "failed"
