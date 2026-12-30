"""Debug seam isolation and fail-open guarantees (#288, I11).

The clear-text ``debug_events`` seam and the opt-in pseudonymized ``loop_events``
trace store stay separate: neither reads nor writes the other's rows, and a
failing debug recorder logs a warning without changing the SSE frames, message
persistence or tool execution.
"""

from __future__ import annotations

import logging
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from cortex.agentic import AgentLoop, Context, Decision
from cortex.execution import ExecutionModule
from cortex.goals import InMemoryGoalRepository
from cortex.observability import DebugEventType, ObservabilityService
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Message,
    MessageRole,
    Session,
    SessionState,
    ThreadKind,
)
from cortex.shared.loop_events import (
    ResponseDoneEvent,
    TextDeltaEvent,
)
from cortex.tools.interfaces import ToolCall, ToolResult
from cortex.trace.recorder import TraceRecorder
from tests.unit.trace.fakes import FakePseudonymizer, InMemoryTraceRepository

ROOT = Path(__file__).resolve().parents[3]


class ScriptedLoop:
    def __init__(self, events: list) -> None:
        self.events = events
        self.calls: list[dict] = []

    async def stream_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
        stream: bool = False,
        run_context=None,
        debug_sink=None,
    ):
        self.calls.append({"session_id": session_id, "run_context": run_context})
        for event in self.events:
            yield event


class FakeThreadRepository:
    def __init__(self, main: Session) -> None:
        self.threads = {main.id: main}

    async def get_default_conversation(self):
        from cortex.sessions.models import Conversation

        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def list_interactive_threads(self, conversation_id):
        return list(self.threads.values())

    async def list_threads(self, conversation_id):
        return list(self.threads.values())

    async def get_thread_by_id(self, thread_id):
        return self.threads.get(thread_id)

    async def create_thread(self, conversation_id, *, kind, title="", **kwargs):
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
        )
        self.threads[thread.id] = thread
        return thread


class RecordingRunRepository:
    """In-memory run/event repository recording every call."""

    def __init__(self) -> None:
        from cortex.observability import Run

        self.runs: dict[UUID, Run] = {}
        self.events: list = []
        self.calls: list[tuple] = []
        self.fail_events: Exception | None = None

    async def insert_run(self, run):
        self.calls.append(("insert_run", run))
        self.runs[run.id] = run
        return run

    async def finish_run_record(self, run_id, **fields):
        self.calls.append(("finish_run_record", run_id, fields))
        run = self.runs.get(run_id)
        if run is None:
            return None
        updated = run.model_copy(update=fields)
        self.runs[run_id] = updated
        return updated

    async def get_run(self, run_id):
        return self.runs.get(run_id)

    async def list_runs(self, thread_id=None, *, conversation_id=None, limit=50):
        return []

    async def insert_debug_event(self, run_id, seq, event_type, payload):
        from datetime import UTC, datetime

        from cortex.observability import DebugEvent

        self.calls.append(("insert_debug_event", run_id, seq, event_type))
        if self.fail_events is not None:
            raise self.fail_events
        run = self.runs[run_id]
        event = DebugEvent(
            id=len(self.events) + 1,
            run_id=run_id,
            conversation_id=run.conversation_id,
            thread_id=run.thread_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
            created_at=datetime.now(UTC),
        )
        self.events.append(event)
        return event

    async def list_debug_events(self, run_id, after_seq=0, limit=500):
        return [e for e in self.events if e.run_id == run_id and e.seq > after_seq][:limit]


def _main_thread() -> Session:
    return Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
    )


@pytest.mark.asyncio
async def test_debug_and_trace_stay_separate():
    """I11: sessionless debug capture never touches loop_events, and traced runs write no debug rows."""
    for relative in ("observability", "trace"):
        package = ROOT / "src" / "cortex" / relative
        source = "\n".join(path.read_text(encoding="utf-8") for path in package.glob("*.py"))
        if relative == "observability":
            assert "INTO loop_events" not in source
            assert "FROM loop_events" not in source
            assert "from cortex.trace" not in source
            assert "import cortex.trace" not in source
            assert "TraceRecorder" not in source
        else:
            assert "INTO debug_events" not in source
            assert "FROM debug_events" not in source
            assert "from cortex.observability" not in source
            assert "import cortex.observability" not in source

    main = _main_thread()
    threads = FakeThreadRepository(main)
    debug_repo = RecordingRunRepository()
    trace_repo = InMemoryTraceRepository()
    pseudonymizer = FakePseudonymizer()
    events = [
        TextDeltaEvent(main.id, delta="hello"),
        ResponseDoneEvent(main.id, message="hello", tools_used=[], iterations=1),
    ]
    loop = ScriptedLoop(events)
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=ObservabilityService(repository=debug_repo),
        thread_repository=threads,
        trace_recorder=TraceRecorder(repository=trace_repo, pseudonymizer=pseudonymizer),
    )

    stream = await module.start_sessionless_turn(user_message="hello", trace_enabled=False)
    frames = [frame async for frame in stream.frames]
    assert frames[-1].event == "done"

    debug_events = list(debug_repo.events)
    assert debug_events, "the sessionless run recorded no debug events"
    assert {e.event_type for e in debug_events} <= {t.value for t in DebugEventType}
    assert trace_repo.rows == [], "debug capture wrote loop_events"
    assert pseudonymizer.calls == [], "debug capture invoked the PII sidecar"

    # A traced legacy turn writes loop_events and no debug_events rows.
    debug_count_before = len(debug_repo.events)
    session_id = uuid4()
    legacy_events = [
        TextDeltaEvent(session_id, delta="traced"),
        ResponseDoneEvent(session_id, message="traced", tools_used=[], iterations=1),
    ]
    module._agent_loop = ScriptedLoop(legacy_events)
    legacy = module.start_turn(session_id=session_id, user_message="hi", trace_enabled=True)
    legacy_frames = [frame async for frame in legacy.frames]
    assert legacy_frames[-1].event == "done"
    assert await trace_repo.list_events(session_id)
    assert len(debug_repo.events) == debug_count_before


@pytest.mark.asyncio
async def test_debug_recorder_failure_is_fail_open(caplog):
    """A raising DebugSink logs a warning and leaves frames, messages and tools intact."""
    session_id = uuid4()
    call = ToolCall(id="call_1", name="search", arguments={"q": "x"})
    messages: list[Message] = []

    class Repo:
        async def get_messages(self, sid, limit=50, before=None):
            return []

        async def add_message(self, sid, role, content, **kwargs):
            message = Message(session_id=sid, role=role, content=content, **kwargs)
            messages.append(message)
            return message

    class Builder:
        max_messages = 20

        async def build(self, session_id, user_message, mode, **kwargs):
            return Context(session_id=session_id)

    class Reasoner:
        def __init__(self) -> None:
            self.calls = 0

        async def reason(self, context):
            self.calls += 1
            if self.calls == 1:
                return Decision.execute_tools([call])
            return Decision.respond("done")

    class Executor:
        def __init__(self) -> None:
            self.calls: list[ToolCall] = []

        async def execute_single(self, tool_call, *, timeout=None):
            self.calls.append(tool_call)
            return ToolResult(
                tool_call_id=tool_call.id,
                tool_name=tool_call.name,
                success=True,
                output="ok",
                execution_time_ms=1.0,
            )

        async def execute_tools(self, calls, *, timeout=None, parallel=False):
            return [await self.execute_single(call) for call in calls]

    class FailingSink:
        def record(self, kind, payload):
            raise RuntimeError(f"debug storage down for {kind}")

    executor = Executor()
    loop = AgentLoop(
        context_builder=Builder(),
        reasoner=Reasoner(),
        executor=executor,
        session_repository=Repo(),
        now=lambda: 0.0,
    )
    with caplog.at_level(logging.WARNING):
        events = [
            event
            async for event in loop.stream_chat(
                session_id,
                "search",
                run_context=__import__(
                    "cortex.agentic.debug", fromlist=["RunContext"]
                ).RunContext(uuid4(), session_id, uuid4()),
                debug_sink=FailingSink(),
            )
        ]

    assert [e.event_type for e in events] == [
        "thinking",
        "tool_start",
        "tool_done",
        "thinking",
        "text",
        "done",
    ]
    assert [call.id for call in executor.calls] == ["call_1"]
    assert [m.role for m in messages] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL_RESULT,
        MessageRole.ASSISTANT,
    ]
    assert any("debug" in record.message.lower() for record in caplog.records), [
        record.message for record in caplog.records
    ]


@pytest.mark.asyncio
async def test_failing_debug_event_store_logs_and_never_changes_the_stream(caplog):
    """A storage failure on debug event insertion leaves the sessionless SSE frames unchanged."""
    main = _main_thread()
    threads = FakeThreadRepository(main)
    repo = RecordingRunRepository()
    repo.fail_events = RuntimeError("debug_events unavailable")
    events = [
        TextDeltaEvent(main.id, delta="hello"),
        ResponseDoneEvent(main.id, message="hello", tools_used=[], iterations=1),
    ]
    module = ExecutionModule(
        agent_loop=ScriptedLoop(events),
        goal_repository=InMemoryGoalRepository(),
        observability_service=ObservabilityService(repository=repo),
        thread_repository=threads,
    )

    with caplog.at_level(logging.WARNING):
        stream = await module.start_sessionless_turn(user_message="hello")
        frames = [frame async for frame in stream.frames]

    assert [frame.event for frame in frames] == ["turn", "text", "done"]
    assert frames[-1].data["final_message"] == "hello"
    assert repo.events == []
    assert any(
        "observability" in record.message.lower() for record in caplog.records
    ), [record.message for record in caplog.records]
