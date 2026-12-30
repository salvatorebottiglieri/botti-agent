"""Structured debug seam event coverage for chat, goal and background runs (#288).

Drives the real ``AgentLoop``/``ContextBuilder`` through ``ExecutionModule`` and
the in-memory repositories: every healthy run must carry the required process
event types with per-run ids, monotonic ``seq`` from 1 and rich payloads
(prompt, model response usage/latency/model/stop, tool arguments/output/duration,
consent events, final status).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from cortex.agentic import AgentLoop, ContextBuilder, Decision, LoopExecutor
from cortex.agentic.debug import RunContext
from cortex.execution import ExecutionModule
from cortex.goals import InMemoryGoalRepository
from cortex.llm.models import UsageStats
from cortex.observability import DebugEventType, ObservabilityService, RunStatus
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    Message,
    Session,
    SessionState,
    ThreadKind,
)
from cortex.shared.bundle import MemoryContext
from cortex.shared.loop_events import ConsentRequestedEvent
from cortex.tools.interfaces import ToolCall, ToolResult
from tests.unit.observability.fakes import InMemoryRunRepository

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class MemorySessionRepository:
    def __init__(self) -> None:
        self.messages: dict[UUID, list[Message]] = {}
        self._clock = 0

    async def get_messages(self, session_id, limit=50, before=None):
        rows = list(self.messages.get(session_id, []))
        if before is not None:
            rows = [m for m in rows if m.created_at < before]
        return rows[-limit:]

    async def add_message(
        self,
        session_id,
        role,
        content,
        tool_calls=None,
        tool_call_id=None,
        run_id=None,
    ):
        self._clock += 1
        message = Message(
            id=uuid4(),
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
            run_id=run_id,
            created_at=NOW + timedelta(microseconds=self._clock),
        )
        self.messages.setdefault(session_id, []).append(message)
        return message


class MemoryThreadRepository:
    def __init__(self, threads: list[Session] | None = None) -> None:
        self.threads: dict[UUID, Session] = {t.id: t for t in (threads or [])}
        self.updates: list[tuple[UUID, str, UUID | None]] = []

    async def get_default_conversation(self):
        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def get_thread_by_id(self, thread_id):
        return self.threads.get(thread_id)

    async def list_interactive_threads(self, conversation_id):
        return [
            t
            for t in self.threads.values()
            if t.conversation_id == conversation_id
            and str(t.kind) in ("main", "topic", "legacy")
            and str(t.state) != "ended"
        ]

    async def list_threads(self, conversation_id):
        return [t for t in self.threads.values() if t.conversation_id == conversation_id]

    async def create_thread(self, conversation_id, *, kind, title="", **kwargs):
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
            created_at=NOW,
            last_activity_at=NOW,
        )
        self.threads[thread.id] = thread
        return thread

    async def update_summary(self, thread_id, summary, summary_through_message_id=None):
        self.updates.append((thread_id, summary, summary_through_message_id))
        thread = self.threads.get(thread_id)
        if thread is None:
            return None
        updated = thread.model_copy(
            update={
                "summary": summary,
                "summary_through_message_id": summary_through_message_id,
            }
        )
        self.threads[thread_id] = updated
        return updated


class MemoryProvider:
    async def get_memory_context(self, **_kwargs):
        return MemoryContext()


class EmptyRegistry:
    def get_schemas(self):
        return []


class NoopGuard:
    def filter_tools(self, tools, context):
        return list(tools)


class ScriptedReasoner:
    model = "scripted-model"

    def __init__(self, decisions: list[Decision]) -> None:
        self._decisions = list(decisions)
        self.calls: list[Any] = []

    async def reason(self, context):
        self.calls.append(context)
        return self._decisions.pop(0)

    async def reason_stream(self, context):
        decision = await self.reason(context)
        yield decision


class RecordingToolExecutor:
    def __init__(self, results: dict[str, ToolResult] | None = None) -> None:
        self.calls: list[ToolCall] = []
        self.results = results or {}

    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult:
        self.calls.append(tool_call)
        result = self.results.get(tool_call.id)
        if result is not None:
            return result
        return ToolResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            output=f"result for {tool_call.name}",
            execution_time_ms=7.0,
        )

    async def execute_tools(self, tool_calls, *, timeout=None):
        return [await self.execute(call) for call in tool_calls]


def _main_thread() -> Session:
    return Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
        created_at=NOW,
        last_activity_at=NOW,
    )


def _build_module(decisions: list[Decision], executor: RecordingToolExecutor | None = None):
    main = _main_thread()
    sessions = MemorySessionRepository()
    threads = MemoryThreadRepository([main])
    runs = InMemoryRunRepository()
    observability = ObservabilityService(repository=runs)
    builder = ContextBuilder(
        session_repository=sessions,
        context_provider=MemoryProvider(),
        tool_registry=EmptyRegistry(),
        constraint_guard=NoopGuard(),
        thread_repository=threads,
    )
    reasoner = ScriptedReasoner(decisions)
    tool_executor = executor or RecordingToolExecutor()
    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=LoopExecutor(tool_executor),
        session_repository=sessions,
        now=lambda: 0.0,
    )
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=observability,
        thread_repository=threads,
        session_repository=sessions,
    )
    return module, main, sessions, threads, runs, reasoner, tool_executor


async def _drain(tasks) -> None:
    pending = list(tasks)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _assert_envelope(events, run) -> None:
    assert [event.seq for event in events] == list(range(1, len(events) + 1)), [
        event.seq for event in events
    ]
    assert all(
        (event.run_id, event.conversation_id, event.thread_id)
        == (run.id, run.conversation_id, run.thread_id)
        for event in events
    )
    assert events[0].event_type == DebugEventType.RUN_STARTED.value
    assert events[-1].event_type == DebugEventType.RUN_FINISHED.value


@pytest.mark.asyncio
async def test_every_run_records_process_events():
    """I10: every healthy chat run records all required process events and payloads."""
    call = ToolCall(id="call_1", name="search", arguments={"query": "tickets"})
    decisions = [
        Decision.execute_tools(
            [call],
            reasoning="search first",
            usage=UsageStats(prompt_tokens=5, completion_tokens=2, total_tokens=7),
        ),
        Decision.respond(
            "found it",
            reasoning="answer",
            usage=UsageStats(prompt_tokens=3, completion_tokens=4, total_tokens=7),
        ),
    ]
    module, main, _sessions, _threads, runs, _reasoner, executor = _build_module(decisions)

    stream = await module.start_sessionless_turn(user_message="find tickets", stream=False)
    frames = [frame async for frame in stream.frames]
    assert frames[-1].event == "done"

    run_id = UUID(frames[0].data["run_id"])
    run = await runs.get_run(run_id)
    assert run is not None
    assert run.status == RunStatus.COMPLETED

    events = await runs.list_debug_events(run.id)
    _assert_envelope(events, run)
    types = [event.event_type for event in events]
    required = {
        "run_started",
        "thread_routed",
        "context_assembled",
        "prompt",
        "model_response",
        "tool_start",
        "tool_done",
        "run_finished",
    }
    assert required <= set(types), types
    assert len(executor.calls) == 1

    prompts = [e for e in events if e.event_type == "prompt"]
    assert len(prompts) == 2
    assert {"messages", "tools", "model", "iteration"} <= set(prompts[0].payload)
    assert prompts[0].payload["model"] == "scripted-model"
    assert prompts[0].payload["messages"]

    responses = [e for e in events if e.event_type == "model_response"]
    assert len(responses) == 2
    first = responses[0].payload
    assert first["decision"] == "execute_tools"
    assert first["usage"] == {
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "total_tokens": 7,
    }
    assert first["prompt_tokens"] == 5
    assert first["completion_tokens"] == 2
    assert first["total_tokens"] == 7
    assert first["latency_ms"] is not None and first["latency_ms"] >= 0
    assert first["model"] == "scripted-model"
    assert first["stop_reason"] == "tool_calls"
    assert responses[1].payload["decision"] == "respond"
    assert responses[1].payload["stop_reason"] == "responded"

    tool_start = next(e for e in events if e.event_type == "tool_start")
    assert tool_start.payload["tool_name"] == "search"
    assert tool_start.payload["tool_call_id"] == "call_1"
    assert tool_start.payload["arguments"] == {"query": "tickets"}
    tool_done = next(e for e in events if e.event_type == "tool_done")
    assert tool_done.payload["tool_name"] == "search"
    assert tool_done.payload["tool_call_id"] == "call_1"
    assert tool_done.payload["arguments"] == {"query": "tickets"}
    assert tool_done.payload["output"] == "result for search"
    assert tool_done.payload["error"] is None
    assert tool_done.payload["success"] is True
    assert tool_done.payload["duration_ms"] == 7.0

    context_event = next(e for e in events if e.event_type == "context_assembled")
    assert context_event.payload["blocks"]
    assert (run.prompt_tokens, run.completion_tokens, run.total_tokens) == (8, 6, 14)
    assert run.latency_ms is not None


@pytest.mark.asyncio
async def test_error_path_records_error_before_run_finished():
    decisions = [Decision.respond("never", reasoning="boom")]

    class FailingReasoner(ScriptedReasoner):
        async def reason(self, context):
            raise RuntimeError("llm exploded")

    module, main, _sessions, _threads, runs, _reasoner, _executor = _build_module(decisions)
    module._agent_loop._reasoner = FailingReasoner(decisions)

    stream = await module.start_sessionless_turn(user_message="fail", stream=False)
    frames = [frame async for frame in stream.frames]
    assert frames[-1].event == "error"
    run_id = UUID(frames[0].data["run_id"])
    run = await runs.get_run(run_id)
    assert run is not None and run.status == RunStatus.FAILED
    events = await runs.list_debug_events(run.id)
    _assert_envelope(events, run)
    errors = [e for e in events if e.event_type == "error"]
    assert len(errors) == 1
    assert "llm exploded" in errors[0].payload["error"]
    assert events[-1].event_type == "run_finished"
    assert events[-1].payload["status"] == "failed"


@pytest.mark.asyncio
async def test_consent_events_are_recorded_for_request_and_resolution():
    """Consent halt records consent_requested; the answer records consent_resolved."""
    from cortex.sessions.models import Message as SessionMessage
    from cortex.shared.access import ConsentDecision
    from cortex.tools import PendingConsent
    from cortex.tools.interfaces import ToolCall, ToolResult

    class RecordingSink:
        def __init__(self) -> None:
            self.events: list[tuple[str, dict[str, Any]]] = []

        def record(self, kind: str, payload: dict[str, Any]) -> None:
            self.events.append((kind, payload))

    class MemoryRepo:
        def __init__(self) -> None:
            self.added: list[SessionMessage] = []

        async def get_messages(self, session_id, limit=50, before=None):
            return []

        async def add_message(self, session_id, role, content, **kwargs):
            message = SessionMessage(
                session_id=session_id, role=role, content=content, **kwargs
            )
            self.added.append(message)
            return message

    class StubBuilder:
        max_messages = 20

        async def build(self, session_id, user_message, mode, **kwargs):
            from cortex.agentic.models import Context

            return Context(session_id=session_id)

    call = ToolCall(id="call_9", name="shell", arguments={"command": "rm /tmp/x"})
    session_id = uuid4()
    run_context = RunContext(uuid4(), session_id, uuid4())
    halt_result = ToolResult(
        tool_call_id=call.id,
        tool_name=call.name,
        success=False,
        error="outside the policy",
        control="consent_required",
        metadata={
            "call_id": call.id,
            "tool_name": call.name,
            "question": "Approve shell?",
        },
    )

    class HaltExecutor:
        async def execute_single(self, tool_call, *, timeout=None):
            return halt_result

        async def execute_tools(self, tool_calls, *, timeout=None, parallel=False):
            return [halt_result]

    reasoner = ScriptedReasoner(
        [
            Decision.execute_tools([call], reasoning="needs host"),
            Decision.respond("approved and done", reasoning="finished"),
        ]
    )
    sink = RecordingSink()
    loop = AgentLoop(
        context_builder=StubBuilder(),
        reasoner=reasoner,
        executor=HaltExecutor(),
        session_repository=MemoryRepo(),
        now=lambda: 0.0,
    )
    events = [
        event
        async for event in loop.stream_chat(
            session_id,
            "delete it",
            run_context=run_context,
            debug_sink=sink,
        )
    ]
    assert any(isinstance(e, ConsentRequestedEvent) for e in events)
    kinds = [kind for kind, _ in sink.events]
    assert "consent_requested" in kinds
    requested = dict(sink.events)["consent_requested"]
    assert requested["tool_name"] == "shell"
    assert requested["tool_call_id"] == "call_9"
    assert requested["question"] == "Approve shell?"

    # Second turn answers the pending consent.
    pending = PendingConsent(
        session_id=session_id,
        call=call,
        question="Approve shell?",
        expires_at=9999999999.0,
    )
    resolved = ToolResult(
        tool_call_id=call.id,
        tool_name=call.name,
        success=True,
        output="removed",
        execution_time_ms=3.0,
    )

    class FakeGate:
        def pending_consent(self, sid):
            return pending

        async def resolve_consent(self, sid, decision):
            return resolved

    loop._consent_gate = FakeGate()
    sink2 = RecordingSink()
    answer_events = [
        event
        async for event in loop.stream_chat(
            session_id,
            "approve",
            run_context=run_context,
            debug_sink=sink2,
        )
    ]
    assert answer_events
    kinds2 = [kind for kind, _ in sink2.events]
    assert "consent_resolved" in kinds2
    resolved_payload = dict(sink2.events)["consent_resolved"]
    assert resolved_payload["decision"] == ConsentDecision.APPROVE.value
    assert resolved_payload["tool_name"] == "shell"
    assert resolved_payload["success"] is True
    assert "tool_start" in kinds2 and "tool_done" in kinds2


@pytest.mark.asyncio
async def test_goal_and_background_runs_record_debug_events():
    decisions = [
        Decision.respond("goal done", reasoning="complete"),
        Decision.respond("background done", reasoning="complete"),
    ]
    module, main, _sessions, _threads, runs, _reasoner, _executor = _build_module(decisions)

    await module.create_goal(description="Audit billing")
    await _drain(module._goal_tasks)
    goal_runs = [r for r in runs.runs.values() if str(r.kind) == "goal"]
    assert len(goal_runs) == 1
    goal_run = goal_runs[0]
    goal_events = await runs.list_debug_events(goal_run.id)
    _assert_envelope(goal_events, goal_run)
    assert {
        "run_started",
        "thread_routed",
        "context_assembled",
        "prompt",
        "model_response",
        "run_finished",
    } <= {e.event_type for e in goal_events}

    bg_run = await module.run_background(description="Sync notes")
    bg_events = await runs.list_debug_events(bg_run.id)
    stored_bg = await runs.get_run(bg_run.id)
    assert stored_bg is not None
    _assert_envelope(bg_events, stored_bg)
    assert {
        "run_started",
        "thread_routed",
        "context_assembled",
        "prompt",
        "model_response",
        "run_finished",
    } <= {e.event_type for e in bg_events}
