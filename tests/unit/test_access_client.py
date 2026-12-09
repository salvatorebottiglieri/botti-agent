"""The container's `SidecarToolExecutor`: envelope out, `ToolResult` in (#203).

One `httpx.MockTransport` handler records every request and answers from a
script, so these tests pin the status mapping, the pending consent kept per
session and the unreachable degradation without touching a socket.

L5: nothing leaves `execute` or `resolve_consent` as an exception — a dead
socket, a timeout, a 5xx and a body that does not decode are all a failed
`ToolResult` with `error == "access sidecar unreachable"`.
"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from cortex.shared.access import CONSENT_CONTROL, ConsentDecision
from cortex.tools.access_client import (
    PendingConsent,
    SidecarToolExecutor,
    read_token,
)
from cortex.tools.interfaces import ToolCall, ToolExecutor, ToolResult

TOKEN = "install-token"


class RecordingExecutor(ToolExecutor):
    """The local executor `ask_user` still reaches, unchanged."""

    def __init__(self, result: ToolResult | None = None) -> None:
        self.calls: list[ToolCall] = []
        self._result = result

    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult:
        self.calls.append(tool_call)
        if self._result is not None:
            return self._result
        return ToolResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            output="asked locally",
        )

    async def execute_many(
        self, tool_calls: list[ToolCall], *, timeout: int | None = None
    ) -> list[ToolResult]:
        return [await self.execute(call, timeout=timeout) for call in tool_calls]


class ScriptedSidecar:
    """A `MockTransport` handler: records each envelope, answers from the script."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers: list[httpx.Response | Exception] = list(answers)
        self.raw: list[httpx.Request] = []
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.raw.append(request)
        self.requests.append(json.loads(request.content))
        if not self.answers:
            raise AssertionError(f"unexpected request: {request.content!r}")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def ok(output: str = "content", execution_time_ms: float = 2.5) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "status": "ok",
            "output": output,
            "execution_time_ms": execution_time_ms,
            "reason": None,
        },
    )


def denied(reason: str = "outside every allowed root") -> httpx.Response:
    return httpx.Response(200, json={"status": "denied", "reason": reason})


def consent_required(reason: str = "not in the shell allowlist") -> httpx.Response:
    return httpx.Response(200, json={"status": "consent_required", "reason": reason})


def failed(reason: str | None = "boom") -> httpx.Response:
    return httpx.Response(200, json={"status": "error", "reason": reason})


def make_executor(
    handler: ScriptedSidecar,
    *,
    local: ToolExecutor | None = None,
    clock=lambda: 100.0,
    consent_ttl_seconds: float = 900.0,
) -> SidecarToolExecutor:
    return SidecarToolExecutor(
        local=local or RecordingExecutor(),
        token=TOKEN,
        base_url="http://sidecar",
        transport=httpx.MockTransport(handler),
        clock=clock,
        consent_ttl_seconds=consent_ttl_seconds,
    )


_UNSTAMPED = object()


def call(
    name: str = "file_read",
    arguments: dict | None = None,
    *,
    call_id: str = "call_fixed",
    session_id=_UNSTAMPED,
) -> ToolCall:
    return ToolCall(
        id=call_id,
        name=name,
        arguments={"path": "/home/u/proj/notes.txt"} if arguments is None else arguments,
        session_id=uuid4() if session_id is _UNSTAMPED else session_id,
    )


class TestStatusMapping:
    """The four answers become four shapes of `ToolResult`."""

    async def test_ok_is_a_success_result(self) -> None:
        sidecar = ScriptedSidecar(ok("file body", 4.5))
        executor = make_executor(sidecar)
        tool_call = call()

        result = await executor.execute(tool_call)

        assert result.success is True
        assert result.output == "file body"
        assert result.execution_time_ms == 4.5
        assert result.tool_call_id == tool_call.id
        assert result.tool_name == "file_read"
        assert sidecar.requests == [
            {
                "version": 1,
                "session_id": str(tool_call.session_id),
                "tool": "file_read",
                "call_id": tool_call.id,
                "args": {"path": "/home/u/proj/notes.txt"},
                "consent": None,
            }
        ]
        assert sidecar.raw[0].headers["authorization"] == f"Bearer {TOKEN}"

    async def test_denied_names_the_permission(self) -> None:
        executor = make_executor(ScriptedSidecar(denied("path is outside every root")))

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "permission denied: path is outside every root"

    async def test_error_is_a_failed_result_with_the_reason(self) -> None:
        executor = make_executor(ScriptedSidecar(failed("the policy file is unreadable")))

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "the policy file is unreadable"

    async def test_error_without_a_reason_falls_back(self) -> None:
        executor = make_executor(ScriptedSidecar(failed(None)))

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "the host sidecar failed"


class TestPendingConsent:
    """`consent_required` is remembered per session, with the exact call."""

    async def test_consent_required_records_the_pending_call(self) -> None:
        reason = "shell command is not allowlisted"
        sidecar = ScriptedSidecar(consent_required(reason))
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "rm -rf /tmp/x"})
        session_id = tool_call.session_id

        result = await executor.execute(tool_call)

        assert result.success is False
        assert result.error == reason
        assert result.control == CONSENT_CONTROL
        assert result.metadata == {
            "call_id": tool_call.id,
            "tool_name": "shell",
            "question": f"Approve shell? {reason}",
        }

        pending = executor.pending_consent(session_id)
        assert isinstance(pending, PendingConsent)
        assert pending.session_id == session_id
        assert pending.call is tool_call
        assert pending.question == f"Approve shell? {reason}"
        assert pending.expires_at == 100.0 + 900.0

    async def test_the_pending_consent_is_frozen(self) -> None:
        executor = make_executor(ScriptedSidecar(consent_required()))
        tool_call = call()
        await executor.execute(tool_call)

        pending = executor.pending_consent(tool_call.session_id)
        assert pending is not None
        assert not hasattr(pending, "__dict__")
        with pytest.raises(FrozenInstanceError):
            pending.question = "something else"  # type: ignore[misc]

    async def test_pending_consents_are_not_shared_across_sessions(self) -> None:
        first, second = call(session_id=uuid4()), call(session_id=uuid4())
        sidecar = ScriptedSidecar(consent_required(), consent_required())
        executor = make_executor(sidecar)

        await executor.execute(first)

        assert executor.pending_consent(first.session_id) is not None
        assert executor.pending_consent(second.session_id) is None

        await executor.execute(second)

        assert executor.pending_consent(first.session_id).call is first  # type: ignore[union-attr]
        assert executor.pending_consent(second.session_id).call is second  # type: ignore[union-attr]

    async def test_an_expired_pending_is_not_answerable_and_the_next_call_asks_again(
        self,
    ) -> None:
        now = [100.0]
        sidecar = ScriptedSidecar(consent_required(), consent_required("ask again"))
        executor = make_executor(
            sidecar, clock=lambda: now[0], consent_ttl_seconds=10.0
        )
        tool_call = call()

        first = await executor.execute(tool_call)
        assert first.control == CONSENT_CONTROL

        now[0] = 111.0

        assert executor.pending_consent(tool_call.session_id) is None

        again = await executor.execute(tool_call)

        assert again.control == CONSENT_CONTROL
        assert len(sidecar.requests) == 2


class TestExpiredPending:
    """An expired pending is a denial, not silence: it answers and sends nothing."""

    @pytest.mark.parametrize(
        "decision",
        [ConsentDecision.APPROVE, ConsentDecision.DENY],
        ids=["approve", "deny"],
    )
    async def test_an_expired_pending_answers_permission_denied_and_sends_nothing(
        self, decision: ConsentDecision
    ) -> None:
        now = [100.0]
        sidecar = ScriptedSidecar(consent_required())
        executor = make_executor(
            sidecar, clock=lambda: now[0], consent_ttl_seconds=10.0
        )
        tool_call = call("shell", {"command": "ls"})

        await executor.execute(tool_call)
        now[0] = 111.0

        assert executor.pending_consent(tool_call.session_id) is None

        result = await executor.resolve_consent(tool_call.session_id, decision)

        assert result is not None
        assert result.success is False
        assert result.error == "permission denied: the approval expired"
        assert result.execution_time_ms == 0.0
        assert result.tool_call_id == tool_call.id
        assert result.tool_name == "shell"
        assert len(sidecar.requests) == 1
        assert executor.pending_consent(tool_call.session_id) is None
        # The expired pending is answered once; the session is left with none.
        assert await executor.resolve_consent(tool_call.session_id, decision) is None


class TestConstruction:
    """A client with nowhere to dial fails at construction, not at call time."""

    def test_no_socket_and_no_base_url_raises(self) -> None:
        with pytest.raises(ValueError, match="socket_path or a base_url"):
            SidecarToolExecutor(local=RecordingExecutor(), token=TOKEN)

    @pytest.mark.parametrize(
        "endpoint",
        [
            {"socket_path": "/run/cortex/access.sock"},
            {"base_url": "http://127.0.0.1:8787"},
        ],
        ids=["socket", "tcp"],
    )
    def test_one_endpoint_is_enough(self, endpoint: dict) -> None:
        executor = SidecarToolExecutor(
            local=RecordingExecutor(), token=TOKEN, **endpoint
        )

        assert isinstance(executor, SidecarToolExecutor)


class TestNonRemoteCalls:
    """A local tool never touches the host; a remote tool needs a session."""

    async def test_a_call_without_a_session_never_reaches_the_host(self) -> None:
        sidecar = ScriptedSidecar()
        executor = make_executor(sidecar)

        result = await executor.execute(call(session_id=None))

        assert result.success is False
        assert result.error == "host access needs a session"
        assert sidecar.requests == []

    async def test_a_local_tool_never_reaches_the_host(self) -> None:
        local = RecordingExecutor(
            ToolResult(
                tool_call_id="call_fixed",
                tool_name="ask_user",
                success=True,
                output="What did you mean?",
            )
        )
        sidecar = ScriptedSidecar()
        executor = make_executor(sidecar, local=local)
        tool_call = call("ask_user", {"question": "What did you mean?"})

        result = await executor.execute(tool_call)

        assert result.output == "What did you mean?"
        assert local.calls == [tool_call]
        assert sidecar.requests == []


class TestUnreachable:
    """L5: an unreachable or broken sidecar is a failed result, never a raise."""

    async def test_a_dead_socket_is_an_error_result(self) -> None:
        executor = make_executor(
            ScriptedSidecar(httpx.ConnectError("no such socket"))
        )

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "access sidecar unreachable"
        assert result.execution_time_ms == 0.0

    async def test_a_timeout_is_an_error_result(self) -> None:
        executor = make_executor(
            ScriptedSidecar(httpx.ReadTimeout("the sidecar did not answer"))
        )

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "access sidecar unreachable"

    async def test_a_500_is_an_error_result(self) -> None:
        executor = make_executor(
            ScriptedSidecar(httpx.Response(500, json={"status": "error"}))
        )

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "access sidecar unreachable"

    async def test_a_body_that_does_not_decode_is_an_error_result(self) -> None:
        executor = make_executor(
            ScriptedSidecar(httpx.Response(200, text="not json"))
        )

        result = await executor.execute(call())

        assert result.success is False
        assert result.error == "access sidecar unreachable"


class TestResolveConsent:
    """Approve re-issues the exact call; deny sends nothing."""

    async def test_approve_resends_the_same_call_with_a_call_scope(self) -> None:
        sidecar = ScriptedSidecar(consent_required(), ok("command ran", 3.0))
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "rm -rf /tmp/x"}, call_id="call_fixed")

        await executor.execute(tool_call)
        result = await executor.resolve_consent(
            tool_call.session_id, ConsentDecision.APPROVE
        )

        assert result is not None
        assert result.success is True
        assert result.output == "command ran"
        assert len(sidecar.requests) == 2
        resent = sidecar.requests[1]
        assert resent["call_id"] == "call_fixed"
        assert resent["args"] == {"command": "rm -rf /tmp/x"}
        assert resent["consent"] == {"scope": "call", "call_id": "call_fixed"}
        assert resent["session_id"] == str(tool_call.session_id)
        assert executor.pending_consent(tool_call.session_id) is None

    async def test_approve_session_sends_a_session_scope(self) -> None:
        sidecar = ScriptedSidecar(consent_required(), ok())
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "ls"})

        await executor.execute(tool_call)
        await executor.resolve_consent(
            tool_call.session_id, ConsentDecision.APPROVE_SESSION
        )

        assert sidecar.requests[1]["consent"] == {"scope": "session", "call_id": "call_fixed"}

    async def test_deny_sends_nothing_and_answers_permission_denied(self) -> None:
        sidecar = ScriptedSidecar(consent_required())
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "rm -rf /tmp/x"})

        await executor.execute(tool_call)
        result = await executor.resolve_consent(
            tool_call.session_id, ConsentDecision.DENY
        )

        assert result is not None
        assert result.success is False
        assert result.error == "permission denied: you denied the pending call"
        assert result.execution_time_ms == 0.0
        assert len(sidecar.requests) == 1
        assert executor.pending_consent(tool_call.session_id) is None

    async def test_no_pending_consent_answers_none(self) -> None:
        sidecar = ScriptedSidecar()
        executor = make_executor(sidecar)

        assert await executor.resolve_consent(uuid4(), ConsentDecision.APPROVE) is None
        assert sidecar.requests == []

    async def test_a_host_that_asks_again_does_not_rearm_the_pending(self) -> None:
        sidecar = ScriptedSidecar(consent_required(), consent_required("still not"))
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "rm -rf /tmp/x"})

        await executor.execute(tool_call)
        result = await executor.resolve_consent(
            tool_call.session_id, ConsentDecision.APPROVE
        )

        assert result is not None
        assert result.success is False
        assert result.error == "the host did not accept the consent"
        assert executor.pending_consent(tool_call.session_id) is None

    async def test_a_dead_socket_during_approval_is_an_error_result(self) -> None:
        sidecar = ScriptedSidecar(
            consent_required(), httpx.ConnectError("no such socket")
        )
        executor = make_executor(sidecar)
        tool_call = call("shell", {"command": "ls"})

        await executor.execute(tool_call)
        result = await executor.resolve_consent(
            tool_call.session_id, ConsentDecision.APPROVE
        )

        assert result is not None
        assert result.success is False
        assert result.error == "access sidecar unreachable"


class TestExecuteMany:
    """The batch path is sequential and keeps the order."""

    async def test_execute_many_is_sequential_in_order(self) -> None:
        sidecar = ScriptedSidecar(ok("one"), denied("nope"))
        executor = make_executor(sidecar)

        results = await executor.execute_many(
            [call(call_id="c1"), call("grep", {"pattern": "x"}, call_id="c2")]
        )

        assert [result.tool_call_id for result in results] == ["c1", "c2"]
        assert results[0].output == "one"
        assert results[1].error == "permission denied: nope"
        assert [request["call_id"] for request in sidecar.requests] == ["c1", "c2"]


class TestReadToken:
    """A deployment that turned host access on without a token fails loudly."""

    def test_reads_and_strips_the_token(self, tmp_path: Path) -> None:
        path = tmp_path / "access-token"
        path.write_text("  abc123\n", encoding="utf-8")

        assert read_token(path) == "abc123"

    def test_a_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            read_token(tmp_path / "missing-token")

    def test_an_empty_file_raises(self, tmp_path: Path) -> None:
        path = tmp_path / "access-token"
        path.write_text("   \n", encoding="utf-8")

        with pytest.raises(ValueError):
            read_token(path)
