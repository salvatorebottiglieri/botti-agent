"""The wire vocabulary both processes speak (ADR-0022, ADR-0023, ADR-0027).

`cortex.shared` is the bottom layer and imports no `cortex` module at runtime
(Law 6), so the container can hold this contract without gaining any host
authority: the policy, the token and the audit path live on the host side.

The envelope is the IPC contract in `docs/specs/host-access-sidecar.md`
§ Endpoint contracts: a request carries the session, the tool, the call and its
args (plus an optional consent grant), and the response carries one of four
statuses. `denied` and `consent_required` are answers, not transport failures.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

#: The only protocol version the sidecar accepts; a mismatch is a 422.
PROTOCOL_VERSION: int = 1

#: The four tools that execute on the host instead of in the container.
ACCESS_TOOLS: tuple[str, ...] = ("file_read", "file_write", "grep", "shell")

#: The `ToolResult.control` token that halts the loop until a human answers.
CONSENT_CONTROL: str = "consent_required"


class AccessStatus(StrEnum):
    """Every answer the sidecar can give; `denied`/`consent_required` are 200."""

    OK = "ok"
    DENIED = "denied"
    CONSENT_REQUIRED = "consent_required"
    ERROR = "error"


class ConsentScope(StrEnum):
    """How long an approval lasts: this call once, or the session."""

    CALL = "call"
    SESSION = "session"


class ConsentDecision(StrEnum):
    """What a human answered to a consent question."""

    APPROVE = "approve"
    DENY = "deny"
    APPROVE_SESSION = "approve_session"


@dataclass(frozen=True, slots=True)
class ConsentGrant:
    """An approval travelling back to the sidecar, bound to one call id (L4)."""

    scope: ConsentScope
    call_id: str


@dataclass(frozen=True, slots=True)
class AccessRequest:
    """One tool call, as the container sends it over the socket."""

    session_id: str
    tool: str
    call_id: str
    args: dict[str, Any] = field(default_factory=dict)
    consent: ConsentGrant | None = None
    version: int = PROTOCOL_VERSION

    def to_dict(self) -> dict[str, Any]:
        """The JSON body: enum values become their wire names."""
        return {
            "version": self.version,
            "session_id": self.session_id,
            "tool": self.tool,
            "call_id": self.call_id,
            "args": dict(self.args),
            "consent": None
            if self.consent is None
            else {"scope": self.consent.scope.value, "call_id": self.consent.call_id},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccessRequest:
        """Rebuild a request, refusing anything the contract does not describe.

        Every malformed shape raises ``ValueError`` so the route answers 422
        instead of guessing at a half-valid request.
        """
        if not isinstance(data, dict):
            raise ValueError("the request envelope must be a JSON object")

        session_id = _required_str(data, "session_id")
        tool = _required_str(data, "tool")
        call_id = _required_str(data, "call_id")

        version = data.get("version", PROTOCOL_VERSION)
        if isinstance(version, bool) or not isinstance(version, int):
            raise ValueError("`version` must be an integer")

        args = data.get("args", {})
        if not isinstance(args, dict):
            raise ValueError("`args` must be a JSON object")

        consent = _parse_consent(data.get("consent"))

        return cls(
            session_id=session_id,
            tool=tool,
            call_id=call_id,
            args=dict(args),
            consent=consent,
            version=version,
        )


@dataclass(frozen=True, slots=True)
class AccessResponse:
    """One tool call's answer, as the sidecar sends it back."""

    status: AccessStatus
    output: str | None = None
    reason: str | None = None
    execution_time_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """The JSON body: the status is its wire name, never a Python enum repr."""
        return {
            "status": self.status.value,
            "output": self.output,
            "reason": self.reason,
            "execution_time_ms": self.execution_time_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AccessResponse:
        """Rebuild a response; an unknown status is not an answer."""
        if not isinstance(data, dict):
            raise ValueError("the response envelope must be a JSON object")

        raw_status = data.get("status")
        if not isinstance(raw_status, str):
            raise ValueError("`status` must be a string")
        try:
            status = AccessStatus(raw_status)
        except ValueError as exc:
            raise ValueError(f"unknown access status: {raw_status!r}") from exc

        output = data.get("output")
        if output is not None and not isinstance(output, str):
            raise ValueError("`output` must be a string or null")

        reason = data.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("`reason` must be a string or null")

        execution_time_ms = data.get("execution_time_ms")
        if execution_time_ms is not None and (
            isinstance(execution_time_ms, bool) or not isinstance(execution_time_ms, int | float)
        ):
            raise ValueError("`execution_time_ms` must be a number or null")

        return cls(
            status=status,
            output=output,
            reason=reason,
            execution_time_ms=execution_time_ms,
        )


def _required_str(data: dict[str, Any], key: str) -> str:
    """A required non-empty string field, or ``ValueError``."""
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"`{key}` must be a non-empty string")
    return value


def _parse_consent(raw: Any) -> ConsentGrant | None:
    """`null` means no consent; anything else must be the exact grant shape."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("`consent` must be an object or null")

    scope = raw.get("scope")
    if not isinstance(scope, str):
        raise ValueError("`consent.scope` must be a string")
    try:
        parsed_scope = ConsentScope(scope)
    except ValueError as exc:
        raise ValueError(f"unknown consent scope: {scope!r}") from exc

    call_id = raw.get("call_id")
    if not isinstance(call_id, str) or not call_id:
        raise ValueError("`consent.call_id` must be a non-empty string")

    if set(raw) != {"scope", "call_id"}:
        raise ValueError("`consent` must carry exactly `scope` and `call_id`")

    return ConsentGrant(scope=parsed_scope, call_id=call_id)


#: The three answers the loop offers for a consent request, in UI order. Every
#: option parses back through `parse_consent_reply` below, so the labels the UI
#: shows and the loop's parser cannot drift apart.
CONSENT_OPTIONS: tuple[str, ...] = (
    "approve",
    "approve for this session",
    "deny",
)

_APPROVE = frozenset({"approve", "yes", "ok", "y", "allow"})
_APPROVE_SESSION = frozenset(
    {"approve_session", "approve for this session", "allow for this session", "always", "allow always"}
)
_DENY = frozenset({"deny", "no", "n", "reject"})


def parse_consent_reply(text: str) -> ConsentDecision | None:
    """Read a human's chat answer; `None` means "still pending".

    Case-insensitive and whitespace-tolerant: the chat is prose, not a form.
    """
    answer = " ".join(text.strip().lower().split())
    if answer in _APPROVE:
        return ConsentDecision.APPROVE
    if answer in _APPROVE_SESSION:
        return ConsentDecision.APPROVE_SESSION
    if answer in _DENY:
        return ConsentDecision.DENY
    return None
