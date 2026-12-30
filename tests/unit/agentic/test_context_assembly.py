"""Bounded cross-thread context assembly, manifest and summary updates (#286).

The seam is ``ContextBuilder.build`` with a fake thread/session repository and
memory provider. The tests pin the explicit block bounds, the manifest naming
every block and truncation, the no-raw-leak invariant for hidden threads, the
bounded watermark summary update and the unchanged legacy single-thread path.
"""

from __future__ import annotations

import inspect
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from cortex.agentic import ContextBuilder, DebugSink, Mode, RunContext
from cortex.memory.inference.models import ContextPosterior, ContextState
from cortex.memory.models import Fact, FactMutability, FactType
from cortex.rules.models import Rule
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Message,
    MessageRole,
    Session,
    ThreadKind,
)
from cortex.shared.bundle import (
    AmbientContext,
    MemoryContext,
    PersonalityContext,
)
from cortex.tools.interfaces import ToolDefinition

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class FakeThreadRepository:
    def __init__(self, threads: list[Session] | None = None) -> None:
        self.threads = {thread.id: thread for thread in (threads or [])}
        self.calls: list[tuple[str, Any]] = []
        self.update_calls: list[tuple[UUID, str, UUID | None]] = []

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        self.calls.append(("get_thread_by_id", thread_id))
        return self.threads.get(thread_id)

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Session]:
        self.calls.append(("list_interactive_threads", conversation_id))
        return [
            thread
            for thread in self.threads.values()
            if thread.conversation_id == conversation_id
            and thread.kind in (ThreadKind.MAIN, ThreadKind.TOPIC, ThreadKind.LEGACY)
            and thread.state != "ended"
        ]

    async def list_threads(self, conversation_id: UUID) -> list[Session]:
        self.calls.append(("list_threads", conversation_id))
        return [
            thread
            for thread in self.threads.values()
            if thread.conversation_id == conversation_id
        ]

    async def update_summary(
        self,
        thread_id: UUID,
        summary: str,
        summary_through_message_id: UUID | None = None,
    ) -> Session | None:
        self.update_calls.append((thread_id, summary, summary_through_message_id))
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


class FakeSessionRepository:
    def __init__(self, messages: dict[UUID, list[Message]] | None = None) -> None:
        self.messages = messages or {}
        self.calls: list[tuple[UUID, int]] = []

    async def get_messages(
        self,
        session_id: UUID,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        self.calls.append((session_id, limit))
        messages = self.messages.get(session_id, [])
        if before is not None:
            messages = [m for m in messages if m.created_at < before]
        return messages[-limit:]


class FakeMemoryProvider:
    def __init__(self, memory: MemoryContext | None = None) -> None:
        self.memory = memory or MemoryContext()
        self.calls: list[dict[str, Any]] = []

    async def get_memory_context(
        self,
        session_id: UUID | None,
        query: str,
        *,
        max_facts: int = 10,
        fact_types: list[Any] | None = None,
    ) -> MemoryContext:
        self.calls.append(
            {
                "session_id": session_id,
                "query": query,
                "max_facts": max_facts,
                "fact_types": fact_types,
            }
        )
        return self.memory


class FakeRegistry:
    def __init__(self, tools: list[ToolDefinition] | None = None) -> None:
        self.tools = tools or []

    def get_schemas(self) -> list[ToolDefinition]:
        return list(self.tools)


class FilteringGuard:
    def __init__(self, keep: set[str] | None = None) -> None:
        self.keep = keep
        self.calls = 0

    def filter_tools(self, tools: list[ToolDefinition], context: Any) -> list[ToolDefinition]:
        self.calls += 1
        if self.keep is None:
            return list(tools)
        return [tool for tool in tools if tool.name in self.keep]


class RecordingDebugSink:
    def __init__(self, exc: Exception | None = None) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.exc = exc

    def record(self, kind: str, payload: dict[str, Any]) -> None:
        if self.exc is not None:
            raise self.exc
        self.events.append((kind, dict(payload)))


class RecordingSummarizer:
    def __init__(self, summary: str = "updated summary", exc: Exception | None = None):
        self.summary = summary
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    async def summarize(
        self,
        messages: list[Message],
        *,
        previous_summary: str | None = None,
    ) -> str:
        self.calls.append(
            {
                "messages": [m.content for m in messages],
                "previous_summary": previous_summary,
            }
        )
        if self.exc is not None:
            raise self.exc
        return self.summary


def _message(thread_id: UUID, content: str, *, index: int = 0, role: MessageRole = MessageRole.USER) -> Message:
    return Message(
        id=uuid4(),
        session_id=thread_id,
        role=role,
        content=content,
        created_at=NOW + timedelta(seconds=index),
    )


def _fact(index: int) -> Fact:
    return Fact(
        type=FactType.USER_FACT,
        mutability=FactMutability.STATIC,
        symbolic_repr=f"fact.{index}",
        natural_lang_repr=f"Natural fact {index}",
    )


def _block_by_name(blocks: list[dict[str, Any]], name: str) -> dict[str, Any]:
    match = next((block for block in blocks if block.get("name") == name), None)
    assert match is not None, f"no block named {name!r} in {[b.get('name') for b in blocks]}"
    return match


def _blocks_from_context(context: Any) -> list[dict[str, Any]]:
    return [block.to_dict() for block in context.manifest.blocks]


def _builder(
    *,
    threads: FakeThreadRepository,
    sessions: FakeSessionRepository,
    memory: FakeMemoryProvider | None = None,
    guard: FilteringGuard | None = None,
    tools: list[ToolDefinition] | None = None,
    summarizer: Any = None,
) -> ContextBuilder:
    return ContextBuilder(
        session_repository=sessions,
        context_provider=memory or FakeMemoryProvider(),
        tool_registry=FakeRegistry(tools or []),
        constraint_guard=guard or FilteringGuard(),
        thread_repository=threads,
        summarizer=summarizer,
    )


def test_debug_sink_is_a_structural_protocol_published_by_agentic():
    from cortex.agentic import debug as debug_module

    assert DebugSink is debug_module.DebugSink
    class AdHocSink:
        def record(self, kind: str, payload: dict[str, Any]) -> None:
            return None

    assert AdHocSink.__dict__["record"] is not None
    params = inspect.signature(DebugSink.record).parameters
    assert list(params) == ["self", "kind", "payload"]
    context = RunContext(conversation_id=uuid4(), thread_id=uuid4(), run_id=uuid4())
    assert context.conversation_id and context.thread_id and context.run_id


@pytest.mark.asyncio
async def test_bounds_and_manifest():
    """I7: every block respects its bound and the manifest names blocks/truncations."""
    conversation_id = DEFAULT_CONVERSATION_ID
    run_id = uuid4()
    target_id = uuid4()
    main_id = uuid4()
    goal_id = uuid4()

    target = Session(
        id=target_id,
        conversation_id=conversation_id,
        kind=ThreadKind.TOPIC,
        title="Travel",
        summary="Target summary",
        state="active",
    )
    main = Session(
        id=main_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary="Main summary",
        state="active",
    )
    goal = Session(
        id=goal_id,
        conversation_id=conversation_id,
        kind=ThreadKind.GOAL,
        title="Goal",
        summary="Goal summary",
        state="active",
    )
    siblings = [
        Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind.TOPIC,
            title=f"Topic {index}",
            summary=(f"{index}-" + "x" * 2500) if index == 0 else f"Short sibling {index}",
            state="active",
        )
        for index in range(7)
    ]
    threads = FakeThreadRepository([target, main, goal, *siblings])

    target_messages = [
        _message(target_id, f"target message {index}", index=index)
        for index in range(25)
    ]
    main_messages = [
        _message(main_id, f"main message {index}", index=index)
        for index in range(15)
    ]
    sessions = FakeSessionRepository(
        {target_id: target_messages, main_id: main_messages}
    )
    memory = FakeMemoryProvider(
        MemoryContext(
            facts=[_fact(i) for i in range(12)],
            personality=PersonalityContext(formality=0.7),
            ambient=AmbientContext(time_of_day="morning"),
            rules=[Rule(condition="c", action="a")],
            context=ContextPosterior(
                state=ContextState.WORKING,
                distribution={ContextState.WORKING: 0.9, ContextState.RESTING: 0.1},
            ),
            degraded_dimensions=["facts"],
        )
    )
    tools = [
        ToolDefinition(name="keep", description="keep", input_schema={}),
        ToolDefinition(name="drop", description="drop", input_schema={}),
    ]
    guard = FilteringGuard(keep={"keep"})
    sink = RecordingDebugSink()
    builder = _builder(
        threads=threads,
        sessions=sessions,
        memory=memory,
        guard=guard,
        tools=tools,
    )
    run_context = RunContext(
        conversation_id=conversation_id, thread_id=target_id, run_id=run_id
    )

    context = await builder.build(
        target_id,
        "latest question",
        Mode.CHAT,
        run_context=run_context,
        debug_sink=sink,
    )

    # Target window: at most max_messages including the current user message.
    assert len(context.conversation) <= builder.max_messages == 20
    assert context.conversation[-1].content == "latest question"
    assert context.conversation[-1].role == MessageRole.USER
    assert all(m.session_id == target_id for m in context.conversation[:-1])

    # Memory bundle bounds and fields.
    assert len(context.memory.facts) == 10
    assert context.memory.personality is not None
    assert context.memory.ambient is not None
    assert len(context.memory.rules) == 1
    assert context.memory.context is not None
    assert context.memory.degraded_dimensions

    # Tools are the post-precondition filtered set.
    assert [tool.name for tool in context.tools] == ["keep"]
    assert guard.calls >= 1

    # Blocks are present and bounded.
    assert len(context.thread_summary or "") <= 2000
    assert (context.thread_summary or "").startswith("Target summary")
    assert len(context.sibling_summaries) <= 5
    assert all(len(summary) <= 2000 for summary in context.sibling_summaries)
    assert len(context.main_continuity) <= 10
    assert all(message.session_id == main_id for message in context.main_continuity)

    blocks = _blocks_from_context(context)
    names = [block["name"] for block in blocks]
    for required in [
        "thread_window",
        "thread_summary",
        "sibling_summaries",
        "main_continuity",
        "memory_facts",
        "memory_personality_ambient",
        "rules",
        "inferred_context",
        "tools",
    ]:
        assert required in names, f"manifest missing block {required}: {names}"
    assert "goal_context" not in names

    window = _block_by_name(blocks, "thread_window")
    assert window["item_count"] == len(context.conversation)
    assert window["truncated"] is True
    assert window["drop_reason"]

    siblings_block = _block_by_name(blocks, "sibling_summaries")
    assert siblings_block["item_count"] <= 5
    assert siblings_block["truncated"] is True
    assert siblings_block["drop_reason"]

    continuity = _block_by_name(blocks, "main_continuity")
    assert continuity["item_count"] == len(context.main_continuity) <= 10
    assert continuity["truncated"] is True
    assert continuity["drop_reason"]

    facts_block = _block_by_name(blocks, "memory_facts")
    assert facts_block["item_count"] == 10
    assert facts_block["truncated"] is True
    assert facts_block["drop_reason"]

    tools_block = _block_by_name(blocks, "tools")
    assert tools_block["item_count"] == 1
    assert tools_block["truncated"] is True
    assert tools_block["drop_reason"]

    # context_assembled debug event matches the manifest and carries the ids.
    assembled = [
        payload for kind, payload in sink.events if kind == "context_assembled"
    ]
    assert len(assembled) == 1
    payload = assembled[0]
    assert payload["run_id"] == str(run_id)
    assert payload["thread_id"] == str(target_id)
    assert payload["conversation_id"] == str(conversation_id)
    assert [b["name"] for b in payload["blocks"]] == names
    assert payload["degraded_dimensions"] == ["facts"]

    # Goal mode adds goal_context and the goal object.
    goal_context = await builder.build(
        target_id,
        "work on the goal",
        Mode.GOAL,
        goal_id=uuid4(),
        run_context=run_context,
        debug_sink=RecordingDebugSink(),
    )
    assert goal_context.goal is not None
    goal_blocks = _blocks_from_context(goal_context)
    goal_block = _block_by_name(goal_blocks, "goal_context")
    assert goal_block["item_count"] >= 1


@pytest.mark.asyncio
async def test_hidden_thread_raw_messages_never_leak():
    """I8: only summaries of sibling goal/background threads enter the prompt."""
    conversation_id = DEFAULT_CONVERSATION_ID
    main_id = uuid4()
    goal_id = uuid4()
    background_id = uuid4()
    main = Session(
        id=main_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary=None,
        state="active",
    )
    goal = Session(
        id=goal_id,
        conversation_id=conversation_id,
        kind=ThreadKind.GOAL,
        title="Goal thread",
        summary="Goal summary about billing",
        state="active",
    )
    background = Session(
        id=background_id,
        conversation_id=conversation_id,
        kind=ThreadKind.BACKGROUND,
        title="Background thread",
        summary="Background summary about sync",
        state="active",
    )
    threads = FakeThreadRepository([main, goal, background])
    sessions = FakeSessionRepository(
        {
            main_id: [_message(main_id, "main visible history", index=0)],
            goal_id: [_message(goal_id, "GOAL_RAW_LEAK_SECRET", index=1)],
            background_id: [_message(background_id, "BG_RAW_LEAK_SECRET", index=2)],
        }
    )
    sink = RecordingDebugSink()
    builder = _builder(threads=threads, sessions=sessions)

    context = await builder.build(
        main_id,
        "hello",
        Mode.CHAT,
        run_context=RunContext(
            conversation_id=conversation_id, thread_id=main_id, run_id=uuid4()
        ),
        debug_sink=sink,
    )

    # Sibling summaries are present, raw hidden transcripts are not read at all.
    joined_summaries = "\n".join(context.sibling_summaries)
    assert "Goal summary about billing" in joined_summaries
    assert "Background summary about sync" in joined_summaries
    fetched_sessions = {session_id for session_id, _limit in sessions.calls}
    assert goal_id not in fetched_sessions
    assert background_id not in fetched_sessions

    serialized = json.dumps(
        {
            "conversation": [
                {"role": str(m.role), "content": m.content} for m in context.conversation
            ],
            "sibling_summaries": context.sibling_summaries,
            "manifest": [block.to_dict() for block in context.manifest.blocks],
            "events": sink.events,
        },
        default=str,
    )
    assert "GOAL_RAW_LEAK_SECRET" not in serialized
    assert "BG_RAW_LEAK_SECRET" not in serialized

    # Target is main: no main continuity window is fetched.
    assert context.main_continuity == []
    assert main_id not in {
        thread_id
        for thread_id, _limit in sessions.calls
        if thread_id != main_id
    }


@pytest.mark.asyncio
async def test_thread_summary_updates_with_bounded_watermark():
    conversation_id = DEFAULT_CONVERSATION_ID
    thread_id = uuid4()
    messages = [
        _message(thread_id, "one", index=0),
        _message(thread_id, "two", index=1),
        _message(thread_id, "three", index=2),
    ]
    thread = Session(
        id=thread_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary="old summary",
        summary_through_message_id=messages[0].id,
        state="active",
    )
    threads = FakeThreadRepository([thread])
    sessions = FakeSessionRepository({thread_id: messages})
    summarizer = RecordingSummarizer(summary="fresh summary")
    sink = RecordingDebugSink()
    builder = _builder(threads=threads, sessions=sessions, summarizer=summarizer)
    run_context = RunContext(
        conversation_id=conversation_id, thread_id=thread_id, run_id=uuid4()
    )

    context = await builder.build(
        thread_id, "four", Mode.CHAT, run_context=run_context, debug_sink=sink
    )

    assert len(summarizer.calls) == 1
    assert summarizer.calls[0]["messages"] == ["two", "three"]
    assert summarizer.calls[0]["previous_summary"] == "old summary"
    assert threads.update_calls == [(thread_id, "fresh summary", messages[-1].id)]
    assert context.thread_summary == "fresh summary"
    assert any(kind == "thread_summary_updated" for kind, _ in sink.events)

    # Second build: the watermark has advanced, so nothing is re-summarized.
    await builder.build(
        thread_id, "five", Mode.CHAT, run_context=run_context, debug_sink=sink
    )
    assert len(summarizer.calls) == 1
    assert len(threads.update_calls) == 1


@pytest.mark.asyncio
async def test_summarizer_failure_degrades_gracefully(caplog):
    conversation_id = DEFAULT_CONVERSATION_ID
    thread_id = uuid4()
    messages = [_message(thread_id, "one", index=0), _message(thread_id, "two", index=1)]
    thread = Session(
        id=thread_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary="keep me",
        state="active",
    )
    threads = FakeThreadRepository([thread])
    sessions = FakeSessionRepository({thread_id: messages})
    summarizer = RecordingSummarizer(exc=RuntimeError("llm down"))
    sink = RecordingDebugSink()
    builder = _builder(threads=threads, sessions=sessions, summarizer=summarizer)

    with caplog.at_level(logging.WARNING):
        context = await builder.build(
            thread_id,
            "next",
            Mode.CHAT,
            run_context=RunContext(
                conversation_id=conversation_id, thread_id=thread_id, run_id=uuid4()
            ),
            debug_sink=sink,
        )

    assert context.thread_summary == "keep me"
    assert threads.update_calls == []
    assert any(kind == "error" for kind, _ in sink.events)
    assert any("summary" in record.message.lower() for record in caplog.records)


@pytest.mark.asyncio
async def test_deterministic_summary_fallback_is_bounded():
    conversation_id = DEFAULT_CONVERSATION_ID
    thread_id = uuid4()
    messages = [
        _message(thread_id, "x" * 3000, index=0),
        _message(thread_id, "short follow-up", index=1),
    ]
    thread = Session(
        id=thread_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary=None,
        state="active",
    )
    threads = FakeThreadRepository([thread])
    sessions = FakeSessionRepository({thread_id: messages})
    sink = RecordingDebugSink()
    builder = _builder(threads=threads, sessions=sessions)

    context = await builder.build(
        thread_id,
        "next",
        Mode.CHAT,
        run_context=RunContext(
            conversation_id=conversation_id, thread_id=thread_id, run_id=uuid4()
        ),
        debug_sink=sink,
    )

    assert threads.update_calls
    _, summary, through = threads.update_calls[0]
    assert through == messages[-1].id
    assert len(summary) <= 2000
    assert "short follow-up" in summary
    assert len(context.thread_summary or "") <= 2000
    summary_block = next(
        block for block in context.manifest.blocks if block.name == "thread_summary"
    )
    assert summary_block.truncated is True
    update_event = next(
        payload
        for kind, payload in sink.events
        if kind == "thread_summary_updated"
    )
    assert update_event["truncated"] is True


@pytest.mark.asyncio
async def test_debug_sink_failure_never_breaks_context_build(caplog):
    conversation_id = DEFAULT_CONVERSATION_ID
    thread_id = uuid4()
    threads = FakeThreadRepository(
        [Session(id=thread_id, conversation_id=conversation_id, kind=ThreadKind.MAIN)]
    )
    sessions = FakeSessionRepository({thread_id: []})
    builder = _builder(threads=threads, sessions=sessions)
    failing_sink = RecordingDebugSink(exc=RuntimeError("debug down"))

    with caplog.at_level(logging.WARNING):
        context = await builder.build(
            thread_id,
            "hi",
            Mode.CHAT,
            run_context=RunContext(
                conversation_id=conversation_id, thread_id=thread_id, run_id=uuid4()
            ),
            debug_sink=failing_sink,
        )

    assert context.conversation[-1].content == "hi"
    assert any("context" in record.message.lower() or "debug" in record.message.lower() for record in caplog.records)


@pytest.mark.asyncio
async def test_legacy_single_thread_behavior_unchanged():
    """No run_context: legacy single-thread context, no thread/summary lookups."""
    session_id = uuid4()
    history = [
        _message(session_id, "legacy one", index=0),
        _message(session_id, "legacy two", index=1),
    ]
    sessions = FakeSessionRepository({session_id: history})
    threads = FakeThreadRepository(
        [
            Session(
                id=session_id,
                kind=ThreadKind.LEGACY,
                summary="must not be used in legacy mode",
                state="active",
            )
        ]
    )
    builder = ContextBuilder(
        session_repository=sessions,
        context_provider=FakeMemoryProvider(
            MemoryContext(facts=[_fact(1), _fact(2)])
        ),
        tool_registry=FakeRegistry([]),
        constraint_guard=FilteringGuard(),
        thread_repository=threads,
        summarizer=RecordingSummarizer(),
    )

    context = await builder.build(session_id, "legacy message", Mode.CHAT)

    assert [m.content for m in context.conversation] == [
        "legacy one",
        "legacy two",
        "legacy message",
    ]
    assert len(context.memory.facts) == 2
    assert threads.calls == []
    assert threads.update_calls == []
    assert context.sibling_summaries == []
    assert context.main_continuity == []
    assert context.thread_summary is None


@pytest.mark.asyncio
async def test_hidden_deterministic_summary_never_leaks_raw_transcript_into_sibling_prompt():
    """I8: a hidden thread's raw transcript never reaches another thread's prompt.

    With no summarizer injected, updating a goal/background thread's summary
    must not copy its raw messages verbatim: the deterministic fallback
    synthesizes a bounded safe summary instead, so a later main/topic build
    never receives the hidden transcript through sibling summaries.
    """
    conversation_id = DEFAULT_CONVERSATION_ID
    main_id = uuid4()
    goal_id = uuid4()
    main = Session(
        id=main_id,
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        summary=None,
        state="active",
    )
    goal = Session(
        id=goal_id,
        conversation_id=conversation_id,
        kind=ThreadKind.GOAL,
        title="Audit billing",
        summary=None,
        state="active",
    )
    threads = FakeThreadRepository([main, goal])
    sessions = FakeSessionRepository(
        {
            main_id: [_message(main_id, "main visible history", index=0)],
            goal_id: [
                _message(goal_id, "GOAL_RAW_LEAK_SECRET_42", index=1),
                _message(
                    goal_id,
                    "assistant raw transcript secret",
                    index=2,
                    role=MessageRole.ASSISTANT,
                ),
            ],
        }
    )
    builder = _builder(threads=threads, sessions=sessions)

    # First: a goal-mode build updates the hidden goal thread summary using the
    # deterministic fallback (no summarizer configured).
    await builder.build(
        goal_id,
        "work on the goal",
        Mode.GOAL,
        goal_id=uuid4(),
        run_context=RunContext(conversation_id=conversation_id, thread_id=goal_id, run_id=uuid4()),
        debug_sink=RecordingDebugSink(),
    )

    goal_summary = threads.threads[goal_id].summary or ""
    assert goal_summary, "the hidden thread summary should be updated"
    assert "GOAL_RAW_LEAK_SECRET_42" not in goal_summary
    assert "assistant raw transcript secret" not in goal_summary
    assert len(goal_summary) <= 2000

    # Then: a main-thread build receives sibling summaries, never the raw goal
    # transcript, verbatim.
    sink = RecordingDebugSink()
    context = await builder.build(
        main_id,
        "hello",
        Mode.CHAT,
        run_context=RunContext(conversation_id=conversation_id, thread_id=main_id, run_id=uuid4()),
        debug_sink=sink,
    )

    serialized = json.dumps(
        {
            "conversation": [
                {"role": str(m.role), "content": m.content} for m in context.conversation
            ],
            "sibling_summaries": context.sibling_summaries,
            "main_continuity": [
                {"role": str(m.role), "content": m.content} for m in context.main_continuity
            ],
            "system_context": context.system_context,
            "manifest": [block.to_dict() for block in context.manifest.blocks],
            "events": sink.events,
        },
        default=str,
    )
    assert "GOAL_RAW_LEAK_SECRET_42" not in serialized
    assert "assistant raw transcript secret" not in serialized
    # The hidden thread's safe summary is present as a sibling summary.
    assert context.sibling_summaries
