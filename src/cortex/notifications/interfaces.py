"""The push subscription repository seam."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from cortex.notifications.models import PushSubscription


class PushSubscriptionRepository(Protocol):
    """The storage seam for push destinations (one row per device endpoint)."""

    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:
        """Register an endpoint, or update its label; the row id is stable."""
        ...

    async def remove(self, subscription_id: UUID) -> bool:
        """Delete a subscription by id; True when a row was deleted."""
        ...

    async def list_all(self) -> list[PushSubscription]:
        """Every registered subscription, oldest first."""
        ...
