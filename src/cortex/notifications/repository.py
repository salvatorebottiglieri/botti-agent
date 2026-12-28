"""Push subscription repositories: the Postgres table and an in-memory test double."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from cortex.db.session import DbSession
from cortex.notifications.interfaces import PushSubscriptionRepository
from cortex.notifications.models import PushSubscription

_COLUMNS = "id, endpoint, device_label, created_at, updated_at"


def _row_to_subscription(row: Any) -> PushSubscription:
    """Map a returned row (asyncpg.Record or dict) to the model."""
    return PushSubscription(
        id=row["id"],
        endpoint=row["endpoint"],
        device_label=row["device_label"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PostgresPushSubscriptionRepository(PushSubscriptionRepository):
    """Stores push destinations in `push_subscriptions` (the module's own table)."""

    def __init__(
        self, session_factory: Callable[[], AbstractAsyncContextManager[Any]] = DbSession
    ) -> None:
        self._session_factory = session_factory

    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:
        """Insert or update by endpoint; an omitted label keeps the stored one."""
        async with self._session_factory() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO push_subscriptions (endpoint, device_label)
                VALUES ($1, $2)
                ON CONFLICT (endpoint) DO UPDATE SET
                    device_label = COALESCE(
                        EXCLUDED.device_label, push_subscriptions.device_label
                    ),
                    updated_at = NOW()
                RETURNING {_COLUMNS}
                """,
                endpoint,
                device_label,
            )
        return _row_to_subscription(row)

    async def remove(self, subscription_id: UUID) -> bool:
        """Delete one subscription; False when it did not exist."""
        async with self._session_factory() as db:
            row = await db.fetchrow(
                """
                DELETE FROM push_subscriptions
                WHERE id = $1
                RETURNING 1
                """,
                subscription_id,
            )
        return row is not None

    async def list_all(self) -> list[PushSubscription]:
        """Every subscription, oldest first."""
        async with self._session_factory() as db:
            rows = await db.fetch(
                f"""
                SELECT {_COLUMNS}
                FROM push_subscriptions
                ORDER BY created_at
                """
            )
        return [_row_to_subscription(row) for row in rows]


class InMemoryPushSubscriptionRepository(PushSubscriptionRepository):
    """Same semantics as Postgres, keyed by endpoint; for tests and read paths."""

    def __init__(self) -> None:
        self._by_endpoint: dict[str, PushSubscription] = {}

    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:
        now = datetime.now(UTC)
        existing = self._by_endpoint.get(endpoint)
        if existing is None:
            subscription = PushSubscription(
                id=uuid4(),
                endpoint=endpoint,
                device_label=device_label,
                created_at=now,
                updated_at=now,
            )
        else:
            subscription = PushSubscription(
                id=existing.id,
                endpoint=endpoint,
                device_label=device_label if device_label is not None else existing.device_label,
                created_at=existing.created_at,
                updated_at=now,
            )
        self._by_endpoint[endpoint] = subscription
        return subscription

    async def remove(self, subscription_id: UUID) -> bool:
        for endpoint, subscription in self._by_endpoint.items():
            if subscription.id == subscription_id:
                del self._by_endpoint[endpoint]
                return True
        return False

    async def list_all(self) -> list[PushSubscription]:
        return sorted(self._by_endpoint.values(), key=lambda subscription: subscription.created_at)
