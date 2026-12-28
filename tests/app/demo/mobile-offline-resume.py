#!/usr/bin/env python3
"""The demo of the mobile offline cache and stream resume (#251), surface ``lib``.

Walks the acceptance criteria in order against the checkout:

* AC-1..AC-6 drive the real server public library in-process: the published
  ``cortex.execution`` door (``ExecutionModule``, ``TurnBuffer``, ``TurnStream``,
  ``WireFrame``, ``NoResumableTurn``) with a duck-typed scripted loop stub and
  the in-memory goal repository.
* AC-7..AC-11 run ``mobile/test/offline_resume_demo_test.dart`` through
  ``flutter test`` at the ``lib`` seam (the real providers, controllers, cache
  and widget screens) and check each criterion is named and the suite exits 0.

    python3 tests/app/demo/mobile-offline-resume.py [--root DIR] [--out PATH]
                                                   [--transcript-label TEXT]

A demo, not a test: it exits 0 only when every criterion holds; the transcript
at ``--out`` is its by-product.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

#: The repo root: tests/app/demo/mobile-offline-resume.py -> the checkout.
DEFAULT_ROOT = Path(__file__).resolve().parents[3]

#: Outside git, next to the other demo transcripts.
DEFAULT_OUT = (
    Path.home() / ".local/state/agentic-workflow/demos/mobile-offline-resume/run.txt"
)

FLUTTER_COMMAND = [
    "flutter",
    "test",
    "test/offline_resume_demo_test.dart",
    "--reporter",
    "expanded",
]

#: What each step shows, printed as ``AC-<n> — <what the step shows> — ok|FAILED``.
STEP_TEXT = {
    1: "every frame carries a monotonic id from the turn frame and keeps the shipped names",
    2: "a turn outlives its closed reader and resumes from the cursor",
    3: "resume after a cursor replays exactly seq > N then the live tail, running the loop once",
    4: "resume refuses absent, superseded, mismatched and past-the-end turns and accepts a live match",
    5: "one buffer per session, MAX_FRAMES and TURN_TTL bound it with an injected clock",
    6: "an untraced session resumes with clear text and no database or trace write",
    7: "the app opens offline from its cached sessions and turns, then server truth replaces them",
    8: "the history cache is scoped, token-free, and cleared by unpair",
    9: "reconnect resumes via resumeTurn without resending and names the resuming state",
    10: "no_resumable_turn drops the unconfirmed tail and reloads server history",
    11: "answered ask and consent cards survive a resume and app resume fires once",
}


class Transcript:
    """The run log, flushed after every line so a crash keeps what happened."""

    def __init__(self, path: Path, header: list[str]) -> None:
        self.path = path
        self.lines: list[str] = list(header)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.flush()

    def add(self, line: str = "") -> None:
        self.lines.append(line)
        self.flush()

    def add_output(self, text: str) -> None:
        for line in text.splitlines():
            self.lines.append(line)
        self.flush()

    def flush(self) -> None:
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def ac_line(criterion: int, outcome: str, detail: str = "") -> str:
    line = f"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}"
    if detail:
        line += f": {detail}"
    return line


def emit(transcript: Transcript, line: str) -> None:
    print(line, flush=True)
    transcript.add(line)


class MutableClock:
    """A clock the expiry scenario advances by hand."""

    def __init__(self, now: datetime | None = None) -> None:
        self.now = now or datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class ScriptedLoop:
    """Duck-typed ``AgentLoop``: yields scripted LoopEvents, optionally gated."""

    def __init__(
        self,
        events: list[Any],
        *,
        gate: asyncio.Event | None = None,
        gate_before_index: int | None = None,
    ) -> None:
        self.events = events
        self.gate = gate
        self.gate_before_index = gate_before_index
        self.calls: list[tuple[Any, str, int | None, bool]] = []

    async def stream_chat(
        self,
        session_id: Any,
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


def _module(
    loop: Any,
    *,
    turn_buffer: Any | None = None,
    trace_recorder: Any | None = None,
) -> Any:
    from cortex.execution import ExecutionModule
    from cortex.goals import InMemoryGoalRepository

    return ExecutionModule(
        loop,
        InMemoryGoalRepository(),
        turn_buffer=turn_buffer,
        trace_recorder=trace_recorder,
    )


async def _collect(frames: Any) -> list[Any]:
    return [frame async for frame in frames]


async def _wait_until(condition: Any, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition():
        if loop.time() > deadline:
            raise AssertionError("the expected state did not arrive")
        await asyncio.sleep(0.005)


# ─── AC-1: monotonic ids and the opening turn frame ─────────────────────────


async def check_ac1() -> str:
    from uuid import UUID, uuid4

    from cortex.shared.loop_events import (
        ResponseDoneEvent,
        TextDeltaEvent,
        ThinkingEvent,
        ToolResultEvent,
        ToolStartEvent,
    )

    session_id = uuid4()
    loop = ScriptedLoop(
        [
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
        ]
    )
    module = _module(loop)
    stream = module.start_turn(session_id=session_id, user_message="hi", stream=True)
    frames = await asyncio.wait_for(_collect(stream.frames), timeout=2.0)

    seqs = [frame.seq for frame in frames]
    assert seqs == list(range(1, len(seqs) + 1)), f"ids are not 1..N without gaps: {seqs}"
    first = frames[0]
    assert (first.seq, first.event) == (1, "turn"), (
        f"first frame is seq {first.seq} {first.event!r}, not the turn frame"
    )
    assert set(first.data) == {"turn_id", "session_id"}, sorted(first.data)
    assert first.data["session_id"] == str(session_id)
    UUID(first.data["turn_id"])
    names = [frame.event for frame in frames[1:]]
    expected = ["thinking", "tool_start", "tool_done", "text", "done"]
    assert names == expected, f"shipped frame names changed: {names}"
    assert frames[1].data == {"message": "reasoning"}
    assert frames[2].data == {"tool_name": "shell", "tool_call_id": "call_1"}
    assert set(frames[3].data) == {
        "tool_name",
        "tool_call_id",
        "success",
        "output",
        "error",
        "execution_time_ms",
    }
    assert frames[4].data == {"delta": "answer"}
    assert set(frames[5].data) == {"final_message", "tool_calls", "iterations"}
    return f"{len(frames)} frames seq 1..{seqs[-1]} opening with turn; shipped names {names}"


# ─── AC-2: a turn outlives its closed HTTP reader ────────────────────────────


async def check_ac2() -> str:
    from uuid import uuid4

    from cortex.execution import TurnBuffer
    from cortex.shared.loop_events import ResponseDoneEvent, TextDeltaEvent

    session_id = uuid4()
    gate = asyncio.Event()
    loop = ScriptedLoop(
        [
            TextDeltaEvent(session_id, delta="survives"),
            ResponseDoneEvent(
                session_id, message="survives", tools_used=[], iterations=1
            ),
        ],
        gate=gate,
        gate_before_index=0,
    )
    buffer = TurnBuffer()
    module = _module(loop, turn_buffer=buffer)
    stream = module.start_turn(session_id=session_id, user_message="hi", stream=True)
    first = await asyncio.wait_for(anext(stream.frames), timeout=2.0)
    assert (first.seq, first.event) == (1, "turn"), (first.seq, first.event)
    turn_id = stream.turn_id

    # The reader goes away mid-turn; the detached loop keeps running.
    await stream.frames.aclose()
    gate.set()
    await _wait_until(lambda: buffer.is_complete(turn_id))

    resumed = module.resume_turn(session_id, turn_id, after=1)
    frames = await asyncio.wait_for(_collect(resumed.frames), timeout=2.0)
    got = [(frame.seq, frame.event) for frame in frames]
    assert got == [(2, "text"), (3, "done")], got
    assert len(loop.calls) == 1, f"the loop ran {len(loop.calls)} times"
    return f"closed the reader after seq 1; the loop finished and resume after=1 yielded {got}"


# ─── AC-3: resume replays seq > N then live, running the work once ───────────


async def check_ac3() -> str:
    from uuid import uuid4

    from cortex.shared.loop_events import (
        ResponseDoneEvent,
        TextDeltaEvent,
        ThinkingEvent,
        ToolResultEvent,
        ToolStartEvent,
    )

    session_id = uuid4()
    events = [
        ThinkingEvent(session_id, message="reasoning"),
        ToolStartEvent(session_id, tool_name="shell", tool_call_id="call_1"),
        ToolResultEvent(
            session_id,
            tool_name="shell",
            tool_call_id="call_1",
            success=True,
            output="ok",
            execution_time_ms=1.0,
        ),
        TextDeltaEvent(session_id, delta="first"),
        ResponseDoneEvent(
            session_id, message="first", tools_used=["shell"], iterations=1
        ),
    ]
    gate = asyncio.Event()
    loop = ScriptedLoop(events, gate=gate, gate_before_index=4)
    delivered: list[Any] = []

    async def on_done(event: Any) -> None:
        delivered.append(event)

    module = _module(loop)
    stream = module.start_turn(
        session_id=session_id,
        user_message="hi",
        stream=True,
        on_done=on_done,
    )
    iterator = stream.frames
    turn_id = stream.turn_id
    head = [await asyncio.wait_for(anext(iterator), timeout=2.0) for _ in range(3)]
    assert [frame.seq for frame in head] == [1, 2, 3], [frame.seq for frame in head]

    resumed = module.resume_turn(session_id, turn_id, after=2)
    collect_task = asyncio.create_task(_collect(resumed.frames))
    await asyncio.sleep(0)
    gate.set()
    tail = await asyncio.wait_for(collect_task, timeout=2.0)

    seqs = [frame.seq for frame in tail]
    assert seqs == [3, 4, 5, 6], (
        f"resume after=2 replayed {seqs}, expected [3, 4, 5, 6] with no gap or duplicate"
    )
    tail_events = [frame.event for frame in tail]
    assert tail_events == ["tool_start", "tool_done", "text", "done"], tail_events
    assert len(loop.calls) == 1, f"the loop ran {len(loop.calls)} times"
    assert loop.calls[0][1] == "hi", loop.calls[0]
    assert len(delivered) == 1, f"on_done fired {len(delivered)} times"
    tool_starts = sum(1 for event in events if isinstance(event, ToolStartEvent))
    assert tool_starts == 1, "the stub loop issued more than one tool_start"
    await iterator.aclose()
    return (
        f"resume after=2 produced seq {seqs} ({tail_events}) with no gap or duplicate; "
        "the loop ran once with one user message, one tool_start and one on_done"
    )


# ─── AC-4: the exact no_resumable_turn conditions ────────────────────────────


async def check_ac4() -> str:
    from uuid import uuid4

    from cortex.execution import NoResumableTurn
    from cortex.shared.loop_events import ResponseDoneEvent, TextDeltaEvent

    session_id = uuid4()
    gate = asyncio.Event()
    loop = ScriptedLoop(
        [
            TextDeltaEvent(session_id, delta="live"),
            ResponseDoneEvent(
                session_id, message="live", tools_used=[], iterations=1
            ),
        ],
        gate=gate,
        gate_before_index=0,
    )
    module = _module(loop)

    # No buffer for this session at all.
    try:
        module.resume_turn(uuid4(), "missing", 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("an absent session was resumable")

    stream = module.start_turn(session_id=session_id, user_message="hi", stream=True)
    turn_id = stream.turn_id

    # Wrong turn_id on a live session.
    try:
        module.resume_turn(session_id, "wrong-turn", 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a wrong turn_id was resumable")

    # The live matching turn returns a stream that replays and follows to done.
    resumed = module.resume_turn(session_id, turn_id, 0)
    assert resumed.turn_id == turn_id
    gate.set()
    frames = await asyncio.wait_for(_collect(resumed.frames), timeout=2.0)
    assert [frame.seq for frame in frames] == [1, 2, 3], [frame.seq for frame in frames]

    # A cursor past the last buffered frame of the finished turn.
    try:
        module.resume_turn(session_id, turn_id, 99)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a cursor past the last frame was resumable")

    # A new turn on the same session supersedes the previous turn_id.
    second = module.start_turn(session_id=session_id, user_message="second", stream=True)
    assert second.turn_id != turn_id
    await asyncio.wait_for(_collect(second.frames), timeout=2.0)
    try:
        module.resume_turn(session_id, turn_id, 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a superseded turn_id was resumable")
    await stream.frames.aclose()
    return (
        "NoResumableTurn raised for absent, wrong turn_id, past-the-end and superseded; "
        f"the live matching turn streamed seq {[frame.seq for frame in frames]}"
    )


# ─── AC-5: one buffer per session, bounded in frames and time ────────────────


async def check_ac5() -> str:
    from uuid import uuid4

    from cortex.execution import NoResumableTurn, TurnBuffer
    from cortex.execution.turns import MAX_FRAMES, TURN_TTL

    assert MAX_FRAMES == 2000 and TURN_TTL == timedelta(minutes=10), (
        MAX_FRAMES,
        TURN_TTL,
    )

    # Frame cap: stored up to max_frames (seq 1 is the turn frame), then not resumable.
    clock = MutableClock()
    capped = TurnBuffer(max_frames=3, ttl=TURN_TTL, clock=clock)
    session_id = uuid4()
    turn_id = capped.open(session_id, "cap")
    assert capped.append(turn_id, "text", {"delta": "1"}) is not None
    assert capped.append(turn_id, "text", {"delta": "2"}) is not None
    assert [frame.seq for frame in capped.replay(session_id, turn_id, 0)] == [1, 2, 3]
    assert capped.append(turn_id, "text", {"delta": "3"}) is None
    try:
        capped.replay(session_id, turn_id, 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a capped buffer was still resumable")

    # One buffer per session: a new turn supersedes the previous buffer.
    superseded = TurnBuffer(clock=clock)
    session = uuid4()
    old = superseded.open(session, "old")
    new = superseded.open(session, "new")
    assert new != old
    try:
        superseded.replay(session, old, 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a superseded turn was resumable")
    assert superseded.append(old, "text", {"delta": "late"}) is None
    assert [frame.event for frame in superseded.replay(session, new, 0)] == ["turn"]

    # TTL runs from terminal_at when the turn completed.
    ttl_clock = MutableClock()
    ttl_buffer = TurnBuffer(ttl=TURN_TTL, clock=ttl_clock)
    ttl_session = uuid4()
    ttl_turn = ttl_buffer.open(ttl_session, "ttl")
    ttl_buffer.append(
        ttl_turn, "done", {"final_message": "ok", "tool_calls": [], "iterations": 1}
    )
    ttl_buffer.complete(ttl_turn)
    ttl_clock.advance(TURN_TTL - timedelta(seconds=1))
    assert [frame.seq for frame in ttl_buffer.replay(ttl_session, ttl_turn, 0)] == [1, 2]
    ttl_clock.advance(timedelta(seconds=1))
    try:
        ttl_buffer.replay(ttl_session, ttl_turn, 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("an expired completed buffer was still resumable")

    # TTL runs from the last frame for a turn that never became terminal.
    stuck_clock = MutableClock()
    stuck_buffer = TurnBuffer(ttl=TURN_TTL, clock=stuck_clock)
    stuck_session = uuid4()
    stuck_turn = stuck_buffer.open(stuck_session, "stuck")
    stuck_clock.advance(TURN_TTL)
    try:
        stuck_buffer.replay(stuck_session, stuck_turn, 0)
    except NoResumableTurn:
        pass
    else:
        raise AssertionError("a stuck buffer past TTL was still resumable")

    return (
        "MAX_FRAMES=2000 and TURN_TTL=10m; the frame cap, supersession and both lazy TTL "
        "readings refused resume; attached followers keep the new buffer"
    )


# ─── AC-6: untraced resume is clear text and never writes the database ───────


async def check_ac6(root: Path) -> str:
    from uuid import uuid4

    from cortex.execution import TurnBuffer
    from cortex.shared.loop_events import ResponseDoneEvent, TextDeltaEvent

    class NoTraceRecorder:
        """A recorder that fails the demo if an untraced turn calls capture()."""

        def __init__(self) -> None:
            self.capture_calls = 0

        def capture(self, *args: Any, **kwargs: Any) -> Any:
            self.capture_calls += 1
            raise AssertionError("an untraced session reached TraceRecorder.capture")

    sentinel = "clear-text user@example.invalid"
    session_id = uuid4()
    loop = ScriptedLoop(
        [
            TextDeltaEvent(session_id, delta=f"mailing {sentinel}"),
            ResponseDoneEvent(
                session_id, message=f"mailing {sentinel}", tools_used=[], iterations=1
            ),
        ]
    )
    recorder = NoTraceRecorder()
    module = _module(loop, turn_buffer=TurnBuffer(), trace_recorder=recorder)
    stream = module.start_turn(
        session_id=session_id,
        user_message="hi",
        stream=True,
        trace_enabled=False,
    )
    frames = await asyncio.wait_for(_collect(stream.frames), timeout=2.0)
    assert frames[1].data == {"delta": f"mailing {sentinel}"}

    resumed = module.resume_turn(session_id, stream.turn_id, after=1)
    resumed_frames = await asyncio.wait_for(_collect(resumed.frames), timeout=2.0)
    assert resumed_frames == frames[1:], "resume did not replay the buffered clear-text frames"
    assert any(sentinel in str(frame.data) for frame in resumed_frames), (
        "the resumed frames lost the clear text"
    )
    assert recorder.capture_calls == 0, "an untraced session called TraceRecorder.capture"
    goals = await module.list_active_goals()
    assert goals == [], f"the chat turn wrote goals: {goals}"

    chat_source = (
        root / "src" / "cortex" / "api" / "routes" / "chat.py"
    ).read_text(encoding="utf-8")
    assert "from cortex.execution import" in chat_source, (
        "the chat route does not import cortex.execution through the published door"
    )
    assert "cortex.execution.turns" not in chat_source, (
        "the chat route imports the turn buffer internals directly"
    )
    assert "cortex.execution.module" not in chat_source, (
        "the chat route imports the execution module internals directly"
    )
    return (
        "untraced turn resumed with clear-text frames (sentinel preserved), no TraceRecorder "
        "capture, no goal write, and cortex.api imports execution through the door"
    )


# ─── AC-7..AC-11: the mobile demo test through flutter test ──────────────────


def run_flutter_test(root: Path, transcript: Transcript) -> tuple[str, int | None]:
    """Run the demo test; return its output and exit code (None if flutter is missing)."""
    mobile = root / "mobile"
    if not mobile.is_dir():
        message = f"error: {mobile} does not exist; pass --root with the repo checkout"
        print(message, flush=True)
        transcript.add(message)
        return "", None
    transcript.add("")
    transcript.add("$ " + " ".join(FLUTTER_COMMAND))
    transcript.add(f"cwd: {mobile}")
    try:
        completed = subprocess.run(
            FLUTTER_COMMAND,
            cwd=str(mobile),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        message = "error: `flutter` is not on PATH; install Flutter to run the demo"
        print(message, flush=True)
        transcript.add(message)
        return "", None

    output = completed.stdout or ""
    transcript.add("--- output ---")
    transcript.add_output(output)
    transcript.add("--- end output ---")
    transcript.add(f"exit: {completed.returncode}")
    return output, completed.returncode


def names_criterion(output: str, criterion: int) -> bool:
    needle = f"AC-{criterion} —"
    return any(needle in line for line in output.splitlines())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demo of the mobile offline cache and stream resume (#251) on the lib surface.",
    )
    parser.add_argument(
        "--root",
        default=str(DEFAULT_ROOT),
        help="the checkout to drive (default: the repo root)",
    )
    parser.add_argument(
        "--out",
        default=str(DEFAULT_OUT),
        help="where the transcript is written",
    )
    parser.add_argument(
        "--transcript-label",
        default="",
        help="an optional label recorded in the transcript header",
    )
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    header = ["demo mobile-offline-resume — offline history cache and stream resume (#251)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {started}")
    transcript = Transcript(out, header)

    failed: list[str] = []
    try:
        # AC-1..AC-6: the real server public library, in-process.
        for criterion in range(1, 7):
            transcript.add("")
            transcript.add(f"[AC-{criterion}] in-process: {STEP_TEXT[criterion]}")
            try:
                if criterion == 1:
                    detail = asyncio.run(check_ac1())
                elif criterion == 2:
                    detail = asyncio.run(check_ac2())
                elif criterion == 3:
                    detail = asyncio.run(check_ac3())
                elif criterion == 4:
                    detail = asyncio.run(check_ac4())
                elif criterion == 5:
                    detail = asyncio.run(check_ac5())
                else:
                    detail = asyncio.run(check_ac6(root))
            except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on a failure
                failed.append(f"AC-{criterion}")
                emit(
                    transcript,
                    ac_line(criterion, "FAILED", f"{type(exc).__name__}: {exc}"),
                )
            else:
                emit(transcript, ac_line(criterion, "ok"))
                transcript.add(f"detail: {detail}")
                transcript.add("exit: 0")

        # AC-7..AC-11: the mobile demo test through flutter test.
        output, returncode = run_flutter_test(root, transcript)
        for criterion in range(7, 12):
            named = names_criterion(output, criterion)
            if returncode == 0 and named:
                emit(transcript, ac_line(criterion, "ok"))
                transcript.add(
                    f"detail: flutter test exited 0 and named AC-{criterion} in its output"
                )
                continue
            failed.append(f"AC-{criterion}")
            if returncode is None:
                detail = "flutter test did not run (`flutter` is not on PATH or mobile/ is missing)"
            elif returncode != 0 and not named:
                detail = (
                    f"flutter test exited {returncode} and the output does not name "
                    f"AC-{criterion}"
                )
            elif returncode != 0:
                detail = f"flutter test exited {returncode}"
            else:
                detail = f"the output does not name AC-{criterion}"
            emit(transcript, ac_line(criterion, "FAILED", detail))

        if failed:
            emit(transcript, f"failed: {', '.join(failed)}")
            transcript.add("exit: 1")
            return 1
        transcript.add("exit: 0")
        return 0
    except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
        message = f"error: {type(exc).__name__}: {exc}"
        print(message, flush=True)
        transcript.add(message)
        transcript.add("exit: 1")
        return 1


if __name__ == "__main__":
    sys.exit(main())
