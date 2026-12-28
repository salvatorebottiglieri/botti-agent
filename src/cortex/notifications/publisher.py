"""The notification publisher: event → notification mapping and scheduled delivery.

`EventBus.publish` awaits its handlers, so a handler that POSTed inline would
make a goal completion or a chat turn wait on an unreachable endpoint. The
publisher maps the event, dedupes by idempotency key, schedules one tracked
background delivery task and returns; the task resolves endpoints, POSTs the
facts JSON with a short timeout and logs and drops failures (no retry, no
outbox — D13).
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

from cortex.events.base import BaseEvent
from cortex.notifications.interfaces import PushSubscriptionRepository
from cortex.notifications.models import Notification, NotificationKind

logger = logging.getLogger(__name__)


def notification_for_event(
    event_type: str, payload: Mapping[str, Any]
) -> Notification | None:
    """Map a bus event to a notification, or None when it is not one we push.

    Pure over the payload: no imports of `execution`, `agentic`, `goals` or
    `sessions`, only the facts the emitters already publish.
    """
    if event_type == "goal.completed":
        goal_id = payload.get("goal_id")
        if not goal_id:
            return None
        return Notification(
            key=f"goal:{goal_id}:completed",
            kind=NotificationKind.GOAL_TERMINAL,
            fields={
                "goal_id": str(goal_id),
                "status": "completed",
                "description": payload.get("description") or "",
                "message": payload.get("message") or None,
                "error": None,
            },
        )

    if event_type == "goal.failed":
        goal_id = payload.get("goal_id")
        if not goal_id:
            return None
        return Notification(
            key=f"goal:{goal_id}:failed",
            kind=NotificationKind.GOAL_TERMINAL,
            fields={
                "goal_id": str(goal_id),
                "status": "failed",
                "description": payload.get("description") or "",
                "message": None,
                "error": payload.get("error") or None,
            },
        )

    if event_type == "consent.requested":
        session_id = payload.get("session_id")
        tool_call_id = payload.get("tool_call_id")
        if not session_id or not tool_call_id:
            return None
        return Notification(
            key=f"consent:{session_id}:{tool_call_id}",
            kind=NotificationKind.CONSENT_PENDING,
            fields={
                "session_id": str(session_id),
                "tool_name": str(payload.get("tool_name") or ""),
                "tool_call_id": str(tool_call_id),
                "question": str(payload.get("question") or ""),
            },
        )

    return None


class NotificationPublisher:
    """Schedules outbound HTTP deliveries for the events it is subscribed to."""

    def __init__(
        self,
        repository: PushSubscriptionRepository,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 5.0,
        max_keys: int = 512,
    ) -> None:
        self._repository = repository
        self._timeout = timeout
        self._max_keys = max_keys
        self._owns_client = client is None
        self._client = client if client is not None else httpx.AsyncClient(timeout=timeout)
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._tasks: set[asyncio.Task[None]] = set()

    async def handle_event(self, event: BaseEvent) -> None:
        """Map, dedupe and schedule delivery; return before any network I/O."""
        try:
            notification = notification_for_event(event.type, event.payload)
            if notification is None:
                return
            if notification.key in self._seen:
                return
            self._seen[notification.key] = None
            while len(self._seen) > self._max_keys:
                self._seen.popitem(last=False)
            task = asyncio.create_task(self._deliver(notification))
            self._tasks.add(task)
            task.add_done_callback(self._discard_task)
        except Exception as exc:
            logger.warning("Could not schedule notification delivery: %s", exc)

    def _discard_task(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exception = task.exception()
        if exception is not None:
            logger.warning("Notification delivery task failed: %s", exception)

    async def _deliver(self, notification: Notification) -> None:
        """POST the wire payload to every registered endpoint; never raise."""
        try:
            subscriptions = await self._repository.list_all()
        except Exception as exc:
            logger.warning("Could not read push subscriptions: %s", exc)
            return
        if not subscriptions:
            return
        wire = notification.to_wire()
        for subscription in subscriptions:
            endpoint = subscription.endpoint
            parsed = urlsplit(endpoint)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                logger.warning("Skipping push endpoint with unsupported scheme")
                continue
            try:
                response = await self._client.post(endpoint, json=wire)
            except Exception as exc:
                logger.warning("Push delivery to %s failed: %s", endpoint, exc)
                continue
            if not 200 <= response.status_code < 300:
                logger.warning(
                    "Push endpoint %s answered HTTP %d",
                    endpoint,
                    response.status_code,
                )

    async def idle(self) -> None:
        """Await every delivery task currently pending (test seam)."""
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def aclose(self) -> None:
        """Cancel pending deliveries and close the client if the publisher owns it."""
        try:
            tasks = list(self._tasks)
            for task in tasks:
                task.cancel()
            if tasks:
                try:
                    await asyncio.gather(*tasks, return_exceptions=True)
                except (asyncio.CancelledError, Exception):
                    pass
            self._tasks.clear()
            if self._owns_client:
                try:
                    await self._client.aclose()
                except Exception as exc:
                    logger.warning("Could not close notification HTTP client: %s", exc)
        except Exception as exc:
            logger.warning("Could not close notification publisher: %s", exc)
