"""AgentLoop forwards run context / DebugSink and tags persisted rows with run_id (#286)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from cortex.agentic import AgentLoop, Context, Decision, RunContext
from cortex.sessions.models import Message, MessageRole
from cortex.shared.loop_events import ResponseDoneEvent


class RecordingSessionRepository:
    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []

    async def get_messages(self, session_id: UUID, limit: int = 50, before=None):
        return []

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls=None,
        tool_call_id=None,
        run_id: UUID | None = None,
    ) -> Message:
        self.added.append(
            {
                "session_id": session_id,
                "role": role,
                "content": content,
                "run_id": run_id,
            }
        )
        return Message(session_id=session_id, role=role, content=content, run_id=run_id)


class MinimalSessionRepository:
    """An older repository fake without the additive run_id parameter."""

    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []

    async def get_messages(self, session_id: UUID, limit: int = 50, before=None):
        return []

    async def add_message(
        self, session_id: UUID, role: MessageRole, content: str, **_: Any
    ) -> Message:
        self.added.append((str(role), content))
        return Message(session_id=session_id, role=role, content=content)


@pytest.mark.asyncio
async def test_stream_chat_forwards_run_context_and_debug_sink_to_context_builder():
    session_id = uuid4()
    run_context = RunContext(
        conversation_id=uuid4(), thread_id=session_id, run_id=uuid4()
    )
    sink = MagicMock()
    sink.record = MagicMock()
    repo = RecordingSessionRepository()
    builder = MagicMock()
    builder.max_messages = 20
    builder.build = AsyncMock(return_value=Context(session_id=session_id))
    reasoner = MagicMock()
    reasoner.reason = AsyncMock(return_value=Decision.respond("hi"))
    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=MagicMock(),
        session_repository=repo,
        now=lambda: 0.0,
    )

    events = [
        event
        async for event in loop.stream_chat(
            session_id,
            "hello",
            run_context=run_context,
            debug_sink=sink,
        )
    ]

    assert isinstance(events[-1], ResponseDoneEvent)
    build_kwargs = builder.build.await_args.kwargs
    assert build_kwargs["run_context"] is run_context
    assert build_kwargs["debug_sink"] is sink
    assert build_kwargs["session_id"] == session_id
    assert build_kwargs["user_message"] == "hello"

    assert [row["role"] for row in repo.added] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
    ]
    assert all(row["run_id"] == run_context.run_id for row in repo.added)


@pytest.mark.asyncio
async def test_legacy_loop_still_works_with_repository_lacking_run_id():
    session_id = uuid4()
    repo = MinimalSessionRepository()
    builder = MagicMock()
    builder.max_messages = 20
    builder.build = AsyncMock(return_value=Context(session_id=session_id))
    reasoner = MagicMock()
    reasoner.reason = AsyncMock(return_value=Decision.respond("legacy"))
    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=MagicMock(),
        session_repository=repo,
        now=lambda: 0.0,
    )

    events = [
        event
        async for event in loop.stream_chat(
            session_id, "hello", run_context=RunContext(uuid4(), session_id, uuid4())
        )
    ]

    assert isinstance(events[-1], ResponseDoneEvent)
    assert [role for role, _ in repo.added] == ["user", "assistant"]
    assert "run_context" in builder.build.await_args.kwargs
