"""Sessionless turn execution: Run lifecycle, routing event and turn ids (#286)."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from cortex.agentic.models import MaxIterationsError
from cortex.execution import ExecutionModule, NoResumableTurn, TopicDecision
from cortex.goals import InMemoryGoalRepository
from cortex.llm.models import UsageStats
from cortex.observability import ObservabilityService, RunStatus
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Session,
    SessionState,
    ThreadKind,
)
from cortex.shared.loop_events import (
    ErrorEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
)
from tests.unit.observability.fakes import InMemoryRunRepository


class FakeThreadRepository:
    def __init__(self, threads: list[Session] | None = None) -> None:
        self.threads: dict[UUID, Session] = {t.id: t for t in (threads or [])}
        self.create_calls: list[dict] = []
        self.default_conversation_calls = 0

    async def get_default_conversation(self):
        self.default_conversation_calls += 1
        from cortex.sessions.models import Conversation

        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        return self.threads.get(thread_id)

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Session]:
        return [
            t
            for t in self.threads.values()
            if t.conversation_id == conversation_id
            and t.kind in (ThreadKind.MAIN, ThreadKind.TOPIC, ThreadKind.LEGACY)
            and t.state != SessionState.ENDED
        ]

    async def list_threads(self, conversation_id: UUID) -> list[Session]:
        return [t for t in self.threads.values() if t.conversation_id == conversation_id]

    async def create_thread(self, conversation_id: UUID, *, kind: str, title: str = "") -> Session:
        self.create_calls.append({"kind": kind, "title": title})
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
        )
        self.threads[thread.id] = thread
        return thread

    async def update_summary(self, thread_id, summary, summary_through_message_id=None):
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


class ScriptedLoop:
    def __init__(
        self,
        events: list,
        *,
        exc: Exception | None = None,
        emit_debug: bool = False,
    ) -> None:
        self.events = events
        self.exc = exc
        self.emit_debug = emit_debug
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
        self.calls.append(
            {
                "session_id": session_id,
                "user_message": user_message,
                "max_iterations": max_iterations,
                "stream": stream,
                "run_context": run_context,
                "debug_sink": debug_sink,
            }
        )
        if self.emit_debug and debug_sink is not None:
            debug_sink.record("context_assembled", {"blocks": []})
        for event in self.events:
            yield event
        if self.exc is not None:
            raise self.exc


def _main_thread(conversation_id: UUID = DEFAULT_CONVERSATION_ID) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
    )


def _module(
    loop,
    threads,
    *,
    run_repository: InMemoryRunRepository | None = None,
    topic_router=None,
) -> tuple[ExecutionModule, ObservabilityService, InMemoryRunRepository]:
    repository = run_repository or InMemoryRunRepository()
    observability = ObservabilityService(repository=repository)
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=observability,
        thread_repository=threads,
        topic_router=topic_router,
    )
    return module, observability, repository


@pytest.mark.asyncio
async def test_sessionless_turn_emits_ids_creates_run_and_records_routing():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    run_repository = InMemoryRunRepository()
    events = [
        ThinkingEvent(main.id, message="thinking"),
        TextDeltaEvent(main.id, delta="hello"),
        ResponseDoneEvent(
            main.id,
            message="hello",
            tools_used=[],
            iterations=1,
            usage=UsageStats(prompt_tokens=3, completion_tokens=4, total_tokens=7),
            latency_ms=12.6,
        ),
    ]
    loop = ScriptedLoop(events, emit_debug=True)
    module, observability, run_repository = _module(loop, threads)

    stream = await module.start_sessionless_turn(
        user_message="hello there",
        max_iterations=5,
        stream=True,
    )
    frames = [frame async for frame in stream.frames]

    assert frames[0].seq == 1
    assert frames[0].event == "turn"
    turn = frames[0].data
    assert set(turn) >= {
        "turn_id",
        "session_id",
        "conversation_id",
        "thread_id",
        "run_id",
    }
    assert turn["session_id"] == str(main.id)
    assert turn["thread_id"] == str(main.id)
    assert turn["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert UUID(turn["run_id"])
    assert [frame.event for frame in frames[1:]] == ["thinking", "text", "done"]
    assert frames[-1].data["final_message"] == "hello"

    # The loop received the resolved thread, run context and structural sink.
    assert len(loop.calls) == 1
    call = loop.calls[0]
    assert call["session_id"] == main.id
    assert call["user_message"] == "hello there"
    assert call["max_iterations"] == 5
    assert call["stream"] is True
    assert call["run_context"].conversation_id == DEFAULT_CONVERSATION_ID
    assert call["run_context"].thread_id == main.id
    assert call["run_context"].run_id == UUID(turn["run_id"])
    assert hasattr(call["debug_sink"], "record")

    # Run lifecycle finished with usage/latency; thread_routed event was first.
    run = await run_repository.get_run(UUID(turn["run_id"]))
    assert run is not None
    assert run.status == RunStatus.COMPLETED
    assert run.stop_reason == "responded"
    assert (run.prompt_tokens, run.completion_tokens, run.total_tokens) == (3, 4, 7)
    assert run.latency_ms == 13
    assert run.conversation_id == DEFAULT_CONVERSATION_ID
    assert run.thread_id == main.id

    debug_events = await run_repository.list_debug_events(run.id)
    assert [event.seq for event in debug_events] == [1, 2, 3, 4]
    assert [event.event_type for event in debug_events] == [
        "run_started",
        "thread_routed",
        "context_assembled",
        "run_finished",
    ]
    routed = debug_events[1]
    assert routed.conversation_id == DEFAULT_CONVERSATION_ID
    assert routed.thread_id == main.id
    assert routed.payload["source_thread_id"] == str(main.id)
    assert routed.payload["target_thread_id"] == str(main.id)
    assert routed.payload["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert routed.payload["reason"] == "deterministic_main"


@pytest.mark.asyncio
async def test_sessionless_turn_uses_topic_router_and_default_conversation():
    main = _main_thread()
    topic = Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.TOPIC,
        title="Travel",
        state=SessionState.ACTIVE,
    )
    threads = FakeThreadRepository([main, topic])

    class TopicRouter:
        async def route(self, conversation_id, user_message, threads):
            return TopicDecision(thread_id=topic.id, reason="same_topic")

    events = [
        ResponseDoneEvent(
            topic.id,
            message="trip answer",
            tools_used=[],
            iterations=1,
            latency_ms=2.0,
        )
    ]
    loop = ScriptedLoop(events)
    module, _obs, run_repository = _module(loop, threads, topic_router=TopicRouter())

    stream = await module.start_sessionless_turn(user_message="continue the trip")
    frames = [frame async for frame in stream.frames]

    assert frames[0].data["thread_id"] == str(topic.id)
    assert frames[0].data["session_id"] == str(topic.id)
    assert loop.calls[0]["session_id"] == topic.id
    run = await run_repository.get_run(UUID(frames[0].data["run_id"]))
    assert run is not None and run.thread_id == topic.id
    assert threads.default_conversation_calls == 1
    routed = next(
        event
        for event in await run_repository.list_debug_events(run.id)
        if event.event_type == "thread_routed"
    )
    assert routed.payload["target_thread_id"] == str(topic.id)
    assert routed.payload["source_thread_id"] == str(main.id)
    assert routed.payload["reason"] == "same_topic"


@pytest.mark.asyncio
async def test_failing_topic_router_still_completes_on_main():
    main = _main_thread()
    threads = FakeThreadRepository([main])

    class FailingRouter:
        async def route(self, conversation_id, user_message, threads):
            raise RuntimeError("router down")

    events = [ResponseDoneEvent(main.id, message="ok", tools_used=[], iterations=1)]
    module, _obs, run_repository = _module(
        ScriptedLoop(events), threads, topic_router=FailingRouter()
    )

    stream = await module.start_sessionless_turn(user_message="hi")
    frames = [frame async for frame in stream.frames]

    assert frames[-1].event == "done"
    run = await run_repository.get_run(UUID(frames[0].data["run_id"]))
    assert run is not None and run.status == RunStatus.COMPLETED
    routed = next(
        event
        for event in await run_repository.list_debug_events(run.id)
        if event.event_type == "thread_routed"
    )
    assert routed.payload["target_thread_id"] == str(main.id)
    assert routed.payload["degraded"] is True


@pytest.mark.asyncio
async def test_error_turn_finishes_run_failed():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    events = [ErrorEvent(main.id, error="Max iterations exceeded", code="max_iterations")]
    module, _obs, run_repository = _module(
        ScriptedLoop(events, exc=MaxIterationsError(3)), threads
    )

    stream = await module.start_sessionless_turn(user_message="loop", max_iterations=3)
    frames = [frame async for frame in stream.frames]

    assert frames[-1].event == "error"
    run = await run_repository.get_run(UUID(frames[0].data["run_id"]))
    assert run is not None
    assert run.status == RunStatus.FAILED
    assert run.stop_reason == "error"
    assert "Max iterations" in (run.error or "")


@pytest.mark.asyncio
async def test_sessionless_resume_resolves_thread_from_turn_id():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    events = [
        ThinkingEvent(main.id, message="thinking"),
        TextDeltaEvent(main.id, delta="answer"),
        ResponseDoneEvent(main.id, message="answer", tools_used=[], iterations=1),
    ]
    loop = ScriptedLoop(events)
    module, _obs, _repo = _module(loop, threads)

    stream = await module.start_sessionless_turn(user_message="hello")
    frames = [frame async for frame in stream.frames]
    turn_id = frames[0].data["turn_id"]

    resumed = module.resume_turn(session_id=None, turn_id=turn_id, after=1)
    resumed_frames = [frame async for frame in resumed.frames]
    assert [(f.seq, f.event) for f in resumed_frames] == [
        (seq, event) for seq, event in [(f.seq, f.event) for f in frames[1:]]
    ]
    assert resumed_frames[-1].data["final_message"] == "answer"
    # Resume did not re-run the loop.
    assert len(loop.calls) == 1

    with pytest.raises(NoResumableTurn):
        module.resume_turn(session_id=None, turn_id="unknown-turn", after=0)


@pytest.mark.asyncio
async def test_sessionless_resume_after_0_replays_whole_turn_without_rerun():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    events = [ResponseDoneEvent(main.id, message="ok", tools_used=[], iterations=1)]
    loop = ScriptedLoop(events)
    module, _obs, _repo = _module(loop, threads)

    stream = await module.start_sessionless_turn(user_message="hi")
    frames = [frame async for frame in stream.frames]
    turn_id = frames[0].data["turn_id"]

    resumed = module.resume_turn(turn_id=turn_id, after=0)
    assert [f async for f in resumed.frames] == frames
    assert len(loop.calls) == 1


def test_turn_buffer_session_for_turn_lookup():
    from cortex.execution import TurnBuffer

    buffer = TurnBuffer()
    session_id = uuid4()
    turn_id = buffer.open(session_id, "hi")
    assert buffer.session_for_turn(turn_id) == session_id
    assert buffer.session_for_turn("missing") is None


@pytest.mark.asyncio
async def test_sessionless_turn_survives_a_raising_observability_service():
    """The debug seam is fail-open even when the injected recorder raises."""

    class RaisingObservability:
        async def start_run(self, *args, **kwargs):
            raise RuntimeError("start failed")

        async def record(self, *args, **kwargs):
            raise RuntimeError("record failed")

        async def finish_run(self, *args, **kwargs):
            raise RuntimeError("finish failed")

    main = _main_thread()
    threads = FakeThreadRepository([main])
    events = [
        TextDeltaEvent(main.id, delta="ok"),
        ResponseDoneEvent(main.id, message="ok", tools_used=[], iterations=1),
    ]
    loop = ScriptedLoop(events, emit_debug=True)
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=RaisingObservability(),
        thread_repository=threads,
    )

    stream = await module.start_sessionless_turn(user_message="hi")
    frames = [frame async for frame in stream.frames]

    assert [frame.event for frame in frames] == ["turn", "text", "done"]
    assert frames[-1].data["final_message"] == "ok"
    assert UUID(frames[0].data["run_id"])


@pytest.mark.asyncio
async def test_ask_user_reply_routes_to_waiting_thread_then_the_wait_clears():
    from cortex.shared.loop_events import AskUserEvent

    main = _main_thread()
    topic = Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.TOPIC,
        title="Planning",
        state=SessionState.ACTIVE,
    )
    threads = FakeThreadRepository([main, topic])

    class SwitchRouter:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def route(self, conversation_id, user_message, threads):
            self.calls.append(user_message)
            if len(self.calls) == 1:
                return TopicDecision(thread_id=topic.id, reason="topic_match")
            return TopicDecision(thread_id=main.id, reason="router_prefers_main")

    router = SwitchRouter()
    loop = ScriptedLoop(
        [
            AskUserEvent(topic.id, question="Which option?", options=["A", "B"]),
            ResponseDoneEvent(
                topic.id,
                message="Which option?",
                tools_used=[],
                iterations=1,
            ),
        ]
    )
    module, _observability, run_repository = _module(loop, threads, topic_router=router)

    first = await module.start_sessionless_turn(user_message="help me choose")
    first_frames = [frame async for frame in first.frames]
    assert first_frames[0].data["thread_id"] == str(topic.id)
    assert [f.event for f in first_frames] == ["turn", "ask_user", "done"]
    first_run = await run_repository.get_run(UUID(first_frames[0].data["run_id"]))
    assert first_run is not None
    assert first_run.stop_reason == "ask_user"
    assert first_run.status == RunStatus.COMPLETED

    # The reply routes to the waiting thread, even though the router prefers main.
    loop.events = [
        ResponseDoneEvent(topic.id, message="Option A it is", tools_used=[], iterations=1)
    ]
    second = await module.start_sessionless_turn(user_message="Option A")
    second_frames = [frame async for frame in second.frames]
    assert second_frames[0].data["thread_id"] == str(topic.id)
    second_run = await run_repository.get_run(UUID(second_frames[0].data["run_id"]))
    assert second_run is not None
    routed = next(
        event
        for event in await run_repository.list_debug_events(second_run.id)
        if event.event_type == "thread_routed"
    )
    assert "ask_user" in routed.payload["reason"]
    assert routed.payload["target_thread_id"] == str(topic.id)

    # The wait was consumed: a later message follows normal routing again.
    loop.events = [ResponseDoneEvent(main.id, message="Fresh turn", tools_used=[], iterations=1)]
    third = await module.start_sessionless_turn(user_message="new topic please")
    third_frames = [frame async for frame in third.frames]
    assert third_frames[0].data["thread_id"] == str(main.id)
