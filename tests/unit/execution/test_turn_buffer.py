"""Unit tests for the per-session turn buffer and the wire-frame encoder.

The seam is ``cortex.execution.turns``: the buffer that makes a cut turn
resumable, its lazy TTL and frame cap, and the ``LoopEvent`` -> wire mapping
the chat route used to inline. Times come from an injected clock so expiry is
deterministic; no loop or database is touched.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from cortex.execution.turns import (
    MAX_FRAMES,
    TURN_TTL,
    NoResumableTurn,
    TurnBuffer,
    WireFrame,
    encode_frame,
)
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

START = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)


class MutableClock:
    """A clock the tests advance by hand."""

    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


def _turn_frames(buffer: TurnBuffer, session_id: UUID, turn_id: str) -> list[int]:
    return [frame.seq for frame in buffer.replay(session_id, turn_id, 0)]


def test_bounds_constants_are_pinned():
    """The operator bounds are the pinned design constants."""
    assert MAX_FRAMES == 2000
    assert TURN_TTL == timedelta(minutes=10)


def test_encode_frame_maps_every_shipped_event_to_its_wire_name_and_payload():
    """Every shipped LoopEvent keeps its wire name and payload fields."""
    session_id = uuid4()
    cases: list[tuple[LoopEvent, tuple[str, dict[str, Any]]]] = [
        (
            ThinkingEvent(session_id, message="why"),
            ("thinking", {"message": "why"}),
        ),
        (
            TextDeltaEvent(session_id, delta="hi"),
            ("text", {"delta": "hi"}),
        ),
        (
            ToolStartEvent(session_id, tool_name="shell", tool_call_id="call_1"),
            ("tool_start", {"tool_name": "shell", "tool_call_id": "call_1"}),
        ),
        (
            ToolResultEvent(
                session_id,
                tool_name="shell",
                tool_call_id="call_1",
                success=True,
                output="ok",
                error=None,
                execution_time_ms=1.5,
            ),
            (
                "tool_done",
                {
                    "tool_name": "shell",
                    "tool_call_id": "call_1",
                    "success": True,
                    "output": "ok",
                    "error": None,
                    "execution_time_ms": 1.5,
                },
            ),
        ),
        (
            AskUserEvent(session_id, question="Which?", options=["a", "b"]),
            ("ask_user", {"question": "Which?", "options": ["a", "b"]}),
        ),
        (
            ConsentRequestedEvent(
                session_id,
                tool_name="shell",
                tool_call_id="call_1",
                question="Approve?",
                options=["approve", "deny"],
            ),
            (
                "consent_requested",
                {
                    "tool_name": "shell",
                    "tool_call_id": "call_1",
                    "question": "Approve?",
                    "options": ["approve", "deny"],
                },
            ),
        ),
        (
            ResponseDoneEvent(
                session_id,
                message="done",
                tools_used=["shell"],
                iterations=2,
            ),
            (
                "done",
                {"final_message": "done", "tool_calls": ["shell"], "iterations": 2},
            ),
        ),
        (
            ErrorEvent(session_id, error="boom", code="max_iterations"),
            ("error", {"error": "boom", "code": "max_iterations"}),
        ),
    ]

    for event, expected in cases:
        assert encode_frame(event) == expected


def test_encode_frame_returns_none_for_an_unknown_event():
    """An unknown LoopEvent subclass is skipped, never written on the wire."""

    class UnknownEvent(LoopEvent):
        event_type = "unknown"

    assert encode_frame(UnknownEvent(uuid4())) is None


def test_open_stores_turn_frame_at_seq_one_and_replay_returns_it():
    """A new turn opens at seq 1 with the turn frame naming both ids."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()

    turn_id = buffer.open(session_id, "hello")

    assert buffer.replay(session_id, turn_id, 0) == [
        WireFrame(
            seq=1,
            event="turn",
            data={"turn_id": turn_id, "session_id": str(session_id)},
        )
    ]


def test_new_turn_supersedes_older_buffer():
    """One session has one buffer: a new turn replaces the old one (N-6)."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()

    first = buffer.open(session_id, "first")
    assert buffer.append(first, "text", {"delta": "old"}) is not None
    second = buffer.open(session_id, "second")

    assert second != first
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, first, 0)
    assert [frame.event for frame in buffer.replay(session_id, second, 0)] == ["turn"]
    # The superseded buffer stops storing frames, never the new turn's buffer.
    assert buffer.append(first, "text", {"delta": "too late"}) is None


def test_frame_cap_and_ttl_expire_lazily():
    """The buffer is bounded in frames and time, checked only on access (N-7)."""
    # Frame cap: stored up to max_frames (seq 1 is the turn frame), then a
    # refused frame makes the turn not resumable.
    clock = MutableClock()
    capped_buffer = TurnBuffer(max_frames=3, ttl=TURN_TTL, clock=clock)
    session_id = uuid4()
    turn_id = capped_buffer.open(session_id, "cap")
    assert capped_buffer.append(turn_id, "text", {"delta": "1"}) is not None
    assert capped_buffer.append(turn_id, "text", {"delta": "2"}) is not None
    assert _turn_frames(capped_buffer, session_id, turn_id) == [1, 2, 3]
    assert capped_buffer.append(turn_id, "text", {"delta": "3"}) is None
    with pytest.raises(NoResumableTurn):
        capped_buffer.replay(session_id, turn_id, 0)

    # TTL runs from terminal_at when the turn completed.
    ttl_clock = MutableClock()
    ttl_buffer = TurnBuffer(ttl=TURN_TTL, clock=ttl_clock)
    ttl_session = uuid4()
    ttl_turn = ttl_buffer.open(ttl_session, "ttl")
    ttl_buffer.append(
        ttl_turn,
        "done",
        {"final_message": "ok", "tool_calls": [], "iterations": 1},
    )
    ttl_buffer.complete(ttl_turn)
    ttl_clock.advance(TURN_TTL - timedelta(seconds=1))
    assert _turn_frames(ttl_buffer, ttl_session, ttl_turn) == [1, 2]
    ttl_clock.advance(timedelta(seconds=1))
    with pytest.raises(NoResumableTurn):
        ttl_buffer.replay(ttl_session, ttl_turn, 0)

    # TTL runs from the last frame for a turn that never became terminal.
    stuck_clock = MutableClock()
    stuck_buffer = TurnBuffer(ttl=TURN_TTL, clock=stuck_clock)
    stuck_session = uuid4()
    stuck_turn = stuck_buffer.open(stuck_session, "stuck")
    stuck_clock.advance(TURN_TTL)
    with pytest.raises(NoResumableTurn):
        stuck_buffer.replay(stuck_session, stuck_turn, 0)


def test_replay_cursor_rules_and_no_resumable_turn():
    """Replay returns seq > after and raises for every non-resumable case."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")
    buffer.append(turn_id, "thinking", {"message": "t"})
    buffer.append(turn_id, "text", {"delta": "x"})

    assert [frame.seq for frame in buffer.replay(session_id, turn_id, 0)] == [1, 2, 3]
    assert [frame.seq for frame in buffer.replay(session_id, turn_id, 1)] == [2, 3]
    # A running turn that the reader is caught up with has nothing to replay yet.
    assert buffer.replay(session_id, turn_id, 3) == []
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, turn_id, 4)
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, "wrong-turn", 0)
    with pytest.raises(NoResumableTurn):
        buffer.replay(uuid4(), turn_id, 0)

    buffer.complete(turn_id)
    # At the last frame of a finished turn there is nothing left to resume.
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, turn_id, 3)


def test_complete_is_idempotent_and_unknown_turn_is_a_noop():
    """Completing twice (or an unknown turn) never fails."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")

    buffer.complete(turn_id)
    buffer.complete(turn_id)
    buffer.complete("missing-turn")

    assert buffer.is_complete(turn_id) is True
    assert [frame.seq for frame in buffer.replay(session_id, turn_id, 0)] == [1]


async def test_follow_replays_after_cursor_then_yields_live_frames_and_ends_on_terminal():
    """Follow yields seq > after first, then live frames, ending on done."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")
    buffer.append(turn_id, "thinking", {"message": "think"})
    buffer.append(turn_id, "text", {"delta": "one"})

    seen: list[WireFrame] = []

    async def consume() -> None:
        async for frame in buffer.follow(session_id, turn_id, 2):
            seen.append(frame)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    assert [(frame.seq, frame.event) for frame in seen] == [(3, "text")]

    buffer.append(turn_id, "text", {"delta": "two"})
    buffer.append(
        turn_id,
        "done",
        {"final_message": "one two", "tool_calls": [], "iterations": 1},
    )
    buffer.complete(turn_id)
    await asyncio.wait_for(consumer, timeout=1)

    assert [(frame.seq, frame.event) for frame in seen] == [
        (3, "text"),
        (4, "text"),
        (5, "done"),
    ]


async def test_follow_drains_frames_queued_while_suspended_during_replay():
    """Live frames queued during replay are not dropped when the turn ends (N-3)."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")
    buffer.append(turn_id, "thinking", {"message": "think"})  # seq 2
    buffer.append(turn_id, "text", {"delta": "one"})  # seq 3

    follower = buffer.follow(session_id, turn_id, 1)  # replays seq 2, 3

    first = await follower.__anext__()
    assert (first.seq, first.event) == (2, "thinking")

    # The consumer is suspended between replay yields. Append a live frame and
    # complete the turn, so seq 4 and the terminal sentinel are queued for the
    # already-registered follower before the replay loop finishes.
    buffer.append(turn_id, "text", {"delta": "two"})  # seq 4
    buffer.append(
        turn_id,
        "done",
        {"final_message": "one two", "tool_calls": [], "iterations": 1},
    )  # seq 5
    buffer.complete(turn_id)

    rest = [frame async for frame in follower]
    assert [(frame.seq, frame.event) for frame in rest] == [
        (3, "text"),
        (4, "text"),
        (5, "done"),
    ]


async def test_follow_replays_a_completed_turn_and_ends_without_waiting():
    """A finished turn replays its suffix and ends right after the terminal frame."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")
    buffer.append(
        turn_id,
        "done",
        {"final_message": "ok", "tool_calls": [], "iterations": 1},
    )
    buffer.complete(turn_id)

    frames = [frame async for frame in buffer.follow(session_id, turn_id, 1)]

    assert [frame.seq for frame in frames] == [2]


async def test_follow_raises_no_resumable_turn_after_supersession():
    """Following a superseded turn raises; the new buffer is resumable."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    old = buffer.open(session_id, "old")
    new = buffer.open(session_id, "new")
    buffer.append(
        new,
        "done",
        {"final_message": "ok", "tool_calls": [], "iterations": 1},
    )
    buffer.complete(new)

    with pytest.raises(NoResumableTurn):
        [frame async for frame in buffer.follow(session_id, old, 0)]
    assert [frame.seq for frame in [f async for f in buffer.follow(session_id, new, 0)]] == [
        1,
        2,
    ]


async def test_superseded_turn_followers_keep_receiving_their_frames():
    """Attached readers of a superseded turn still get its live frames."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    old = buffer.open(session_id, "old")

    seen: list[WireFrame] = []

    async def consume() -> None:
        async for frame in buffer.follow(session_id, old, 0):
            seen.append(frame)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    assert [frame.seq for frame in seen] == [1]

    new = buffer.open(session_id, "new")
    assert new != old
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, old, 0)
    assert buffer.append(old, "text", {"delta": "still here"}) is None
    buffer.append(
        old,
        "done",
        {"final_message": "still here", "tool_calls": [], "iterations": 0},
    )
    buffer.complete(old)
    await asyncio.wait_for(consumer, timeout=1)

    assert [(frame.seq, frame.event) for frame in seen] == [
        (1, "turn"),
        (2, "text"),
        (3, "done"),
    ]


async def test_capped_turn_followers_still_receive_live_frames():
    """A capped buffer stops storing frames but not serving attached readers."""
    buffer = TurnBuffer(max_frames=2, clock=MutableClock())
    session_id = uuid4()
    turn_id = buffer.open(session_id, "cap")  # seq 1 is already stored
    assert buffer.append(turn_id, "text", {"delta": "stored"}) is not None  # seq 2

    seen: list[WireFrame] = []

    async def consume() -> None:
        async for frame in buffer.follow(session_id, turn_id, 0):
            seen.append(frame)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    assert [frame.seq for frame in seen] == [1, 2]

    assert buffer.append(turn_id, "text", {"delta": "not stored"}) is None  # seq 3
    assert (
        buffer.append(
            turn_id,
            "done",
            {"final_message": "not stored", "tool_calls": [], "iterations": 0},
        )
        is None
    )  # seq 4
    buffer.complete(turn_id)
    await asyncio.wait_for(consumer, timeout=1)

    assert [frame.seq for frame in seen] == [1, 2, 3, 4]
    assert seen[-1].event == "done"
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, turn_id, 0)


async def test_append_after_ttl_returns_none_but_followers_get_the_live_frame():
    """A running turn silent past TURN_TTL stores no frame; live readers still flow (N-7)."""
    clock = MutableClock()
    buffer = TurnBuffer(ttl=TURN_TTL, clock=clock)
    session_id = uuid4()
    turn_id = buffer.open(session_id, "stuck")
    assert buffer.append(turn_id, "text", {"delta": "before"}) is not None

    seen: list[WireFrame] = []

    async def consume() -> None:
        async for frame in buffer.follow(session_id, turn_id, 1):
            seen.append(frame)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    assert [(frame.seq, frame.event) for frame in seen] == [(2, "text")]

    clock.advance(TURN_TTL)
    # Expiry is measured before last_frame_at is refreshed: the frame is not
    # stored, but an already-attached reader still receives it live.
    assert buffer.append(turn_id, "text", {"delta": "too late"}) is None
    buffer.complete(turn_id)
    await asyncio.wait_for(consumer, timeout=1)

    assert [(frame.seq, frame.event) for frame in seen] == [
        (2, "text"),
        (3, "text"),
    ]
    with pytest.raises(NoResumableTurn):
        buffer.replay(session_id, turn_id, 0)


async def test_follow_validates_and_attaches_before_first_frame():
    """A turn superseded after follow's call-time validation never raises in-stream."""
    buffer = TurnBuffer(clock=MutableClock())
    session_id = uuid4()
    old = buffer.open(session_id, "old")
    buffer.append(old, "text", {"delta": "one"})  # seq 2

    follower = buffer.follow(session_id, old, 1)

    new = buffer.open(session_id, "new")  # supersedes before the first frame
    assert new != old

    seen: list[WireFrame] = []

    async def consume() -> None:
        async for frame in follower:
            seen.append(frame)

    consumer = asyncio.create_task(consume())
    await asyncio.sleep(0)
    assert [(frame.seq, frame.event) for frame in seen] == [(2, "text")]

    assert buffer.append(old, "text", {"delta": "late"}) is None  # seq 3, live only
    assert (
        buffer.append(
            old,
            "done",
            {"final_message": "one late", "tool_calls": [], "iterations": 1},
        )
        is None
    )  # seq 4, live only
    buffer.complete(old)
    await asyncio.wait_for(consumer, timeout=1)

    assert [(frame.seq, frame.event) for frame in seen] == [
        (2, "text"),
        (3, "text"),
        (4, "done"),
    ]
    # A new follow for the superseded turn is refused at call time.
    with pytest.raises(NoResumableTurn):
        buffer.follow(session_id, old, 0)
