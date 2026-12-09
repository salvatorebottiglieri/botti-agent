"""The loop's consent seam: the gate it asks.

The loop knows nothing about sockets or policies. It asks a `ConsentGate` for
the session's pending consent and hands it the human's decision; the gate (the
sidecar executor in production) owns the call, its TTL and the wire request.
That keeps the halt testable with a fake gate.

The answer vocabulary (`CONSENT_OPTIONS`) lives in `cortex.shared.access`, next
to `parse_consent_reply`: the labels the UI offers and the parser the loop uses
must agree, so they are one module.
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from cortex.shared.access import ConsentDecision
from cortex.tools import PendingConsent
from cortex.tools.interfaces import ToolResult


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
