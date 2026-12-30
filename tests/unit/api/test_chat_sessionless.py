"""Route-level tests for sessionless POST /chat, /chat/stream and resume (#286).

The app is the real FastAPI app; the execution module and interaction service
are fakes so the tests pin the HTTP contract: omitted session_id takes the
sessionless path, additive ids appear while existing frame names/payloads stay
intact, resume resolves the thread from turn_id with no gap/duplicate/replay of
work, and legacy session_id requests keep their old path.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

from cortex.execution import NoResumableTurn, TurnBuffer, TurnStream, encode_frame
from cortex.rules.models import Rule
from cortex.sessions.models import DEFAULT_CONVERSATION_ID, Session
from cortex.shared.loop_events import (
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
)
from tests.unit.api.fakes import FakeInteractionService, FakeRuleService, build_client
from tests.unit.rules.fakes import InMemoryFeedbackQueue

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}


def parse_sse(body: str) -> list[tuple[int, str, dict[str, Any]]]:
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
        assert seq is not None and event is not None and data is not None, block
        frames.append((seq, event, json.loads(data)))
    return frames


class SessionlessFakeExecutionModule:
    """Implements both legacy and sessionless seams; records which was used."""

    def __init__(
        self,
        events: list[Any],
        *,
        conversation_id: UUID = DEFAULT_CONVERSATION_ID,
        thread_id: UUID | None = None,
        run_id: UUID | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.events = events
        self.conversation_id = conversation_id
        self.thread_id = thread_id or uuid4()
        self.run_id = run_id or uuid4()
        self.exc = exc
        self.sessionless_calls: list[dict[str, Any]] = []
        self.legacy_calls: list[dict[str, Any]] = []
        self.resume_calls: list[dict[str, Any]] = []
        self._buffer = TurnBuffer()
        self._tasks: set[asyncio.Task[None]] = set()
        self.turns_started = 0

    async def start_sessionless_turn(
        self,
        *,
        user_message: str,
        conversation_id: UUID | None = None,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Any = None,
    ) -> TurnStream:
        self.sessionless_calls.append(
            {
                "user_message": user_message,
                "conversation_id": conversation_id,
                "max_iterations": max_iterations,
                "stream": stream,
                "trace_enabled": trace_enabled,
            }
        )
        turn_id = self._open(user_message, on_done)
        return TurnStream(
            turn_id=turn_id,
            frames=self._buffer.follow(self.thread_id, turn_id, 0),
            session_id=self.thread_id,
            conversation_id=self.conversation_id,
            thread_id=self.thread_id,
            run_id=self.run_id,
        )

    def start_turn(
        self,
        *,
        session_id: UUID,
        user_message: str,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Any = None,
    ) -> TurnStream:
        self.legacy_calls.append(
            {
                "session_id": session_id,
                "user_message": user_message,
                "max_iterations": max_iterations,
                "stream": stream,
                "trace_enabled": trace_enabled,
            }
        )
        turn_id = self._buffer.open(session_id, user_message)
        task = asyncio.create_task(
            self._run_legacy(turn_id, session_id, on_done)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return TurnStream(
            turn_id=turn_id,
            frames=self._buffer.follow(session_id, turn_id, 0),
        )

    def _open(self, user_message: str, on_done: Any) -> str:
        self.turns_started += 1
        turn_id = self._buffer.open(
            self.thread_id,
            user_message,
            conversation_id=self.conversation_id,
            thread_id=self.thread_id,
            run_id=self.run_id,
        )
        task = asyncio.create_task(
            self._run_sessionless(turn_id, on_done)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return turn_id

    async def _run_sessionless(self, turn_id: str, on_done: Any) -> None:
        if self.exc is not None:
            self._buffer.append(
                turn_id, "error", {"error": str(self.exc), "code": None}
            )
            self._buffer.complete(turn_id)
            return
        for event in self.events:
            encoded = encode_frame(event)
            if encoded is None:
                continue
            name, data = encoded
            if isinstance(event, ResponseDoneEvent) and on_done is not None:
                await on_done(event)
            self._buffer.append(turn_id, name, data)
            if isinstance(event, (ResponseDoneEvent,)):
                self._buffer.complete(turn_id)
                return
        self._buffer.complete(turn_id)

    async def _run_legacy(self, turn_id: str, session_id: UUID, on_done: Any) -> None:
        for event in self.events:
            encoded = encode_frame(event)
            if encoded is None:
                continue
            name, data = encoded
            if isinstance(event, ResponseDoneEvent) and on_done is not None:
                await on_done(event)
            self._buffer.append(turn_id, name, data)
            if isinstance(event, (ResponseDoneEvent,)):
                self._buffer.complete(turn_id)
                return
        self._buffer.complete(turn_id)

    def resume_turn(
        self,
        session_id: UUID | None = None,
        turn_id: str = "",
        after: int = 0,
    ) -> TurnStream:
        self.resume_calls.append(
            {"session_id": session_id, "turn_id": turn_id, "after": after}
        )
        if session_id is None:
            session_id = self._buffer.session_for_turn(turn_id)
            if session_id is None:
                raise NoResumableTurn(f"No resumable turn {turn_id}")
        return TurnStream(
            turn_id=turn_id,
            frames=self._buffer.follow(session_id, turn_id, after),
            session_id=session_id,
        )


def _stream_events(thread_id: UUID) -> list[Any]:
    return [
        ThinkingEvent(thread_id, message="thinking"),
        TextDeltaEvent(thread_id, delta="hello"),
        ResponseDoneEvent(
            thread_id,
            message="hello",
            tools_used=["tool_a"],
            iterations=2,
        ),
    ]


def test_post_chat_stream_without_session_id_emits_additive_turn_frame():
    thread_id = uuid4()
    run_id = uuid4()
    fake_exec = SessionlessFakeExecutionModule(
        _stream_events(thread_id), thread_id=thread_id, run_id=run_id
    )
    queue = InMemoryFeedbackQueue()
    client = build_client(
        fake_exec,
        FakeInteractionService(),
        rule_service=FakeRuleService([Rule(condition="c", action="a")]),
        feedback_queue=queue,
    )

    response = client.post(
        "/chat/stream",
        json={"message": "hi"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200, response.text
    frames = parse_sse(response.text)
    assert [seq for seq, _event, _data in frames] == [1, 2, 3, 4]
    first_seq, first_event, first_data = frames[0]
    assert (first_seq, first_event) == (1, "turn")
    assert set(first_data) == {
        "turn_id",
        "session_id",
        "conversation_id",
        "thread_id",
        "run_id",
    }
    assert first_data["session_id"] == str(thread_id)
    assert first_data["thread_id"] == str(thread_id)
    assert first_data["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert first_data["run_id"] == str(run_id)
    UUID(first_data["turn_id"])
    assert [(event, data) for _seq, event, data in frames[1:]] == [
        ("thinking", {"message": "thinking"}),
        ("text", {"delta": "hello"}),
        ("done", {
            "final_message": "hello",
            "tool_calls": ["tool_a"],
            "iterations": 2,
        }),
    ]

    assert len(fake_exec.sessionless_calls) == 1
    call = fake_exec.sessionless_calls[0]
    assert call["user_message"] == "hi"
    assert call["conversation_id"] is None
    assert call["max_iterations"] == 20
    assert call["stream"] is True
    assert fake_exec.legacy_calls == []
    # No legacy session was created.
    assert queue.items and queue.items[0].session_id == thread_id


def test_post_chat_without_session_id_returns_additive_ids_and_message():
    thread_id = uuid4()
    run_id = uuid4()
    fake_exec = SessionlessFakeExecutionModule(
        _stream_events(thread_id), thread_id=thread_id, run_id=run_id
    )
    queue = InMemoryFeedbackQueue()
    client = build_client(
        fake_exec,
        FakeInteractionService(),
        rule_service=FakeRuleService([Rule(condition="c", action="a")]),
        feedback_queue=queue,
    )

    response = client.post(
        "/chat",
        json={"message": "hi", "max_iterations": 7},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session_id"] == str(thread_id)
    assert body["thread_id"] == str(thread_id)
    assert body["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert body["run_id"] == str(run_id)
    assert body["message"] == "hello"
    assert body["iterations"] == 2
    assert body["tools_used"] == ["tool_a"]
    assert len(fake_exec.sessionless_calls) == 1
    assert fake_exec.sessionless_calls[0]["max_iterations"] == 7
    assert fake_exec.sessionless_calls[0]["stream"] is False
    assert fake_exec.legacy_calls == []
    assert queue.items and queue.items[0].session_id == thread_id


def test_sessionless_resume_resolves_turn_id_without_session_id():
    thread_id = uuid4()
    fake_exec = SessionlessFakeExecutionModule(
        _stream_events(thread_id), thread_id=thread_id
    )
    client = build_client(fake_exec, FakeInteractionService())

    posted = client.post(
        "/chat/stream",
        json={"message": "hi"},
        headers=AUTH_HEADERS,
    )
    post_frames = parse_sse(posted.text)
    turn_id = post_frames[0][2]["turn_id"]
    assert fake_exec.turns_started == 1

    resumed = client.get(
        "/chat/stream/resume",
        params={"turn_id": turn_id, "after": 1},
        headers=AUTH_HEADERS,
    )

    assert resumed.status_code == 200, resumed.text
    resumed_frames = parse_sse(resumed.text)
    assert [(seq, event, data) for seq, event, data in resumed_frames] == [
        (seq, event, data) for seq, event, data in post_frames[1:]
    ]
    # Resume added no user message and ran no new turn or tool work.
    assert fake_exec.turns_started == 1
    assert len(fake_exec.sessionless_calls) == 1
    assert fake_exec.resume_calls == [
        {"session_id": None, "turn_id": turn_id, "after": 1}
    ]


def test_sessionless_resume_still_accepts_explicit_session_id():
    thread_id = uuid4()
    fake_exec = SessionlessFakeExecutionModule(
        _stream_events(thread_id), thread_id=thread_id
    )
    client = build_client(
        fake_exec, FakeInteractionService(existing_session=Session(id=thread_id))
    )
    posted = client.post(
        "/chat/stream",
        json={"message": "hi"},
        headers=AUTH_HEADERS,
    )
    turn_id = parse_sse(posted.text)[0][2]["turn_id"]

    resumed = client.get(
        "/chat/stream/resume",
        params={"session_id": str(thread_id), "turn_id": turn_id, "after": 2},
        headers=AUTH_HEADERS,
    )

    assert resumed.status_code == 200, resumed.text
    assert [(seq, event) for seq, event, _data in parse_sse(resumed.text)] == [
        (3, "text"),
        (4, "done"),
    ]


def test_sessionless_resume_unknown_turn_id_is_404_no_resumable():
    fake_exec = SessionlessFakeExecutionModule([])
    client = build_client(fake_exec, FakeInteractionService())

    response = client.get(
        "/chat/stream/resume",
        params={"turn_id": str(uuid4()), "after": 0},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["error"] == "no_resumable_turn"
    assert detail["detail"]


def test_explicit_unknown_session_id_on_resume_is_still_not_found():
    fake_exec = SessionlessFakeExecutionModule([])
    client = build_client(fake_exec, FakeInteractionService())

    response = client.get(
        "/chat/stream/resume",
        params={
            "session_id": str(uuid4()),
            "turn_id": str(uuid4()),
            "after": 0,
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == {
        "error": "not_found",
        "detail": "Session not found",
    }


def test_legacy_session_id_path_is_unchanged_and_never_calls_sessionless():
    session_id = uuid4()
    fake_exec = SessionlessFakeExecutionModule(
        _stream_events(session_id), thread_id=session_id
    )
    client = build_client(
        fake_exec, FakeInteractionService(existing_session=Session(id=session_id))
    )

    response = client.post(
        "/chat/stream",
        json={"message": "hi", "session_id": str(session_id)},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200, response.text
    frames = parse_sse(response.text)
    assert frames[0][2] == {"turn_id": frames[0][2]["turn_id"], "session_id": str(session_id)}
    assert set(frames[0][2]) == {"turn_id", "session_id"}
    assert [(event, data) for _seq, event, data in frames[1:]] == [
        ("thinking", {"message": "thinking"}),
        ("text", {"delta": "hello"}),
        ("done", {
            "final_message": "hello",
            "tool_calls": ["tool_a"],
            "iterations": 2,
        }),
    ]
    assert len(fake_exec.legacy_calls) == 1
    assert fake_exec.sessionless_calls == []
    assert fake_exec.legacy_calls[0]["session_id"] == session_id


def test_post_chat_without_session_id_error_turn_is_500():
    fake_exec = SessionlessFakeExecutionModule([], exc=RuntimeError("boom"))
    client = build_client(fake_exec, FakeInteractionService())

    response = client.post(
        "/chat",
        json={"message": "hi"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 500
    assert response.json()["detail"]["error"] == "internal_error"
