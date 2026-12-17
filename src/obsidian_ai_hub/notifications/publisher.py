from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from obsidian_ai_hub.notifications.adapters.line import send_line_push_result
from obsidian_ai_hub.notifications.adapters.ntfy import send_ntfy_result
from obsidian_ai_hub.notifications.adapters.web_push import send_web_push_result
from obsidian_ai_hub.notifications.models import (
    NOTIFICATION_CATEGORIES,
    NotificationEvent,
)
from obsidian_ai_hub.notifications.store import (
    create_inbox_notification,
    get_notification_settings,
    list_active_web_push_subscriptions,
    mark_notification_delivery_unknown,
    update_notification_channel_delivery,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotificationPublishResult:
    """Outcome of one publish attempt.

    ``inbox_created`` means the alert is persisted in the notification inbox.
    ``delivered`` means at least one external channel (LINE, Web Push, or ntfy)
    accepted it.  A caller may want to dedupe on the inbox record even when
    external delivery failed, so the two states are reported separately.
    """

    inbox_created: bool
    delivered: bool


def publish_notification(event: NotificationEvent) -> bool:
    """Publish a notification and return whether an external channel accepted it.

    Backward-compatible wrapper around :func:`publish_notification_result`.
    """
    return publish_notification_result(event).delivered


def publish_notification_result(event: NotificationEvent) -> NotificationPublishResult:
    """Save and attempt a notification once, preserving each channel's outcome.

    The record is committed before delivery.  Each channel is then committed as
    pending, in progress, skipped, accepted, failed, or unknown independently,
    so a failure after one external call cannot make an untried channel look
    intentionally skipped.  Must be called after the caller's transaction
    commits and never raises to that caller.
    """
    if event.category not in NOTIFICATION_CATEGORIES:
        return NotificationPublishResult(inbox_created=False, delivered=False)

    notification_id: str | None = None
    try:
        notification_id = create_inbox_notification(event)
        delivery_event = replace(event, notification_id=notification_id)
        settings = get_notification_settings()
        category = delivery_event.category

        line_accepted = False
        line_enabled_for_category = settings["line_enabled"] and settings[f"line_{category}"]
        if not settings["line_enabled"]:
            update_notification_channel_delivery(
                notification_id, channel="line", status="skipped", failure_reason="channel_disabled"
            )
        elif not line_enabled_for_category:
            update_notification_channel_delivery(
                notification_id, channel="line", status="skipped", failure_reason="category_disabled"
            )
        else:
            update_notification_channel_delivery(notification_id, channel="line", status="in_progress")
            line_result = send_line_push_result(delivery_event)
            line_status, line_reason = {
                "sent": ("accepted", None),
                "not_configured": ("skipped", "configuration_missing"),
                "failed": ("failed", "api_rejected_or_adapter_error"),
            }[line_result]
            update_notification_channel_delivery(
                notification_id, channel="line", status=line_status, failure_reason=line_reason
            )
            line_accepted = line_status == "accepted"

        web_push_accepted = False
        if not settings["web_push_enabled"]:
            update_notification_channel_delivery(
                notification_id, channel="web_push", status="skipped", failure_reason="channel_disabled"
            )
        elif not settings[f"web_push_{category}"]:
            update_notification_channel_delivery(
                notification_id, channel="web_push", status="skipped", failure_reason="category_disabled"
            )
        else:
            subscriptions = list_active_web_push_subscriptions()
            if not subscriptions:
                update_notification_channel_delivery(
                    notification_id,
                    channel="web_push",
                    status="skipped",
                    failure_reason="no_active_subscriptions",
                )
            else:
                update_notification_channel_delivery(
                    notification_id, channel="web_push", status="in_progress"
                )
                result = send_web_push_result(delivery_event, subscriptions)
                status, reason = {
                    "sent": ("accepted", None),
                    "partial_success": ("partial_accepted", "some_targets_failed"),
                    "failed": ("failed", "api_rejected_or_adapter_error"),
                    "disabled": ("skipped", "configuration_missing"),
                    "no_subscriptions": ("skipped", "no_active_subscriptions"),
                }[result["status"]]
                update_notification_channel_delivery(
                    notification_id,
                    channel="web_push",
                    status=status,
                    failure_reason=reason,
                    target_count=result["target_count"],
                    success_count=result["success_count"],
                    failure_count=result["failure_count"],
                )
                web_push_accepted = result["success_count"] > 0

        ntfy_accepted = False
        if not settings["ntfy_enabled"]:
            update_notification_channel_delivery(
                notification_id, channel="ntfy", status="skipped", failure_reason="channel_disabled"
            )
        elif not settings[f"ntfy_{category}"]:
            update_notification_channel_delivery(
                notification_id, channel="ntfy", status="skipped", failure_reason="category_disabled"
            )
        else:
            update_notification_channel_delivery(notification_id, channel="ntfy", status="in_progress")
            ntfy_result = send_ntfy_result(delivery_event)
            ntfy_status, ntfy_reason = {
                "sent": ("accepted", None),
                "not_configured": ("skipped", "configuration_missing"),
                "failed": ("failed", "api_rejected_or_adapter_error"),
            }[ntfy_result]
            update_notification_channel_delivery(
                notification_id, channel="ntfy", status=ntfy_status, failure_reason=ntfy_reason
            )
            ntfy_accepted = ntfy_status == "accepted"

        return NotificationPublishResult(
            inbox_created=True,
            delivered=line_accepted or web_push_accepted or ntfy_accepted,
        )
    except Exception as exc:
        if notification_id is not None:
            mark_notification_delivery_unknown(notification_id)
        logger.warning("Notification publish interrupted: %s (%s)", type(exc).__name__, event.event_type)
        return NotificationPublishResult(
            inbox_created=notification_id is not None,
            delivered=False,
        )
