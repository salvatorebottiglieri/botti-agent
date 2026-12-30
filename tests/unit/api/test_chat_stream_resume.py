"""Route-level tests for the resumable turn contract (issue #251, ADR-0035).

The seam is the full HTTP path with the real ``ExecutionModule`` and its real
``TurnBuffer``; only the AgentLoop is scripted. The contract under test is the
buffer and the route: monotonic frame ids opening with a ``turn`` frame, a turn
that outlives its HTTP connection, replay after a cursor then the live tail,
the exact ``no_resumable_turn`` conditions, and that a resume never restarts
the turn or mixes with the trace store.

Starlette's ``TestClient`` buffers a streaming body completely before returning
it, so the tests that need to observe or cut a stream mid-turn drive the same
app through ``client.portal`` with a small raw-ASGI harness below.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

from cortex.agentic.loop import AgentLoop
from cortex.agentic.models import Context, Decision
from cortex.api.auth import get_api_key
from cortex.execution import ExecutionModule, TurnBuffer
from cortex.execution.turns import TURN_TTL
from cortex.goals import InMemoryGoalRepository
from cortex.sessions.models import MessageRole, Session
from cortex.shared.loop_events import (
    AskUserEvent,
    ConsentRequestedEvent,
    ErrorEvent,
    LoopEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from cortex.tools import ToolCall, ToolResult
from cortex.trace.recorder import TraceRecorder
from tests.unit.api.fakes import FakeInteractionService, FakeRuleService, build_client
from tests.unit.trace.fakes import (
    EMAIL_SEED,
    FakePseudonymizer,
    InMemorySessionRepository,
    InMemoryTraceRepository,
)

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}


class MutableClock:
    """A clock the expiry scenario advances by hand."""

    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class ScriptedLoop:
    """AgentLoop.stream_chat stub: yields scripted LoopEvents, optionally gated."""

    def __init__(
        self,
        events: list[LoopEvent],
        *,
        gate: asyncio.Event | None = None,
        gate_before_index: int | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.events = events
        self.gate = gate
        self.gate_before_index = gate_before_index
        self.exc = exc
        self.calls: list[tuple[UUID, str, int | None, bool]] = []

    async def stream_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
        stream: bool = False,
    ):
        self.calls.append((session_id, user_message, max_iterations, stream))
        for index, event in enumerate(self.events):
            if self.gate is not None and index == self.gate_before_index:
                await self.gate.wait()
            yield event
        if self.exc is not None:
            raise self.exc


def parse_sse_frames(body: str) -> list[tuple[int, str, dict[str, Any]]]:
    """Parse SSE blocks into (id, event, data), asserting every line is present."""
    frames: list[tuple[int, str, dict[str, Any]]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        seq: int | None = None
        event: str | None = None
        data: str | None = None
        for line in block.splitlines():
            if line.startswith("id: "):
                seq = int(line.removeprefix("id: "))
            elif line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = line.removeprefix("data: ")
        assert seq is not None, f"SSE frame missing id line: {block!r}"
        assert event is not None, f"SSE frame missing event name: {block!r}"
        assert data is not None, f"SSE frame missing data: {block!r}"
        frames.append((seq, event, json.loads(data)))
    return frames


def _module(
    loop: Any,
    *,
    turn_buffer: TurnBuffer | None = None,
    trace_recorder: TraceRecorder | None = None,
) -> ExecutionModule:
    return ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        trace_recorder=trace_recorder,
        turn_buffer=turn_buffer,
    )


def _client(
    loop: Any,
    session_id: UUID,
    *,
    turn_buffer: TurnBuffer | None = None,
    trace_recorder: TraceRecorder | None = None,
    rule_service: FakeRuleService | None = None,
    trace_enabled: bool = False,
):
    module = _module(loop, turn_buffer=turn_buffer, trace_recorder=trace_recorder)
    return build_client(
        module,
        FakeInteractionService(
            existing_session=Session(id=session_id, trace_enabled=trace_enabled)
        ),
        rule_service=rule_service,
    )


def _resume(client: Any, session_id: UUID, turn_id: str, after: int = 0):
    return client.get(
        "/chat/stream/resume",
        params={"session_id": str(session_id), "turn_id": turn_id, "after": after},
        headers=AUTH_HEADERS,
    )


def _assert_no_resumable(response: Any) -> None:
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["error"] == "no_resumable_turn"
    assert isinstance(detail["detail"], str) and detail["detail"]


async def _asgi_request(
    app: Any,
    method: str,
    path: str,
    *,
    query: str = "",
    json_body: dict[str, Any] | None = None,
    chunks: list[str] | None = None,
    chunk_event: asyncio.Event | None = None,
    disconnect_after_chunks: int | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Drive the ASGI app directly, optionally disconnecting after N chunks.

    ``receive`` blocks until the response completes (or the requested chunk
    count is sent) and then returns ``http.disconnect``, so a streaming
    ``StreamingResponse`` stops its reader at the chosen point while any
    detached turn task keeps running in the same portal loop.
    """
    body = json.dumps(json_body).encode() if json_body is not None else b""
    headers = [(b"host", b"testserver"), (b"authorization", b"Bearer dummy-key")]
    if json_body is not None:
        headers.append((b"content-type", b"application/json"))
        headers.append((b"content-length", str(len(body)).encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": headers,
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    collected = chunks if chunks is not None else []
    status = 0
    response_headers: list[tuple[str, str]] = []
    stop = asyncio.Event()
    request_sent = False

    async def receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await stop.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            response_headers.extend(
                (key.decode(), value.decode())
                for key, value in message.get("headers", [])
            )
        elif message["type"] == "http.response.body":
            raw = message.get("body", b"")
            if raw:
                collected.append(raw.decode())
                if chunk_event is not None:
                    chunk_event.set()
            if not message.get("more_body", False):
                stop.set()
            elif (
                disconnect_after_chunks is not None
                and len(collected) >= disconnect_after_chunks
            ):
                stop.set()

    await app(scope, receive, send)
    return status, response_headers


async def _wait_until(
    condition: Callable[[], bool],
    event: asyncio.Event,
    timeout: float = 2.0,
) -> None:
    """Wait for a chunk-signal event until the condition holds."""
    while not condition():
        event.clear()
        if condition():
            return
        await asyncio.wait_for(event.wait(), timeout=timeout)


def _post(
    client: Any,
    session_id: UUID,
    message: str = "hi",
    *,
    stream: bool = True,
):
    return client.post(
        "/chat/stream",
        json={"message": message, "session_id": str(session_id), "stream": stream},
        headers=AUTH_HEADERS,
    )


def test_frame_ids_are_monotonic_and_open_with_turn():
    """Every frame carries id: seq from 1 with no gap, opening with turn (N-1)."""
    session_id = uuid4()
    loop = ScriptedLoop([
        ThinkingEvent(session_id, message="reasoning"),
        ToolStartEvent(session_id, tool_name="shell", tool_call_id="call_1"),
        ToolResultEvent(
            session_id,
            tool_name="shell",
            tool_call_id="call_1",
            success=True,
            output="ok",
            execution_time_ms=2.0,
        ),
        TextDeltaEvent(session_id, delta="answer"),
        ResponseDoneEvent(
            session_id, message="answer", tools_used=["shell"], iterations=1
        ),
    ])
    with _client(loop, session_id) as client:
        response = _post(client, session_id)

    assert response.status_code == 200
    frames = parse_sse_frames(response.text)
    assert [seq for seq, _event, _data in frames] == [1, 2, 3, 4, 5, 6]
    first_seq, first_event, first_data = frames[0]
    assert (first_seq, first_event) == (1, "turn")
    assert set(first_data) == {"turn_id", "session_id"}
    assert first_data["session_id"] == str(session_id)
    UUID(first_data["turn_id"])  # the server generated a valid uuid
    assert [event for _seq, event, _data in frames[1:]] == [
        "thinking",
        "tool_start",
        "tool_done",
        "text",
        "done",
    ]


def test_disconnect_does_not_stop_the_turn():
    """Closing the response mid-turn leaves the turn running to its terminal (N-2)."""
    session_id = uuid4()
    loop = ScriptedLoop(
        [
            TextDeltaEvent(session_id, delta="survives"),
            ResponseDoneEvent(
                session_id, message="survives", tools_used=[], iterations=1
            ),
        ],
        gate_before_index=0,
    )
    with _client(loop, session_id) as client:

        async def scenario() -> tuple[list[str], list[str]]:
            gate = asyncio.Event()
            loop.gate = gate
            post_chunks: list[str] = []
            await asyncio.wait_for(
                _asgi_request(
                    client.app,
                    "POST",
                    "/chat/stream",
                    json_body={"message": "hi", "session_id": str(session_id)},
                    chunks=post_chunks,
                    disconnect_after_chunks=1,
                ),
                timeout=2.0,
            )
            post_frames = parse_sse_frames("".join(post_chunks))
            assert len(post_frames) == 1
            assert (post_frames[0][0], post_frames[0][1]) == (1, "turn")
            turn_id = post_frames[0][2]["turn_id"]

            # The reader is gone; release the turn and resume from the cursor.
            gate.set()
            resume_chunks: list[str] = []
            await asyncio.wait_for(
                _asgi_request(
                    client.app,
                    "GET",
                    "/chat/stream/resume",
                    query=(
                        f"session_id={session_id}&turn_id={turn_id}&after=1"
                    ),
                    chunks=resume_chunks,
                ),
                timeout=2.0,
            )
            return post_chunks, resume_chunks

        post_chunks, resume_chunks = client.portal.call(scenario)

    assert [frame[:2] for frame in parse_sse_frames("".join(post_chunks))] == [(1, "turn")]
    resume_frames = parse_sse_frames("".join(resume_chunks))
    assert [(seq, event) for seq, event, _data in resume_frames] == [
        (2, "text"),
        (3, "done"),
    ]
    assert resume_frames[0][2] == {"delta": "survives"}
    assert set(resume_frames[1][2]) == {"final_message", "tool_calls", "iterations"}


def test_resume_replays_after_cursor_then_live():
    """Resume yields exactly seq > N, then the live tail through done (N-3)."""
    session_id = uuid4()
    loop = ScriptedLoop(
        [
            ThinkingEvent(session_id, message="reasoning"),
            TextDeltaEvent(session_id, delta="first"),
            ResponseDoneEvent(
                session_id, message="first", tools_used=[], iterations=1
            ),
        ],
        gate_before_index=2,
    )
    with _client(loop, session_id) as client:

        async def scenario() -> tuple[list[str], list[str]]:
            gate = asyncio.Event()
            loop.gate = gate
            post_chunks: list[str] = []
            post_events = asyncio.Event()

            async def run_post() -> None:
                await _asgi_request(
                    client.app,
                    "POST",
                    "/chat/stream",
                    json_body={"message": "hi", "session_id": str(session_id)},
                    chunks=post_chunks,
                    chunk_event=post_events,
                )

            post = asyncio.create_task(run_post())
            await _wait_until(
                lambda: any("event: text" in chunk for chunk in post_chunks),
                post_events,
            )
            frames_so_far = parse_sse_frames("".join(post_chunks))
            assert [seq for seq, _event, _data in frames_so_far] == [1, 2, 3]
            turn_id = frames_so_far[0][2]["turn_id"]

            resume_chunks: list[str] = []
            resume_events = asyncio.Event()

            async def run_resume() -> None:
                await _asgi_request(
                    client.app,
                    "GET",
                    "/chat/stream/resume",
                    query=f"session_id={session_id}&turn_id={turn_id}&after=2",
                    chunks=resume_chunks,
                    chunk_event=resume_events,
                )

            resume = asyncio.create_task(run_resume())
            # Wait for the replayed seq 3 before letting the live tail finish.
            await _wait_until(lambda: len(resume_chunks) >= 1, resume_events)
            assert parse_sse_frames("".join(resume_chunks)) == [
                (3, "text", {"delta": "first"})
            ]

            gate.set()
            await asyncio.wait_for(post, timeout=2.0)
            await asyncio.wait_for(resume, timeout=2.0)
            return post_chunks, resume_chunks

        post_chunks, resume_chunks = client.portal.call(scenario)

    post_frames = parse_sse_frames("".join(post_chunks))
    assert [seq for seq, _event, _data in post_frames] == [1, 2, 3, 4]
    resume_frames = parse_sse_frames("".join(resume_chunks))
    assert [seq for seq, _event, _data in resume_frames] == [3, 4]
    assert [event for _seq, event, _data in resume_frames] == ["text", "done"]
    assert resume_frames[0][2] == {"delta": "first"}
    assert resume_frames[1][2] == {
        "final_message": "first",
        "tool_calls": [],
        "iterations": 1,
    }


def test_no_resumable_turn_is_exact():
    """no_resumable_turn answers every non-resumable case and only those (N-4)."""
    # 1. A known session with no buffer at all (e.g. after a server restart).
    session_id = uuid4()
    with _client(ScriptedLoop([]), session_id) as client:
        absent = _resume(client, session_id, str(uuid4()), 0)
    _assert_no_resumable(absent)

    # 2. Wrong turn_id, cursor at/past the end, while the matching turn is 200.
    session_id = uuid4()
    loop = ScriptedLoop([
        TextDeltaEvent(session_id, delta="an answer"),
        ResponseDoneEvent(
            session_id, message="an answer", tools_used=[], iterations=1
        ),
    ])
    with _client(loop, session_id) as client:
        post = _post(client, session_id)
        frames = parse_sse_frames(post.text)
        turn_id = frames[0][2]["turn_id"]
        last_seq = frames[-1][0]
        assert last_seq == 3
        _assert_no_resumable(_resume(client, session_id, str(uuid4()), 0))
        _assert_no_resumable(_resume(client, session_id, turn_id, last_seq))
        _assert_no_resumable(_resume(client, session_id, turn_id, last_seq + 1))
        matching = _resume(client, session_id, turn_id, 0)
        assert matching.status_code == 200
        assert parse_sse_frames(matching.text) == frames

    # 3. A new turn on the session supersedes the previous buffer.
    session_id = uuid4()
    loop = ScriptedLoop([
        TextDeltaEvent(session_id, delta="superseded"),
        ResponseDoneEvent(
            session_id, message="superseded", tools_used=[], iterations=1
        ),
    ])
    with _client(loop, session_id) as client:
        first_frames = parse_sse_frames(_post(client, session_id, "first").text)
        first_id = first_frames[0][2]["turn_id"]
        second_frames = parse_sse_frames(_post(client, session_id, "second").text)
        second_id = second_frames[0][2]["turn_id"]
        assert second_id != first_id
        _assert_no_resumable(_resume(client, session_id, first_id, 0))
        assert _resume(client, session_id, second_id, 0).status_code == 200

    # 4. A completed turn expires after the TTL from its terminal frame.
    clock = MutableClock()
    buffer = TurnBuffer(clock=clock)
    session_id = uuid4()
    loop = ScriptedLoop([
        ResponseDoneEvent(session_id, message="done", tools_used=[], iterations=1)
    ])
    with _client(loop, session_id, turn_buffer=buffer) as client:
        frames = parse_sse_frames(_post(client, session_id).text)
        turn_id = frames[0][2]["turn_id"]
        clock.advance(TURN_TTL - timedelta(seconds=1))
        assert _resume(client, session_id, turn_id, 0).status_code == 200
        clock.advance(timedelta(seconds=1))
        _assert_no_resumable(_resume(client, session_id, turn_id, 0))


def test_resume_does_not_restart_the_turn():
    """A resume adds no message and re-issues no tool call: the work runs once (N-5)."""
    session_id = uuid4()
    tool_call = ToolCall(id="call_1", name="file_read", arguments={"path": "a.txt"})
    context_builder = MagicMock()
    context_builder.max_messages = 20
    context_builder.build = AsyncMock(return_value=Context(session_id=session_id))
    executor = MagicMock()
    executor.execute_single = AsyncMock(
        return_value=ToolResult(
            tool_call_id="call_1",
            tool_name="file_read",
            success=True,
            output="contents",
            execution_time_ms=1.0,
        )
    )
    reasoner = MagicMock()
    reasoner.reason = AsyncMock(
        side_effect=[
            Decision.execute_tools([tool_call]),
            Decision.respond("the answer"),
        ]
    )
    session_repository = InMemorySessionRepository()
    loop = AgentLoop(
        context_builder=context_builder,
        reasoner=reasoner,
        executor=executor,
        session_repository=session_repository,
        now=lambda: 0.0,
    )
    with _client(loop, session_id) as client:
        post = _post(client, session_id, "read a.txt", stream=False)
        assert post.status_code == 200
        frames = parse_sse_frames(post.text)
        turn_id = frames[0][2]["turn_id"]
        roles_before = [
            message.role
            for message in client.portal.call(
                session_repository.get_messages, session_id, 50
            )
        ]
        assert roles_before == [
            MessageRole.USER,
            MessageRole.ASSISTANT,
            MessageRole.TOOL_RESULT,
            MessageRole.ASSISTANT,
        ]
        assert reasoner.reason.await_count == 2
        assert context_builder.build.await_count == 2
        assert executor.execute_single.await_count == 1

        resumed = _resume(client, session_id, turn_id, 1)
        assert resumed.status_code == 200
        resumed_frames = parse_sse_frames(resumed.text)
        assert resumed_frames == frames[1:]

        roles_after = [
            message.role
            for message in client.portal.call(
                session_repository.get_messages, session_id, 50
            )
        ]
        assert roles_after == roles_before
        assert reasoner.reason.await_count == 2
        assert context_builder.build.await_count == 2
        assert executor.execute_single.await_count == 1


def test_untraced_session_resumes_and_loop_events_stay_empty():
    """The buffer is clear text and never touches loop_events (N-8)."""
    session_id = uuid4()
    loop = ScriptedLoop([
        ThinkingEvent(session_id, message=f"checking {EMAIL_SEED}"),
        TextDeltaEvent(session_id, delta=f"mailing {EMAIL_SEED}"),
        ResponseDoneEvent(
            session_id,
            message=f"mailing {EMAIL_SEED}",
            tools_used=[],
            iterations=1,
        ),
    ])
    trace_repository = InMemoryTraceRepository()
    pseudonymizer = FakePseudonymizer()
    recorder = TraceRecorder(repository=trace_repository, pseudonymizer=pseudonymizer)
    with _client(loop, session_id, trace_recorder=recorder, trace_enabled=False) as client:
        post = _post(client, session_id)
        assert post.status_code == 200
        frames = parse_sse_frames(post.text)
        turn_id = frames[0][2]["turn_id"]
        assert EMAIL_SEED in frames[2][2]["delta"]

        resumed = _resume(client, session_id, turn_id, 1)
        assert resumed.status_code == 200
        resumed_frames = parse_sse_frames(resumed.text)
        assert resumed_frames == frames[1:]
        assert EMAIL_SEED in resumed_frames[0][2]["message"]
        assert EMAIL_SEED in resumed_frames[1][2]["delta"]

        rows = client.portal.call(trace_repository.list_events, session_id)
        assert rows == []
        assert pseudonymizer.calls == []


def test_existing_frames_unchanged():
    """Every frame after turn keeps its shipped name and payload fields (N-9)."""
    session_id = uuid4()
    loop = ScriptedLoop([
        ThinkingEvent(session_id, message="Let me reason."),
        TextDeltaEvent(session_id, delta="Hello there!"),
        ToolStartEvent(session_id, tool_name="web_search", tool_call_id="call_1"),
        ToolResultEvent(
            session_id,
            tool_name="web_search",
            tool_call_id="call_1",
            success=True,
            output="results",
            error=None,
            execution_time_ms=12.5,
        ),
        AskUserEvent(
            session_id, question="Which file did you mean?", options=["a.txt", "b.txt"]
        ),
        ConsentRequestedEvent(
            session_id,
            tool_name="shell",
            tool_call_id="call_2",
            question="Approve shell?",
            options=["approve", "approve for this session", "deny"],
        ),
        ResponseDoneEvent(
            session_id, message="Hello there!", tools_used=["web_search"], iterations=2
        ),
    ])
    with _client(loop, session_id) as client:
        response = _post(client, session_id)

    assert response.status_code == 200
    assert response.text.startswith("id: 1\nevent: turn\ndata: {")
    frames = parse_sse_frames(response.text)
    assert [seq for seq, _event, _data in frames] == list(range(1, 9))
    assert [(event, data) for _seq, event, data in frames[1:]] == [
        ("thinking", {"message": "Let me reason."}),
        ("text", {"delta": "Hello there!"}),
        ("tool_start", {"tool_name": "web_search", "tool_call_id": "call_1"}),
        (
            "tool_done",
            {
                "tool_name": "web_search",
                "tool_call_id": "call_1",
                "success": True,
                "output": "results",
                "error": None,
                "execution_time_ms": 12.5,
            },
        ),
        ("ask_user", {"question": "Which file did you mean?", "options": ["a.txt", "b.txt"]}),
        (
            "consent_requested",
            {
                "tool_name": "shell",
                "tool_call_id": "call_2",
                "question": "Approve shell?",
                "options": ["approve", "approve for this session", "deny"],
            },
        ),
        (
            "done",
            {
                "final_message": "Hello there!",
                "tool_calls": ["web_search"],
                "iterations": 2,
            },
        ),
    ]

    # The error frame is unchanged too, and remains terminal.
    error_session = uuid4()
    error_loop = ScriptedLoop([
        ErrorEvent(
            error_session, error="Max iterations exceeded", code="max_iterations"
        ),
        TextDeltaEvent(error_session, delta="must not stream"),
        ResponseDoneEvent(error_session, message="must not stream"),
    ])
    with _client(error_loop, error_session) as client:
        error_response = _post(client, error_session)
    error_frames = parse_sse_frames(error_response.text)
    assert error_frames[0][1] == "turn"
    assert error_frames[1:] == [
        (2, "error", {"error": "Max iterations exceeded", "code": "max_iterations"})
    ]


def test_resume_requires_bearer_auth():
    """GET /chat/stream/resume uses the same bearer auth as the chat routes."""
    session_id = uuid4()
    with _client(ScriptedLoop([]), session_id) as client:
        client.app.dependency_overrides.pop(get_api_key, None)
        response = client.get(
            "/chat/stream/resume",
            params={
                "session_id": str(session_id),
                "turn_id": str(uuid4()),
                "after": 0,
            },
        )
    assert response.status_code == 401
    assert response.json()["detail"]["error"] == "unauthorized"


def test_resume_missing_or_malformed_query_is_422():
    """Missing turn_id/after and malformed ids are validation errors; optional session_id is not."""
    session_id = uuid4()
    base = {"session_id": str(session_id), "turn_id": str(uuid4()), "after": 0}
    with _client(ScriptedLoop([]), session_id) as client:
        assert (
            client.get(
                "/chat/stream/resume",
                params={"turn_id": base["turn_id"]},
                headers=AUTH_HEADERS,
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/chat/stream/resume",
                params={"session_id": base["session_id"], "turn_id": base["turn_id"]},
                headers=AUTH_HEADERS,
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/chat/stream/resume",
                params={**base, "session_id": "not-a-uuid"},
                headers=AUTH_HEADERS,
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/chat/stream/resume",
                params={"session_id": base["session_id"], "after": 0},
                headers=AUTH_HEADERS,
            ).status_code
            == 422
        )
        # session_id is optional (sessionless resume): a valid turn_id/after
        # with no session_id resolves from the turn buffer; an unknown turn is
        # the documented 404 no_resumable_turn rather than a validation error.
        missing_session = client.get(
            "/chat/stream/resume",
            params={"turn_id": base["turn_id"], "after": 0},
            headers=AUTH_HEADERS,
        )
        assert missing_session.status_code == 404
        assert missing_session.json()["detail"]["error"] == "no_resumable_turn"
        assert (
            client.get(
                "/chat/stream/resume",
                params={**base, "after": "not-an-int"},
                headers=AUTH_HEADERS,
            ).status_code
            == 422
        )


def test_sessionless_resume_resolves_turn_id():
    """I5: without session_id, resume resolves the owning thread from turn_id."""
    from cortex.sessions.models import (
        DEFAULT_CONVERSATION_ID,
        Conversation,
        SessionState,
        ThreadKind,
    )
    from cortex.sessions.models import Session as ThreadModel

    thread_id = uuid4()

    class FakeThreads:
        async def get_default_conversation(self):
            return Conversation(id=DEFAULT_CONVERSATION_ID)

        async def list_interactive_threads(self, conversation_id):
            return [
                ThreadModel(
                    id=thread_id,
                    conversation_id=conversation_id,
                    kind=ThreadKind.MAIN,
                    state=SessionState.ACTIVE,
                )
            ]

        async def get_thread_by_id(self, thread_id_arg):
            return None

    class RunContextLoop:
        def __init__(self):
            self.calls = 0

        async def stream_chat(
            self,
            session_id,
            user_message,
            *,
            max_iterations=None,
            stream=False,
            run_context=None,
            debug_sink=None,
        ):
            self.calls += 1
            yield TextDeltaEvent(session_id, delta="answer")
            yield ResponseDoneEvent(
                session_id, message="answer", tools_used=[], iterations=1
            )

    loop = RunContextLoop()
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        thread_repository=FakeThreads(),
    )
    with build_client(module, FakeInteractionService()) as client:
        posted = _post(client, thread_id) if False else client.post(
            "/chat/stream",
            json={"message": "hi"},
            headers=AUTH_HEADERS,
        )
        assert posted.status_code == 200
        post_frames = parse_sse_frames(posted.text)
        turn_id = post_frames[0][2]["turn_id"]
        assert post_frames[0][2]["thread_id"] == str(thread_id)
        assert str(thread_id) in {
            post_frames[0][2].get("session_id"),
            post_frames[0][2].get("thread_id"),
        }

        resumed = client.get(
            "/chat/stream/resume",
            params={"turn_id": turn_id, "after": 1},
            headers=AUTH_HEADERS,
        )
        assert resumed.status_code == 200
        assert parse_sse_frames(resumed.text) == post_frames[1:]
        # Resume neither restarted the turn nor appended a user message.
        assert loop.calls == 1


def test_resume_unknown_session_is_not_found():
    """An unknown session is the existing 404 not_found, before any buffer check."""
    session_id = uuid4()
    module = ExecutionModule(
        agent_loop=ScriptedLoop([]), goal_repository=InMemoryGoalRepository()
    )
    with build_client(module, FakeInteractionService()) as client:
        response = _resume(client, session_id, str(uuid4()), 0)
    assert response.status_code == 404
    assert response.json()["detail"] == {
        "error": "not_found",
        "detail": "Session not found",
    }


def test_resume_after_zero_replays_the_whole_turn():
    """after=0 replays seq 1..N, including the opening turn frame."""
    session_id = uuid4()
    loop = ScriptedLoop([
        ThinkingEvent(session_id, message="reasoning"),
        TextDeltaEvent(session_id, delta="answer"),
        ResponseDoneEvent(
            session_id, message="answer", tools_used=[], iterations=1
        ),
    ])
    with _client(loop, session_id) as client:
        post = _post(client, session_id)
        post_frames = parse_sse_frames(post.text)
        turn_id = post_frames[0][2]["turn_id"]
        resumed = _resume(client, session_id, turn_id, 0)

    assert resumed.status_code == 200
    assert resumed.headers["content-type"].startswith("text/event-stream")
    assert resumed.headers["cache-control"] == "no-cache"
    assert resumed.headers["connection"] == "keep-alive"
    assert resumed.headers["x-accel-buffering"] == "no"
    assert parse_sse_frames(resumed.text) == post_frames
