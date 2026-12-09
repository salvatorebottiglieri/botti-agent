"""The loop's consent seam: the gate it asks, and the answers it offers.

The loop knows nothing about sockets or policies. It asks a `ConsentGate` for
the session's pending consent and hands it the human's decision; the gate (the
sidecar executor in production) owns the call, its TTL and the wire request.
That keeps the halt testable with a fake gate.

`CONSENT_OPTIONS` is the answer vocabulary the loop offers the UI. Every option
must parse back through `parse_consent_reply`, so the wire labels and the loop's
parser cannot drift apart.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from cortex.shared.access import ConsentDecision
from cortex.tools import PendingConsent
from cortex.tools.interfaces import ToolResult

#: The three answers the loop offers for a consent request, in UI order.
CONSENT_OPTIONS: tuple[str, ...] = (
    "approve",
    "approve for this session",
    "deny",
)


class ConsentGate(Protocol):
    """What the loop needs from whoever holds the pending consent."""

    def pending_consent(self, session_id: UUID) -> PendingConsent | None:
        """The answerable pending consent for a session, or None."""
        ...

    async def resolve_consent(
        self, session_id: UUID, decision: ConsentDecision
    ) -> ToolResult | None:
        """Answer the session's pending consent; None means there is none."""
        ...
