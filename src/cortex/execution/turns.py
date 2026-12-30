"""Per-session turn buffer and wire-frame mapping for stream resume (ADR-0035).

A chat turn runs detached from its HTTP response. Its clear-text wire frames
are appended here, numbered monotonically from seq 1, so a reconnecting client
can replay ``seq > after`` and then continue live until the terminal frame.
The buffer is process memory only — never a database write and never the
``loop_events`` trace store (opt-in, pseudonymized, retention-deleted).

Bounds: one turn per session (a new turn supersedes the old buffer), at most
``MAX_FRAMES`` stored frames, and a lazy ``TURN_TTL`` measured from the
terminal frame when complete, else from the last frame. Expiry is checked on
access; there is no background sweeper. A capped, expired or superseded buffer
is not resumable, while already-attached followers still receive live frames.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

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

MAX_FRAMES = 2000
TURN_TTL = timedelta(minutes=10)


def _utcnow() -> datetime:
    """Wall-clock default; tests inject a deterministic clock."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class WireFrame:
    """One SSE frame of a turn: its per-turn seq, wire event name and payload."""

    seq: int
    event: str
    data: dict[str, Any]


@dataclass(frozen=True)
class TurnStream:
    """A turn id and the iterator over its frames (replayed then live)."""

    turn_id: str
    frames: AsyncIterator[WireFrame]
    session_id: UUID | None = None
    conversation_id: UUID | None = None
    thread_id: UUID | None = None
    run_id: UUID | None = None


class NoResumableTurn(Exception):  # noqa: N818 - contract name from the design
    """The requested turn is absent, expired, capped, superseded or mismatched."""


def encode_frame(event: LoopEvent) -> tuple[str, dict[str, Any]] | None:
    """Map a LoopEvent to its shipped wire name and payload; None if unknown.

    The names and payload fields are exactly those the chat route used to emit
    inline: the `turn` frame and the `id:` line are the only wire additions.
    """
    match event:
        case ThinkingEvent():
            return "thinking", {"message": event.message}
        case TextDeltaEvent():
            return "text", {"delta": event.delta}
        case ToolStartEvent():
            return "tool_start", {
                "tool_name": event.tool_name,
                "tool_call_id": event.tool_call_id,
            }
        case ToolResultEvent():
            return "tool_done", {
                "tool_name": event.tool_name,
                "tool_call_id": event.tool_call_id,
                "success": event.success,
                "output": event.output,
                "error": event.error,
                "execution_time_ms": event.execution_time_ms,
            }
        case AskUserEvent():
            return "ask_user", {
                "question": event.question,
                "options": event.options,
            }
        case ConsentRequestedEvent():
            return "consent_requested", {
                "tool_name": event.tool_name,
                "tool_call_id": event.tool_call_id,
                "question": event.question,
                "options": event.options,
            }
        case ResponseDoneEvent():
            return "done", {
                "final_message": event.message,
                "tool_calls": event.tools_used,
                "iterations": event.iterations,
            }
        case ErrorEvent():
            return "error", {"error": event.error, "code": event.code}
        case _:
            return None


@dataclass
class _Turn:
    """The mutable state of one buffered turn."""

    session_id: UUID
    turn_id: str
    user_message: str
    frames: list[WireFrame] = field(default_factory=list)
    next_seq: int = 0
    complete: bool = False
    terminal_at: datetime | None = None
    last_frame_at: datetime | None = None
    superseded: bool = False
    capped: bool = False
    expired: bool = False
    followers: set[asyncio.Queue[WireFrame | None]] = field(default_factory=set)


class TurnBuffer:
    """One process-local buffer per session holding that session's latest turn."""

    def __init__(
        self,
        *,
        max_frames: int = MAX_FRAMES,
        ttl: timedelta = TURN_TTL,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._max_frames = max_frames
        self._ttl = ttl
        self._clock = clock
        self._sessions: dict[UUID, _Turn] = {}
        self._by_turn_id: dict[str, _Turn] = {}

    def open(
        self,
        session_id: UUID,
        user_message: str,
        *,
        conversation_id: UUID | None = None,
        thread_id: UUID | None = None,
        run_id: UUID | None = None,
    ) -> str:
        """Open a new turn at seq 1 and supersede the session's previous buffer.

        Legacy turns pass no additive ids, so their opening frame keeps exactly
        ``turn_id`` and ``session_id``. Sessionless turns add the additive
        ``conversation_id``/``thread_id``/``run_id`` fields to that same frame.
        """
        self._purge_expired()
        turn_id = str(uuid4())
        now = self._clock()
        turn = _Turn(
            session_id=session_id,
            turn_id=turn_id,
            user_message=user_message,
            last_frame_at=now,
        )
        turn_data: dict[str, Any] = {
            "turn_id": turn_id,
            "session_id": str(session_id),
        }
        if conversation_id is not None:
            turn_data["conversation_id"] = str(conversation_id)
        if thread_id is not None:
            turn_data["thread_id"] = str(thread_id)
        if run_id is not None:
            turn_data["run_id"] = str(run_id)
        turn.frames.append(
            WireFrame(seq=1, event="turn", data=turn_data)
        )
        turn.next_seq = 1

        previous = self._sessions.get(session_id)
        if previous is not None:
            # The superseded turn's attached readers keep their frames (they
            # hold the _Turn object), but a new resume refers to the latest
            # buffer and answers no_resumable_turn for the old turn_id.
            previous.superseded = True
            if previous.complete:
                self._by_turn_id.pop(previous.turn_id, None)

        self._sessions[session_id] = turn
        self._by_turn_id[turn_id] = turn
        return turn_id

    def append(self, turn_id: str, event: str, data: dict[str, Any]) -> WireFrame | None:
        """Store a frame and wake followers; None when capped, expired or superseded.

        Expiry is measured from the clock before ``last_frame_at`` is refreshed,
        so a running turn silent past the TTL stores nothing (and stays
        unresumable) while attached followers still receive the live frame.
        """
        turn = self._by_turn_id.get(turn_id)
        if turn is None:
            return None
        now = self._clock()
        expired = self._is_expired(turn)
        if expired:
            # Expiry is sticky: a later completion must not revive the buffer.
            turn.expired = True
        turn.next_seq += 1
        frame = WireFrame(seq=turn.next_seq, event=event, data=data)
        if not turn.complete and not turn.superseded and not expired:
            turn.last_frame_at = now
            if len(turn.frames) < self._max_frames:
                turn.frames.append(frame)
                self._broadcast(turn, frame)
                return frame
            turn.capped = True
        self._broadcast(turn, frame)
        return None

    def complete(self, turn_id: str) -> None:
        """Mark the turn terminal (idempotent) and end every attached follower."""
        turn = self._by_turn_id.get(turn_id)
        if turn is None or turn.complete:
            return
        turn.complete = True
        turn.terminal_at = self._clock()
        self._broadcast(turn, None)
        if turn.superseded:
            self._by_turn_id.pop(turn_id, None)

    def session_for_turn(self, turn_id: str) -> UUID | None:
        """Resolve the thread/session id owning ``turn_id``, or None if unknown.

        The lookup is intentionally non-validating: ``follow``/``replay`` still
        decide expired/capped/superseded/past-the-end and raise the same
        ``NoResumableTurn`` as the legacy per-session resume path.
        """
        turn = self._by_turn_id.get(turn_id)
        if turn is None:
            return None
        return turn.session_id

    def is_complete(self, turn_id: str) -> bool:
        """True when the turn is terminal (or unknown, so there is nothing to end)."""
        turn = self._by_turn_id.get(turn_id)
        return turn is None or turn.complete

    def replay(self, session_id: UUID, turn_id: str, after: int) -> list[WireFrame]:
        """The buffered frames with ``seq > after``, or raise ``NoResumableTurn``.

        Raises for an absent buffer, an expired or capped buffer, a superseded
        or wrong turn_id, or a cursor at/past the last buffered frame of a
        finished turn. A running turn the reader is caught up with replays an
        empty list so the caller can attach to the live tail.
        """
        turn = self._sessions.get(session_id)
        if turn is None or turn.turn_id != turn_id or turn.superseded:
            raise NoResumableTurn(
                f"No resumable turn {turn_id} for session {session_id}"
            )
        if self._is_expired(turn):
            self._sessions.pop(session_id, None)
            if turn.complete:
                self._by_turn_id.pop(turn.turn_id, None)
            raise NoResumableTurn(f"Turn {turn_id} expired")
        if turn.capped:
            raise NoResumableTurn(f"Turn {turn_id} reached the frame cap")
        last_seq = turn.frames[-1].seq if turn.frames else 0
        if after > last_seq:
            raise NoResumableTurn(f"Turn {turn_id} has no frame after {after}")
        if after == last_seq:
            if not turn.complete:
                return []
            raise NoResumableTurn(f"Turn {turn_id} is complete before {after}")
        return [frame for frame in turn.frames if frame.seq > after]

    def follow(
        self, session_id: UUID, turn_id: str, after: int
    ) -> AsyncIterator[WireFrame]:
        """Validate and attach synchronously, then replay and stream live frames.

        Validation and follower registration happen at call time, so a
        non-resumable turn raises ``NoResumableTurn`` before the caller starts
        streaming. The returned iterator replays ``seq > after`` and then live
        frames until terminal; a supersession after attachment never raises
        in-stream and the reader keeps receiving the old turn's live frames.
        """
        replayed = self.replay(session_id, turn_id, after)
        # ``replay`` already validated the buffer: present, matching turn_id,
        # not superseded, not expired, not capped.
        turn = self._sessions[session_id]

        # Completion is decided from the state before registering the follower:
        # a turn already terminal replays its suffix (ending with its terminal
        # frame) and ends without waiting on the queue. A turn that completes
        # while the replay is being yielded must still drain what was queued.
        already_complete = turn.complete
        queue: asyncio.Queue[WireFrame | None] = asyncio.Queue()
        if not already_complete:
            # Register before returning the iterator so no live frame appended
            # while the consumer suspends is ever missed.
            turn.followers.add(queue)

        async def _stream() -> AsyncIterator[WireFrame]:
            try:
                for frame in replayed:
                    yield frame
                if already_complete:
                    return
                # Always drain the queue until the terminal sentinel, yielding
                # any frames appended while replay was suspended (no gap across
                # the join). Frames in ``replayed`` were snapshotted before
                # registration, so they are never duplicated here.
                while True:
                    item = await queue.get()
                    if item is None:
                        return
                    yield item
            finally:
                turn.followers.discard(queue)

        return _stream()

    def _is_expired(self, turn: _Turn) -> bool:
        """TTL is measured from terminal_at when complete, else last frame."""
        if turn.expired:
            return True
        reference = turn.terminal_at if turn.complete else turn.last_frame_at
        if reference is None:
            return False
        return self._clock() - reference >= self._ttl

    def _purge_expired(self) -> None:
        """Lazily drop completed buffers past their TTL on a new turn."""
        for session_id, turn in list(self._sessions.items()):
            if turn.complete and self._is_expired(turn):
                self._sessions.pop(session_id, None)
                self._by_turn_id.pop(turn.turn_id, None)

    @staticmethod
    def _broadcast(turn: _Turn, frame: WireFrame | None) -> None:
        """Deliver a frame (or the terminal sentinel None) to every follower."""
        for queue in list(turn.followers):
            queue.put_nowait(frame)
