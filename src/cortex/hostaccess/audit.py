"""The host-side audit trail: one JSON line per decision (L9).

The trail is evidence, not a dependency: ``path=None`` (``--audit -``) disables
it, and a write failure is logged and swallowed so it can never turn a policy
answer into a crash.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

#: The top-level routes, from the spec; `allowed-by-policy` and `consented` are
#: the two ways a call may run, so an executed call is never anonymous.
ALLOWED_BY_POLICY = "allowed-by-policy"
CONSENTED = "consented"
DENIED = "denied"
CONSENT_REQUIRED = "consent-required"
ERROR = "error"


@dataclass(frozen=True, slots=True)
class AuditRecord:
    """One decision, with the canonical target and the reason it happened."""

    session_id: str
    tool: str
    target: str
    decision: str
    reason: str = ""


class AuditLog:
    """Append-only JSONL trail; disabled with ``path=None``."""

    def __init__(self, path: Path | None) -> None:
        self._path = path

    def record(self, record: AuditRecord) -> None:
        """Append one line; any write failure is logged, never raised."""
        if self._path is None:
            return

        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "session_id": record.session_id,
            "tool": record.tool,
            "target": record.target,
            "decision": record.decision,
            "reason": record.reason,
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:  # the trail is evidence, never a failure mode
            logger.warning("could not write the host access audit trail: %s", exc)
