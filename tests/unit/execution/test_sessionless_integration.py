"""Integration: sessionless route through real ExecutionModule, AgentLoop and ContextBuilder (#286)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from cortex.agentic import AgentLoop, ContextBuilder, Decision
from cortex.execution import ExecutionModule
from cortex.goals import InMemoryGoalRepository
from cortex.observability import ObservabilityService
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    Message,
    MessageRole,
    Session,
    SessionState,
    ThreadKind,
)
from cortex.shared.bundle import MemoryContext
from tests.unit.api.fakes import FakeInteractionService, FakeRuleService, build_client
from tests.unit.observability.fakes import InMemoryRunRepository

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class MemorySessionRepository:
    def __init__(self) -> None:
        self.messages: dict[UUID, list[Message]] = {}

    async def get_messages(self, session_id, limit=50, before=None):
        return list(self.messages.get(session_id, []))[-limit:]

    async def add_message(
        self,
        session_id,
        role,
        content,
        tool_calls=None,
        tool_call_id=None,
        run_id=None,
    ):
        message = Message(
            id=uuid4(),
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
            run_id=run_id,
            created_at=NOW,
        )
        self.messages.setdefault(session_id, []).append(message)
        return message


class MemoryThreadRepository:
    def __init__(self, main: Session) -> None:
        self.threads = {main.id: main}
        self.updates: list[tuple[UUID, str, UUID | None]] = []

    async def get_default_conversation(self):
        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def list_interactive_threads(self, conversation_id):
        return [t for t in self.threads.values() if str(t.state) != "ended"]

    async def list_threads(self, conversation_id):
        return list(self.threads.values())

    async def get_thread_by_id(self, thread_id):
        return self.threads.get(thread_id)

    async def create_thread(self, conversation_id, *, kind, title=""):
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
        self.updates.append((thread_id, summary, summary_through_message_id))
        thread = self.threads[thread_id]
        updated = thread.model_copy(
            update={
                "summary": summary,
                "summary_through_message_id": summary_through_message_id,
            }
        )
        self.threads[thread_id] = updated
        return updated


@pytest.mark.asyncio
async def test_sessionless_route_real_loop_assembles_context_and_finishes_run():
    main = Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
    )
    sessions = MemorySessionRepository()
    threads = MemoryThreadRepository(main)
    runs = InMemoryRunRepository()
    observability = ObservabilityService(repository=runs)

    memory_provider = MagicMock()
    memory_provider.get_memory_context = AsyncMock(return_value=MemoryContext())
    tool_registry = MagicMock()
    tool_registry.get_schemas = MagicMock(return_value=[])
    guard = MagicMock()
    guard.filter_tools = MagicMock(side_effect=lambda tools, context: list(tools))
    builder = ContextBuilder(
        session_repository=sessions,
        context_provider=memory_provider,
        tool_registry=tool_registry,
        constraint_guard=guard,
        thread_repository=threads,
    )
    reasoner = MagicMock()
    reasoner.reason = AsyncMock(return_value=Decision.respond("hi there"))
    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=MagicMock(),
        session_repository=sessions,
        now=lambda: 0.0,
    )
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=observability,
        thread_repository=threads,
    )
    client = build_client(
        module,
        FakeInteractionService(),
        rule_service=FakeRuleService(),
    )

    response = client.post(
        "/chat/stream",
        json={"message": "hello", "stream": False},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200, response.text
    from tests.unit.api.test_chat_sessionless import parse_sse

    frames = parse_sse(response.text)
    turn = frames[0][2]
    assert turn["thread_id"] == str(main.id)
    assert turn["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert frames[-1][1] == "done"
    assert frames[-1][2]["final_message"] == "hi there"

    run_id = UUID(turn["run_id"])
    run = await runs.get_run(run_id)
    assert run is not None
    assert str(run.status) == "completed"
    assert run.stop_reason == "responded"

    events = await runs.list_debug_events(run_id)
    types = [event.event_type for event in events]
    assert types[0] == "run_started"
    assert types[-1] == "run_finished"
    assert "thread_routed" in types
    assert "context_assembled" in types
    assert "thread_summary_updated" in types
    assert "prompt" in types
    assert "model_response" in types
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    assert all(
        (event.run_id, event.conversation_id, event.thread_id)
        == (run_id, run.conversation_id, run.thread_id)
        for event in events
    )

    # Messages persisted by the run carry the run_id.
    stored = sessions.messages[main.id]
    assert [m.role for m in stored] == [MessageRole.USER, MessageRole.ASSISTANT]
    assert all(m.run_id == run_id for m in stored)
    assert threads.updates
