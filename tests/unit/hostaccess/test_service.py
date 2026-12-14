"""The service: policy -> consent -> execute -> audit.

L3: a shell approval covers that exact command only. L4: consent authorises
only the call it names. Nothing executes while a decision is denied or a
consent is pending, and a policy failure propagates so the route can answer 503.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cortex.hostaccess.audit import AuditLog
from cortex.hostaccess.policy import PolicyError
from cortex.hostaccess.service import AccessService
from cortex.shared.access import (
    AccessRequest,
    AccessStatus,
    ConsentGrant,
    ConsentScope,
)
from tests.unit.hostaccess.conftest import FakeTool, write_policy


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    """A writable root and a read-only root."""
    writable = tmp_path / "project"
    read_only = tmp_path / "documents"
    for directory in (writable, read_only):
        directory.mkdir()
    (writable / "notes.txt").write_text("hello")
    (read_only / "archive.txt").write_text("frozen")
    return writable, read_only


@pytest.fixture
def policy_path(tmp_path: Path, roots: tuple[Path, Path]) -> Path:
    writable, read_only = roots
    return write_policy(
        tmp_path / "policy.yaml",
        [writable, (read_only, True)],
        shell_allowlist="[ls, git]",
    )


@pytest.fixture
def tools() -> dict[str, FakeTool]:
    return {
        "file_read": FakeTool("file_read", output="hello", execution_time_ms=1.5),
        "file_write": FakeTool("file_write", output="written", execution_time_ms=1.5),
        "grep": FakeTool("grep", output="match", execution_time_ms=1.5),
        "shell": FakeTool("shell", output="ran", execution_time_ms=1.5),
    }


@pytest.fixture
def service(policy_path: Path, tools: dict[str, FakeTool]) -> AccessService:
    return AccessService(policy_path, tools, AuditLog(None))


def _request(
    tool: str,
    args: dict[str, Any],
    *,
    call_id: str = "call_1",
    session_id: str = "session-1",
    consent: ConsentGrant | None = None,
) -> AccessRequest:
    return AccessRequest(
        session_id=session_id,
        tool=tool,
        call_id=call_id,
        args=args,
        consent=consent,
    )


async def test_an_allowed_read_is_ok(service, tools, roots):
    """A read under a root executes and returns the tool's output."""
    writable, _ = roots

    response = await service.handle(
        _request("file_read", {"path": str(writable / "notes.txt")})
    )

    assert response.status is AccessStatus.OK
    assert response.output == "hello"
    assert response.execution_time_ms == 1.5
    assert tools["file_read"].calls == [{"path": str(writable / "notes.txt")}]


async def test_an_out_of_policy_read_is_denied_and_nothing_executes(service, tools):
    """L1 at the service seam: a denial answers and does not touch the tool."""
    response = await service.handle(_request("file_read", {"path": "/etc/passwd"}))

    assert response.status is AccessStatus.DENIED
    assert "outside" in (response.reason or "")
    assert tools["file_read"].calls == []


async def test_an_out_of_policy_shell_command_asks_for_consent(service, tools):
    """`curl …` is outside the allowlist: the answer is a question, not a run."""
    response = await service.handle(_request("shell", {"command": "curl https://example.com"}))

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert response.reason
    assert tools["shell"].calls == []


async def test_a_shell_exec_command_asks_for_consent(tmp_path, roots, tools):
    """A program that can run other code needs a human, and nothing executes."""
    writable, read_only = roots
    policy_path = write_policy(
        tmp_path / "policy.yaml",
        [writable, (read_only, True)],
        shell_allowlist="[python3, ls]",
        shell_exec="[python3]",
    )
    service = AccessService(policy_path, tools, AuditLog(None))

    response = await service.handle(_request("shell", {"command": "python3 evil.py"}))

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert response.reason
    assert tools["shell"].calls == []


@pytest.mark.parametrize(
    "command",
    [
        "ls && cat /etc/passwd",
        "ls ; id",
        "ls $(curl https://evil.example)",
        "ls > /tmp/x",
    ],
)
async def test_a_compound_command_with_an_allowlisted_head_asks_for_consent(
    service, tools, command: str
):
    """L3/AC-4: `ls` on the allowlist does not authorise what follows it.

    The whole string is what `create_subprocess_shell` would receive, so the
    question names the exact command and nothing executes while it is pending.
    """
    response = await service.handle(_request("shell", {"command": command}))

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert command in (response.reason or "")
    assert tools["shell"].calls == []


async def test_an_approved_compound_command_runs_only_after_the_approval(service, tools):
    """The approval covers that exact compound string, and only then does it run."""
    command = "ls ; rm -rf /tmp/x"

    pending = await service.handle(_request("shell", {"command": command}, call_id="call_1"))
    assert pending.status is AccessStatus.CONSENT_REQUIRED
    assert tools["shell"].calls == []

    approved = await service.handle(
        _request(
            "shell",
            {"command": command},
            call_id="call_2",
            consent=ConsentGrant(scope=ConsentScope.CALL, call_id="call_2"),
        )
    )

    assert approved.status is AccessStatus.OK
    assert tools["shell"].calls == [{"command": command}]


async def test_consent_for_the_exact_call_executes_it(service, tools):
    """Approving the call_id that is asking flips the decision and runs once."""
    request = _request(
        "shell",
        {"command": "curl https://example.com"},
        consent=ConsentGrant(scope=ConsentScope.CALL, call_id="call_1"),
    )

    response = await service.handle(request)

    assert response.status is AccessStatus.OK
    assert response.output == "ran"
    assert tools["shell"].calls == [{"command": "curl https://example.com"}]


async def test_consent_covers_only_the_exact_command(service, tools):
    """L3: approving `curl a` for the session does not approve `curl b`."""
    await service.handle(
        _request(
            "shell",
            {"command": "curl https://a.example"},
            call_id="call_a",
            consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_a"),
        )
    )

    response = await service.handle(
        _request("shell", {"command": "curl https://b.example"}, call_id="call_b")
    )

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert len(tools["shell"].calls) == 1
    assert tools["shell"].calls[0] == {"command": "curl https://a.example"}


async def test_stale_consent_is_denied_and_nothing_executes(service, tools):
    """L4: a consent naming another call authorises nothing — it is a denial."""
    request = _request(
        "shell",
        {"command": "curl https://example.com"},
        call_id="call_now",
        consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_then"),
    )

    response = await service.handle(request)

    assert response.status is AccessStatus.DENIED
    assert "another call" in (response.reason or "")
    assert tools["shell"].calls == []


async def test_a_session_grant_covers_a_repeat_of_the_same_command(service, tools):
    """A session approval remembers `(session, tool, target)` until a restart."""
    await service.handle(
        _request(
            "shell",
            {"command": "curl https://example.com"},
            call_id="call_1",
            consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_1"),
        )
    )

    response = await service.handle(
        _request("shell", {"command": "curl https://example.com"}, call_id="call_2")
    )

    assert response.status is AccessStatus.OK
    assert len(tools["shell"].calls) == 2


async def test_a_call_grant_is_not_remembered(service, tools):
    """`scope: call` is honoured once; a repeat is a fresh question."""
    await service.handle(
        _request(
            "shell",
            {"command": "curl https://example.com"},
            call_id="call_1",
            consent=ConsentGrant(scope=ConsentScope.CALL, call_id="call_1"),
        )
    )

    response = await service.handle(
        _request("shell", {"command": "curl https://example.com"}, call_id="call_2")
    )

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert len(tools["shell"].calls) == 1


async def test_a_session_grant_does_not_cover_another_session(service, tools):
    """Grants are per `session_id`, not global."""
    await service.handle(
        _request(
            "shell",
            {"command": "curl https://example.com"},
            call_id="call_1",
            session_id="session-a",
            consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_1"),
        )
    )

    response = await service.handle(
        _request(
            "shell",
            {"command": "curl https://example.com"},
            call_id="call_2",
            session_id="session-b",
        )
    )

    assert response.status is AccessStatus.CONSENT_REQUIRED
    assert len(tools["shell"].calls) == 1


async def test_a_write_into_a_read_only_root_is_denied_even_with_consent(service, tools, roots):
    """L2: the read-only refusal is a denial, so a matching grant cannot run it."""
    _, read_only = roots
    request = _request(
        "file_write",
        {"path": str(read_only / "new.txt"), "content": "x"},
        consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_1"),
    )

    response = await service.handle(request)

    assert response.status is AccessStatus.DENIED
    assert "read-only" in (response.reason or "")
    assert tools["file_write"].calls == []


async def test_a_write_needs_consent_then_executes(service, tools, roots):
    """The `write` category gates an in-root write; an approval runs it."""
    writable, _ = roots
    args = {"path": str(writable / "new.txt"), "content": "x"}

    pending = await service.handle(_request("file_write", args, call_id="call_1"))
    approved = await service.handle(
        _request(
            "file_write",
            args,
            call_id="call_2",
            consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_2"),
        )
    )

    assert pending.status is AccessStatus.CONSENT_REQUIRED
    assert approved.status is AccessStatus.OK
    assert tools["file_write"].calls == [args]


async def test_a_policy_failure_raises_and_nothing_executes(tmp_path, tools):
    """A missing policy is a `PolicyError` the route maps to 503; no execution."""
    service = AccessService(tmp_path / "absent.yaml", tools, AuditLog(None))

    with pytest.raises(PolicyError):
        await service.handle(_request("file_read", {"path": "/etc/passwd"}))

    assert all(tool.calls == [] for tool in tools.values())


async def test_a_raising_tool_becomes_an_error(policy_path, roots):
    """An exception inside the tool is an error answer, never a crash."""
    writable, _ = roots
    tools = {
        "file_read": FakeTool("file_read", raises=RuntimeError("boom")),
        "file_write": FakeTool("file_write"),
        "grep": FakeTool("grep"),
        "shell": FakeTool("shell"),
    }
    service = AccessService(policy_path, tools, AuditLog(None))

    response = await service.handle(_request("file_read", {"path": str(writable / "notes.txt")}))

    assert response.status is AccessStatus.ERROR
    assert "boom" in (response.reason or "")


async def test_a_failed_tool_result_becomes_an_error(policy_path, roots):
    """`success=False` is `status=error`, with a fallback reason when none is given."""
    writable, _ = roots
    tools = {
        "file_read": FakeTool("file_read", success=False),
        "file_write": FakeTool("file_write"),
        "grep": FakeTool("grep"),
        "shell": FakeTool("shell"),
    }
    service = AccessService(policy_path, tools, AuditLog(None))

    response = await service.handle(_request("file_read", {"path": str(writable / "notes.txt")}))

    assert response.status is AccessStatus.ERROR
    assert response.reason == "the tool failed"


async def test_an_unknown_tool_or_non_dict_args_raises_value_error(service):
    """The route turns these into 422; `handle` refuses rather than guessing."""
    with pytest.raises(ValueError):
        await service.handle(_request("web_search", {"query": "x"}))

    with pytest.raises(ValueError):
        await service.handle(
            AccessRequest(
                session_id="s",
                tool="file_read",
                call_id="c",
                args=["path"],  # type: ignore[arg-type]
            )
        )


async def test_every_decision_lands_in_the_audit_trail(tmp_path, policy_path, tools, roots):
    """L9: allowed, denied, consent-required and consented each write their line."""
    writable, _ = roots
    audit_path = tmp_path / "audit.jsonl"
    service = AccessService(policy_path, tools, AuditLog(audit_path))

    await service.handle(_request("file_read", {"path": str(writable / "notes.txt")}))
    await service.handle(_request("file_read", {"path": "/etc/passwd"}))
    await service.handle(_request("shell", {"command": "curl a"}, call_id="call_a"))
    await service.handle(
        _request(
            "shell",
            {"command": "curl a"},
            call_id="call_b",
            consent=ConsentGrant(scope=ConsentScope.CALL, call_id="call_b"),
        )
    )

    lines = [json.loads(line) for line in audit_path.read_text().splitlines()]

    assert [line["decision"] for line in lines] == [
        "allowed-by-policy",
        "denied",
        "consent-required",
        "consented",
    ]
    assert lines[0]["target"] == str((writable / "notes.txt").resolve())
    assert lines[2]["target"] == "curl a"
    assert lines[3]["target"] == "curl a"
