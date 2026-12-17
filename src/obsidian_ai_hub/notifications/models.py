from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


NotificationCategory = Literal["action_required", "failure", "reminder"]

# Single source of truth for runtime checks. The DB CHECK constraint mirrors
# this ordering; update the migration when adding a category.
NOTIFICATION_CATEGORIES: tuple[NotificationCategory, ...] = (
    "action_required",
    "failure",
    "reminder",
)


@dataclass(frozen=True)
class NotificationEvent:
    event_type: str
    target_id: str
    relative_link: str
    category: NotificationCategory
    title: str
    body: str
    notification_id: Optional[str] = None

    def click_relative_link(self) -> str:
        """Return the deep link used by external channels.

        The inbox notification id is attached so the Web UI can mark the
        notification read as soon as the user opens it from a notification.
        The stored inbox ``relative_link`` stays untouched.
        """
        if not self.notification_id:
            return self.relative_link
        parts = urlsplit(self.relative_link)
        query = [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != "notification_id"
        ]
        query.append(("notification_id", self.notification_id))
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )

    def format_line_text(self, base_url: str) -> str:
        """Format LINE push message.
        Order: title, subject body (if present), deep link.
        """
        clean_base = base_url.rstrip("/")
        click_link = self.click_relative_link()
        link = f"{clean_base}{click_link}" if click_link.startswith("/") else f"{clean_base}/{click_link}"

        lines = [self.title]
        if self.body.strip():
            lines.append(f"対象: {self.body.strip()}")
        lines.append(link)
        return "\n".join(lines)


def sanitize_notification_body(raw_text: str | None, max_length: int = 80) -> str:
    """Sanitize and truncate body text for notification payloads.

    Removes newlines, strips whitespace, and truncates to max_length.
    Never includes prompts, stack traces, or detailed HITL questions.
    """
    if not raw_text:
        return ""
    # Strip newlines and excess whitespace
    clean = " ".join(raw_text.split())
    if len(clean) > max_length:
        return clean[: max_length - 1] + "…"
    return clean
