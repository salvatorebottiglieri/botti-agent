"""The container's `ToolExecutor`: envelope out to the host, `ToolResult` in.

`SidecarToolExecutor` replaces `DefaultToolExecutor` at the seam the loop already
has: `file_read`/`file_write`/`grep`/`shell` are sent over the Unix socket (or
the loopback fallback) as an `AccessRequest`, and every answer is mapped back to
a `ToolResult`. Every other tool — `ask_user` — still runs on the local executor,
unchanged.

A `consent_required` answer is remembered for its session as a `PendingConsent`
and returned with `control=CONSENT_CONTROL`; `resolve_consent` re-sends the exact
same call (same `call_id`, same args) with the human's grant, or answers a denial
without touching the host.

Nothing in this module raises out of `execute` or `resolve_consent` (L5): a dead
socket, a timeout, a 5xx and a body that does not decode all become
`ToolResult(success=False, error="access sidecar unreachable")`.

It names no policy, token or audit path (L6): those come in through the
constructor, so the container holds no host path authority.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import httpx

from cortex.shared.access import (
    ACCESS_TOOLS,
    CONSENT_CONTROL,
    AccessRequest,
    AccessResponse,
    AccessStatus,
    ConsentDecision,
    ConsentGrant,
    ConsentScope,
)
from cortex.tools.interfaces import ToolCall, ToolExecutor, ToolResult

logger = logging.getLogger(__name__)

#: The scheme+host httpx needs when the request goes over a Unix socket.
_SOCKET_BASE_URL = "http://sidecar"

#: The sidecar's documented loopback fallback (`cortex-host-access --tcp`).
_DEFAULT_TCP_BASE_URL = "http://127.0.0.1:8787"

#: A connect attempt is kept short even when the read timeout is generous.
_MAX_CONNECT_TIMEOUT = 10.0

_UNREACHABLE = "access sidecar unreachable"


@dataclass(frozen=True, slots=True)
class PendingConsent:
    """The exact call a session is waiting for a human to approve or deny."""

    session_id: UUID
    call: ToolCall
    question: str
    expires_at: float


class SidecarToolExecutor(ToolExecutor):
    """Execute the four filesystem tools on the host, everything else locally."""

    def __init__(
        self,
        *,
        local: ToolExecutor,
        token: str,
        socket_path: str | None = None,
        base_url: str | None = None,
        remote_tools: Collection[str] = ACCESS_TOOLS,
        timeout: float = 30.0,
        consent_ttl_seconds: float = 900.0,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._local = local
        self._token = token
        self._socket_path = socket_path
        self._base_url = base_url
        self._remote_tools = frozenset(remote_tools)
        self._timeout = timeout
        self._consent_ttl_seconds = consent_ttl_seconds
        self._transport = transport
        self._clock = clock
        self._pending: dict[UUID, PendingConsent] = {}

    @property
    def local_executor(self) -> ToolExecutor:
        """The executor that still runs every non-host tool."""
        return self._local

    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult:
        """Send a remote call to the host; delegate a local one unchanged."""
        if tool_call.name not in self._remote_tools:
            return await self._local.execute(tool_call, timeout=timeout)

        if tool_call.session_id is None:
            # The envelope cannot name a session, so the host cannot audit or
            # hold consent for this call: answer without a request.
            return self._failed(tool_call, "host access needs a session")

        request = AccessRequest(
            session_id=str(tool_call.session_id),
            tool=tool_call.name,
            call_id=tool_call.id,
            args=tool_call.arguments,
        )
        response = await self._request_or_none(
            request, timeout=float(timeout) if timeout is not None else None
        )
        if response is None:
            return self._unreachable(tool_call)
        return self._map_response(tool_call, response)

    async def execute_many(
        self, tool_calls: list[ToolCall], *, timeout: int | None = None
    ) -> list[ToolResult]:
        """Execute sequentially, preserving the calls' order."""
        return [await self.execute(call, timeout=timeout) for call in tool_calls]

    def pending_consent(self, session_id: UUID) -> PendingConsent | None:
        """The pending consent for a session; an expired one is dropped."""
        pending = self._pending.get(session_id)
        if pending is None:
            return None
        if self._clock() >= pending.expires_at:
            del self._pending[session_id]
            return None
        return pending

    async def resolve_consent(
        self, session_id: UUID, decision: ConsentDecision
    ) -> ToolResult | None:
        """Answer the session's pending consent; `None` means there is none.

        `deny` sends nothing. `approve`/`approve_session` re-send the exact same
        call with the human's grant; if the host asks again, the call is answered
        as failed and no pending is re-armed (an approval is not renewed by a
        refusal).
        """
        pending = self.pending_consent(session_id)
        if pending is None:
            return None
        del self._pending[session_id]

        if decision == ConsentDecision.DENY:
            return ToolResult(
                tool_call_id=pending.call.id,
                tool_name=pending.call.name,
                success=False,
                error="permission denied: you denied the pending call",
                execution_time_ms=0.0,
            )

        scope = (
            ConsentScope.SESSION
            if decision == ConsentDecision.APPROVE_SESSION
            else ConsentScope.CALL
        )
        request = AccessRequest(
            session_id=str(pending.session_id),
            tool=pending.call.name,
            call_id=pending.call.id,
            args=pending.call.arguments,
            consent=ConsentGrant(scope=scope, call_id=pending.call.id),
        )
        response = await self._request_or_none(request)
        if response is None:
            return self._unreachable(pending.call)
        if response.status == AccessStatus.CONSENT_REQUIRED:
            return self._failed(pending.call, "the host did not accept the consent")
        return self._map_response(pending.call, response)

    async def _send_request(
        self, request: AccessRequest, *, timeout: float | None = None
    ) -> AccessResponse:
        """POST the envelope over the socket (or TCP fallback) and decode it.

        Raises on a non-200 status, a body that does not decode and every
        `httpx.HTTPError`/`OSError`; the two callers turn those into a failed
        `ToolResult`.
        """
        timeout_seconds = self._timeout if timeout is None else timeout
        client_timeout = httpx.Timeout(
            timeout_seconds, connect=min(timeout_seconds, _MAX_CONNECT_TIMEOUT)
        )

        transport: httpx.AsyncBaseTransport | None
        if self._socket_path is not None:
            transport = httpx.AsyncHTTPTransport(uds=self._socket_path)
            base_url = _SOCKET_BASE_URL
        else:
            transport = self._transport
            base_url = self._base_url or _DEFAULT_TCP_BASE_URL

        async with httpx.AsyncClient(
            transport=transport,
            base_url=base_url,
            timeout=client_timeout,
            headers={"Authorization": f"Bearer {self._token}"},
        ) as client:
            response = await client.post("/v1/execute", json=request.to_dict())
            response.raise_for_status()
            return AccessResponse.from_dict(response.json())

    async def _request_or_none(
        self, request: AccessRequest, *, timeout: float | None = None
    ) -> AccessResponse | None:
        """`_send_request`, with every transport/decode failure answered `None`."""
        try:
            return await self._send_request(request, timeout=timeout)
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
            logger.warning("%s: %s", _UNREACHABLE, exc)
            return None

    def _map_response(self, tool_call: ToolCall, response: AccessResponse) -> ToolResult:
        """Turn one host answer into the `ToolResult` the loop understands."""
        if response.status == AccessStatus.OK:
            return ToolResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                success=True,
                output=response.output,
                execution_time_ms=response.execution_time_ms,
            )

        if response.status == AccessStatus.DENIED:
            reason = response.reason or "the host denied the call"
            return self._failed(tool_call, f"permission denied: {reason}")

        if response.status == AccessStatus.CONSENT_REQUIRED:
            reason = response.reason or "the host requires consent"
            question = f"Approve {tool_call.name}? {reason}"
            if tool_call.session_id is not None:
                self._pending[tool_call.session_id] = PendingConsent(
                    session_id=tool_call.session_id,
                    call=tool_call,
                    question=question,
                    expires_at=self._clock() + self._consent_ttl_seconds,
                )
            return ToolResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                success=False,
                error=reason,
                control=CONSENT_CONTROL,
                metadata={
                    "call_id": tool_call.id,
                    "tool_name": tool_call.name,
                    "question": question,
                },
            )

        return self._failed(tool_call, response.reason or "the host sidecar failed")

    def _failed(self, tool_call: ToolCall, error: str) -> ToolResult:
        """A plain failed result for `tool_call`."""
        return ToolResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=False,
            error=error,
        )

    def _unreachable(self, tool_call: ToolCall) -> ToolResult:
        """L5: a transport or protocol failure never escapes the executor."""
        result = self._failed(tool_call, _UNREACHABLE)
        result.execution_time_ms = 0.0
        return result


def read_token(path: str | Path) -> str:
    """Read the install token, failing loudly when there is none.

    A deployment that turned host access on without a token must not silently
    run without authentication: a missing file raises `FileNotFoundError` and an
    empty one `ValueError`, both at startup.
    """
    token = Path(path).read_text(encoding="utf-8").strip()
    if not token:
        raise ValueError(f"the host access token file is empty: {path}")
    return token
