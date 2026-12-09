"""The host sidecar's one operation: policy → consent → execute → audit.

`handle` is total for everything the route has already validated (call it with
a tool outside `ACCESS_TOOLS`, or args that are not a dict, and it raises
``ValueError`` so the route can answer 422). A policy failure propagates as
``PolicyError`` — the route maps it to 503 and nothing executes (fail closed).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from pathlib import Path

from cortex.hostaccess.audit import (
    ALLOWED_BY_POLICY,
    CONSENT_REQUIRED,
    CONSENTED,
    DENIED,
    ERROR,
    AuditLog,
    AuditRecord,
)
from cortex.hostaccess.policy import PolicyDecision, decide, load_policy
from cortex.shared.access import (
    ACCESS_TOOLS,
    AccessRequest,
    AccessResponse,
    AccessStatus,
    ConsentScope,
)
from cortex.tools.interfaces import Tool

#: A grant is identified by session, tool and canonical target (L3).
GrantKey = tuple[str, str, str]


class AccessService:
    """Turn a wire request into a wire response, executing on the host."""

    def __init__(
        self,
        policy_path: Path,
        tools: Mapping[str, Tool],
        audit: AuditLog,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._policy_path = policy_path
        self._tools = tools
        self._audit = audit
        self._clock = clock
        self._grants: set[GrantKey] = set()

    async def handle(self, request: AccessRequest) -> AccessResponse:
        """Answer one request; nothing executes while denied or awaiting consent."""
        if not isinstance(request.args, dict):
            raise ValueError("`args` must be an object")
        if request.tool not in ACCESS_TOOLS:
            raise ValueError(f"unknown tool: {request.tool}")

        # Read on every request: an edit applies without a restart, and a broken
        # file fails this call closed instead of running on a stale policy.
        policy = load_policy(self._policy_path)
        decision = decide(policy, request.tool, request.args)

        if decision.needs_consent:
            return await self._handle_consent(request, decision)
        if not decision.allowed:
            self._record(request, decision, DENIED)
            return AccessResponse(status=AccessStatus.DENIED, reason=decision.reason)
        return await self._execute(request, decision, ALLOWED_BY_POLICY)

    async def _handle_consent(
        self, request: AccessRequest, decision: PolicyDecision
    ) -> AccessResponse:
        """A consent question, an approval for this call, or a remembered grant."""
        grant = request.consent
        key = self._grant_key(request, decision)

        if grant is not None and grant.call_id != request.call_id:
            # L4: a grant names one call; an envelope carrying another call's
            # approval is not consent for this one.
            self._record(
                request,
                decision,
                DENIED,
                reason=f"the consent names another call ({grant.call_id}), "
                f"not this call ({request.call_id})",
            )
            return AccessResponse(
                status=AccessStatus.DENIED,
                reason=f"the consent names another call ({grant.call_id}), "
                f"not this call ({request.call_id})",
            )

        if grant is not None:
            if grant.scope is ConsentScope.SESSION:
                self._grants.add(key)
            return await self._execute(request, decision, CONSENTED)

        if key in self._grants:
            return await self._execute(request, decision, CONSENTED)

        self._record(request, decision, CONSENT_REQUIRED)
        return AccessResponse(
            status=AccessStatus.CONSENT_REQUIRED,
            reason=decision.reason,
        )

    async def _execute(
        self, request: AccessRequest, decision: PolicyDecision, audit_decision: str
    ) -> AccessResponse:
        """Run the host tool; every failure becomes `status=error`, never a raise."""
        tool = self._tools.get(request.tool)
        if tool is None:
            reason = f"no host tool named {request.tool}"
            self._record(request, decision, ERROR, reason=reason)
            return AccessResponse(status=AccessStatus.ERROR, reason=reason)

        started = self._clock()
        try:
            result = await tool.execute(dict(request.args))
        except Exception as exc:  # an error answer, never a crash
            reason = str(exc) or f"{type(exc).__name__} raised while executing"
            self._record(request, decision, ERROR, reason=reason)
            return AccessResponse(status=AccessStatus.ERROR, reason=reason)

        elapsed_ms = (self._clock() - started) * 1000.0
        if not result.success:
            reason = result.error or "the tool failed"
            self._record(request, decision, ERROR, reason=reason)
            return AccessResponse(status=AccessStatus.ERROR, reason=reason)

        execution_time_ms = (
            result.execution_time_ms if result.execution_time_ms is not None else elapsed_ms
        )
        self._record(request, decision, audit_decision)
        return AccessResponse(
            status=AccessStatus.OK,
            output=result.output,
            execution_time_ms=execution_time_ms,
        )

    def _grant_key(self, request: AccessRequest, decision: PolicyDecision) -> GrantKey:
        """A session grant covers `(session, tool, canonical target)` and nothing else."""
        return (request.session_id, request.tool, decision.target)

    def _record(
        self,
        request: AccessRequest,
        decision: PolicyDecision,
        audit_decision: str,
        *,
        reason: str | None = None,
    ) -> None:
        """One audit line per decision (L9)."""
        self._audit.record(
            AuditRecord(
                session_id=request.session_id,
                tool=request.tool,
                target=decision.target,
                decision=audit_decision,
                reason=decision.reason if reason is None else reason,
            )
        )
