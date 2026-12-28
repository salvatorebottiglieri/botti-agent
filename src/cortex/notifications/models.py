"""Notification vocabulary: kinds, push subscriptions and outbound notifications."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class NotificationKind(StrEnum):
    """The wire `kind` values the app decodes; unknown kinds are ignored."""

    GOAL_TERMINAL = "goal_terminal"
    CONSENT_PENDING = "consent_pending"


@dataclass(frozen=True, slots=True)
class PushSubscription:
    """One device's UnifiedPush endpoint registered with Cortex."""

    id: UUID
    endpoint: str
    device_label: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Notification:
    """One notification raised from a system event: an idempotency key and facts."""

    key: str
    kind: NotificationKind
    fields: dict[str, Any]

    def to_wire(self) -> dict[str, Any]:
        """The exact JSON body POSTed to every endpoint: `kind` plus the facts."""
        return {"kind": self.kind.value, **self.fields}
