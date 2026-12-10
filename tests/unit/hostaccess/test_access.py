"""The wire vocabulary: both processes speak it, neither owns it.

The envelope is the whole contract between the container and the host sidecar
(`docs/specs/host-access-sidecar.md` § Endpoint contracts), so a malformed
payload must be a ``ValueError`` — never a partial object the route could
mistake for a valid request.
"""

from __future__ import annotations

import pytest

from cortex.shared.access import (
    ACCESS_TOOLS,
    CONSENT_CONTROL,
    PROTOCOL_VERSION,
    AccessRequest,
    AccessResponse,
    AccessStatus,
    ConsentDecision,
    ConsentGrant,
    ConsentScope,
    parse_consent_reply,
)


def test_the_protocol_constants_are_the_contract():
    """The three literal values are the wire names; renaming one is a break."""
    assert PROTOCOL_VERSION == 1
    assert ACCESS_TOOLS == ("file_read", "file_write", "grep", "shell")
    assert CONSENT_CONTROL == "consent_required"
    assert {status.value for status in AccessStatus} == {
        "ok",
        "denied",
        "consent_required",
        "error",
    }
    assert {scope.value for scope in ConsentScope} == {"call", "session"}
    assert {decision.value for decision in ConsentDecision} == {
        "approve",
        "deny",
        "approve_session",
    }


def test_a_request_round_trips_through_the_wire():
    """`to_dict` is the JSON body; `from_dict` rebuilds the same value."""
    request = AccessRequest(
        session_id="session-1",
        tool="file_read",
        call_id="call_1",
        args={"path": "/tmp/x"},
        consent=ConsentGrant(scope=ConsentScope.SESSION, call_id="call_1"),
    )

    wire = request.to_dict()

    assert wire == {
        "version": 1,
        "session_id": "session-1",
        "tool": "file_read",
        "call_id": "call_1",
        "args": {"path": "/tmp/x"},
        "consent": {"scope": "session", "call_id": "call_1"},
    }
    assert AccessRequest.from_dict(wire) == request


def test_a_request_without_consent_round_trips():
    """`consent` is optional: a plain call carries `null`/None."""
    request = AccessRequest(session_id="s", tool="shell", call_id="c")

    assert request.to_dict()["consent"] is None
    assert request.to_dict()["args"] == {}
    assert AccessRequest.from_dict(request.to_dict()) == request


def test_a_response_round_trips_through_the_wire():
    """The response envelope carries the status and the optional payload."""
    response = AccessResponse(
        status=AccessStatus.OK,
        output="hello",
        reason=None,
        execution_time_ms=12.5,
    )

    wire = response.to_dict()

    assert wire == {
        "status": "ok",
        "output": "hello",
        "reason": None,
        "execution_time_ms": 12.5,
    }
    assert AccessResponse.from_dict(wire) == response


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "nope",
        {"tool": "file_read", "call_id": "c"},
        {"session_id": 7, "tool": "file_read", "call_id": "c"},
        {"session_id": "s", "call_id": "c"},
        {"session_id": "s", "tool": "file_read"},
        {"session_id": "s", "tool": "file_read", "call_id": 3},
        {"session_id": "s", "tool": "file_read", "call_id": "c", "args": ["path"]},
        {"session_id": "s", "tool": "file_read", "call_id": "c", "version": "1"},
        {
            "session_id": "s",
            "tool": "file_read",
            "call_id": "c",
            "consent": {"scope": "forever", "call_id": "c"},
        },
        {"session_id": "s", "tool": "file_read", "call_id": "c", "consent": {"scope": "call"}},
        {"session_id": "s", "tool": "file_read", "call_id": "c", "consent": "yes"},
    ],
)
def test_a_malformed_request_is_refused(payload):
    """Every broken shape fails loudly instead of becoming an empty request."""
    with pytest.raises(ValueError):
        AccessRequest.from_dict(payload)


def test_an_unknown_response_status_is_refused():
    """`status` is one of four wire names; an unknown one is not an answer."""
    with pytest.raises(ValueError):
        AccessResponse.from_dict({"status": "maybe", "output": None, "reason": None})


@pytest.mark.parametrize(
    ("text", "decision"),
    [
        ("approve", ConsentDecision.APPROVE),
        ("  YES ", ConsentDecision.APPROVE),
        ("ok", ConsentDecision.APPROVE),
        ("y", ConsentDecision.APPROVE),
        ("allow", ConsentDecision.APPROVE),
        ("approve_session", ConsentDecision.APPROVE_SESSION),
        ("Approve for this session", ConsentDecision.APPROVE_SESSION),
        ("allow for this session", ConsentDecision.APPROVE_SESSION),
        ("always", ConsentDecision.APPROVE_SESSION),
        ("allOW ALWAYS", ConsentDecision.APPROVE_SESSION),
        ("deny", ConsentDecision.DENY),
        ("No", ConsentDecision.DENY),
        ("n", ConsentDecision.DENY),
        ("reject", ConsentDecision.DENY),
        ("", None),
        ("   ", None),
        ("maybe later", None),
    ],
)
def test_a_consent_reply_is_parsed_case_insensitively(text, decision):
    """The chat answers in prose; the parser is the only vocabulary here."""
    assert parse_consent_reply(text) is decision
