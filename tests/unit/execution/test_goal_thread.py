"""Goal and background hidden thread/run wiring and main-thread report turn (#287).

The seam is ``ExecutionModule`` over a fake thread/session store, a fake agent
loop and the in-memory ``ObservabilityService``. A goal and a background run
must each own a hidden thread and a linked Run, execute there instead of an
anonymous session, and append one assistant report turn to the ``main`` thread
on termination while the internal transcript stays hidden from the conversation
and available through the thread/messages store for debug.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from cortex.agentic import AgentLoop, Decision
from cortex.agentic.models import Context, GoalResult, MaxIterationsError
from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_thread_repository
from cortex.execution import ExecutionModule
from cortex.goals import InMemoryGoalRepository
from cortex.goals.models import Goal, GoalStatus
from cortex.main import create_app
from cortex.observability import ObservabilityService, RunStatus
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    ConversationMessage,
    ConversationPage,
    ConversationTurn,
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
from tests.unit.observability.fakes import InMemoryRunRepository

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
VISIBLE_KINDS = frozenset({"main", "topic", "legacy"})


class FakeThreadRepository:
    """Thread + message store with a visible conversation projection."""

    def __init__(self, threads: list[Session] | None = None) -> None:
        self.threads: dict[UUID, Session] = {t.id: t for t in threads or []}
        self.messages: dict[UUID, list[Message]] = {}
        self.create_calls: list[dict] = []
        self._clock = 0

    async def get_default_conversation(self) -> Conversation:
        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        return self.threads.get(thread_id)

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Session]:
        return [
            t
            for t in self.threads.values()
            if t.conversation_id == conversation_id
            and str(t.kind) in VISIBLE_KINDS
            and str(t.state) != "ended"
        ]

    async def list_threads(self, conversation_id: UUID) -> list[Session]:
        return [t for t in self.threads.values() if t.conversation_id == conversation_id]

    async def create_thread(self, conversation_id: UUID, *, kind: str, title: str = "") -> Session:
        self.create_calls.append({"conversation_id": conversation_id, "kind": kind, "title": title})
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

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls=None,
        tool_call_id=None,
        run_id: UUID | None = None,
    ) -> Message:
        self._clock += 1
        message = Message(
            id=uuid4(),
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
            run_id=run_id,
            created_at=NOW + timedelta(seconds=self._clock),
        )
        self.messages.setdefault(session_id, []).append(message)
        return message

    async def latest_run_id(self, thread_id: UUID) -> UUID | None:
        for message in reversed(self.messages.get(thread_id, [])):
            if message.run_id is not None:
                return message.run_id
        return None

    async def conversation_turns(
        self,
        conversation_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ConversationPage:
        turns: list[ConversationTurn] = []
        for thread in self.threads.values():
            if thread.conversation_id != conversation_id:
                continue
            if str(thread.kind) not in VISIBLE_KINDS:
                continue
            grouped: dict[UUID | None, list[Message]] = {}
            for message in self.messages.get(thread.id, []):
                grouped.setdefault(message.run_id, []).append(message)
            for run_id, messages in grouped.items():
                turns.append(
                    ConversationTurn(
                        thread_id=thread.id,
                        run_id=run_id,
                        thread_kind=thread.kind,
                        started_at=messages[0].created_at,
                        messages=[
                            ConversationMessage(
                                id=m.id,
                                role=m.role,
                                content=m.content,
                                tool_calls=m.tool_calls,
                                tool_call_id=m.tool_call_id,
                                created_at=m.created_at,
                            )
                            for m in messages
                        ],
                    )
                )
        turns.sort(key=lambda turn: turn.started_at)
        return ConversationPage(
            conversation=Conversation(id=conversation_id),
            turns=turns[:limit],
            next_before=None,
        )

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


class RecordingGoalLoop:
    """Fake AgentLoop recording the goal thread and writing an internal turn."""

    def __init__(
        self,
        threads: FakeThreadRepository,
        *,
        result: GoalResult | None = None,
        exc: Exception | None = None,
    ) -> None:
        self._threads = threads
        self._result = result
        self._exc = exc
        self.calls: list[dict] = []
        self.create_calls = 0

    @property
    def session_repository(self):
        return self._threads

    async def run_goal(
        self,
        goal_id: UUID,
        description: str,
        *,
        max_iterations: int | None = None,
        session_id: UUID | None = None,
        run_context=None,
        debug_sink=None,
    ) -> GoalResult:
        self.calls.append(
            {
                "goal_id": goal_id,
                "description": description,
                "max_iterations": max_iterations,
                "session_id": session_id,
                "run_context": run_context,
                "debug_sink": debug_sink,
            }
        )
        if session_id is not None:
            await self._threads.add_message(
                session_id,
                MessageRole.ASSISTANT,
                f"INTERNAL_GOAL_SECRET forced tool step for {description}",
                run_id=run_context.run_id if run_context else None,
            )
        if self._exc is not None:
            raise self._exc
        return self._result or GoalResult(
            goal_id=goal_id,
            success=True,
            message="Found 3 TODOs in 2 files",
            iterations=3,
            steps_completed=["grep", "file_read"],
        )


class RecordingChatLoop:
    """Fake AgentLoop for background work: persists an internal transcript."""

    def __init__(self, threads: FakeThreadRepository, reply: str = "Background result") -> None:
        self._threads = threads
        self._reply = reply
        self.calls: list[dict] = []

    @property
    def session_repository(self):
        return self._threads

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
        run_id = run_context.run_id if run_context else None
        await self._threads.add_message(
            session_id,
            MessageRole.USER,
            user_message,
            run_id=run_id,
        )
        await self._threads.add_message(
            session_id,
            MessageRole.ASSISTANT,
            "INTERNAL_BG_SECRET raw background transcript",
            run_id=run_id,
        )
        yield TextDeltaEvent(session_id, delta=self._reply)
        yield ResponseDoneEvent(
            session_id,
            message=self._reply,
            tools_used=[],
            iterations=1,
            latency_ms=4.0,
        )


def _main(conversation_id: UUID = DEFAULT_CONVERSATION_ID) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
        created_at=NOW,
        last_activity_at=NOW,
    )


def _module(loop, threads, run_repository=None):
    run_repository = run_repository or InMemoryRunRepository()
    observability = ObservabilityService(repository=run_repository)
    module = ExecutionModule(
        agent_loop=loop,
        goal_repository=InMemoryGoalRepository(),
        observability_service=observability,
        thread_repository=threads,
    )
    return module, run_repository


async def _drain(tasks) -> None:
    pending = list(tasks)
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _all_runs(run_repository: InMemoryRunRepository, kind: str):
    return [run for run in run_repository.runs.values() if str(run.kind) == kind]


@pytest.mark.asyncio
async def test_ensure_goal_thread_creates_hidden_goal_thread_linked_to_conversation():
    from cortex.execution import ensure_goal_thread

    threads = FakeThreadRepository([_main()])
    goal = Goal(id=uuid4(), description="Find leftover TODOs")

    thread = await ensure_goal_thread(threads, DEFAULT_CONVERSATION_ID, goal)

    assert thread.kind == ThreadKind.GOAL
    assert thread.conversation_id == DEFAULT_CONVERSATION_ID
    assert "Find leftover TODOs" in thread.title
    assert threads.create_calls == [
        {
            "conversation_id": DEFAULT_CONVERSATION_ID,
            "kind": "goal",
            "title": thread.title,
        }
    ]
    assert threads.threads[thread.id].state != "ended"


@pytest.mark.asyncio
async def test_goal_creates_linked_thread_and_run_and_executes_in_goal_thread():
    """I13: a goal creates a linked goal thread/run and executes there."""
    main = _main()
    threads = FakeThreadRepository([main])
    loop = RecordingGoalLoop(threads)
    module, run_repository = _module(loop, threads)

    goal = await module.create_goal(description="Find TODOs")

    goal_threads = [t for t in threads.threads.values() if str(t.kind) == "goal"]
    assert len(goal_threads) == 1
    goal_thread = goal_threads[0]
    assert goal_thread.conversation_id == DEFAULT_CONVERSATION_ID
    assert "Find TODOs" in goal_thread.title

    await _drain(module._goal_tasks)

    goal_runs = _all_runs(run_repository, "goal")
    assert len(goal_runs) == 1
    run = goal_runs[0]
    assert run.goal_id == goal.id
    assert run.thread_id == goal_thread.id
    assert run.conversation_id == DEFAULT_CONVERSATION_ID
    assert run.status == RunStatus.COMPLETED
    assert run.stop_reason == "responded"

    assert len(loop.calls) == 1
    assert loop.calls[0]["session_id"] == goal_thread.id
    assert loop.calls[0]["goal_id"] == goal.id

    # The internal transcript lives only in the hidden goal thread.
    internal = threads.messages[goal_thread.id]
    assert any("INTERNAL_GOAL_SECRET" in message.content for message in internal)

    # One assistant report turn lands on main with goal/thread/run ids.
    main_messages = threads.messages[main.id]
    assert len(main_messages) == 1
    report = main_messages[0]
    assert report.role == MessageRole.ASSISTANT
    assert report.run_id == run.id
    assert "Found 3 TODOs in 2 files" in report.content
    assert str(goal.id) in report.content
    assert str(goal_thread.id) in report.content
    assert str(run.id) in report.content
    # The goal API shape/state is unchanged.
    fetched = await module.get_goal(goal.id)
    assert fetched.status == GoalStatus.COMPLETED
    assert (await module.get_goal_result(goal.id)).message == "Found 3 TODOs in 2 files"
    assert len(loop.calls) == 1  # report does not re-run the LLM


@pytest.mark.asyncio
async def test_goal_report_surfaces_and_internal_transcript_stays_hidden_in_conversation():
    """I14: report lands in GET /conversation; hidden goal transcript does not."""
    main = _main()
    threads = FakeThreadRepository([main])
    loop = RecordingGoalLoop(threads)
    module, run_repository = _module(loop, threads)
    goal = await module.create_goal(description="Audit billing")
    await _drain(module._goal_tasks)
    goal_thread = next(t for t in threads.threads.values() if str(t.kind) == "goal")
    run = _all_runs(run_repository, "goal")[0]

    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()
    app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_thread_repository] = lambda: threads
    client = TestClient(app)

    response = client.get("/conversation", headers=AUTH_HEADERS)

    assert response.status_code == 200, response.text
    body = response.json()
    serialized = str(body)
    assert "INTERNAL_GOAL_SECRET" not in serialized
    visible_turns = body["turns"]
    report_turns = [turn for turn in visible_turns if turn["thread_id"] == str(main.id)]
    assert len(report_turns) == 1
    report_turn = report_turns[0]
    assert report_turn["thread_kind"] == "main"
    assert report_turn["run_id"] == str(run.id)
    assert len(report_turn["messages"]) == 1
    message = report_turn["messages"][0]
    assert message["role"] == "assistant"
    assert "Found 3 TODOs in 2 files" in message["content"]
    assert str(goal.id) in message["content"]
    assert str(goal_thread.id) in message["content"]
    assert str(run.id) in message["content"]
    # The hidden goal thread remains inspectable for debug in the store.
    assert goal_thread.id in threads.messages
    assert any("INTERNAL_GOAL_SECRET" in m.content for m in threads.messages[goal_thread.id])


@pytest.mark.asyncio
async def test_failed_goal_finishes_run_failed_and_still_reports_to_main():
    main = _main()
    threads = FakeThreadRepository([main])
    loop = RecordingGoalLoop(threads, exc=MaxIterationsError(3))
    module, run_repository = _module(loop, threads)
    goal = await module.create_goal(description="Long task")
    await _drain(module._goal_tasks)

    run = _all_runs(run_repository, "goal")[0]
    assert run.status == RunStatus.FAILED
    assert run.stop_reason == "max_iterations"
    report = threads.messages[main.id][0]
    assert report.role == MessageRole.ASSISTANT
    assert str(goal.id) in report.content
    assert "maximum iterations" in report.content.lower()
    assert run.id == report.run_id


@pytest.mark.asyncio
async def test_background_run_seam_creates_hidden_thread_run_and_report_turn():
    """Background seam: hidden thread/run linked to the Conversation + report."""
    main = _main()
    threads = FakeThreadRepository([main])
    loop = RecordingChatLoop(threads)
    module, run_repository = _module(loop, threads)

    assert callable(getattr(module, "start_background_run", None))
    run = await module.start_background_run(description="Synchronise notes", max_iterations=4)
    await _drain(module._background_tasks)

    background_threads = [t for t in threads.threads.values() if str(t.kind) == "background"]
    assert len(background_threads) == 1
    background_thread = background_threads[0]
    assert background_thread.conversation_id == DEFAULT_CONVERSATION_ID
    assert "Synchronise notes" in background_thread.title

    assert str(run.kind) == "background"
    assert run.conversation_id == DEFAULT_CONVERSATION_ID
    assert run.thread_id == background_thread.id
    stored_run = await run_repository.get_run(run.id)
    assert stored_run is not None
    assert str(stored_run.status) == "completed"

    assert len(loop.calls) == 1
    assert loop.calls[0]["session_id"] == background_thread.id
    assert loop.calls[0]["max_iterations"] == 4

    internal = threads.messages[background_thread.id]
    assert any("INTERNAL_BG_SECRET" in message.content for message in internal)

    main_messages = threads.messages[main.id]
    assert len(main_messages) == 1
    report = main_messages[0]
    assert report.role == MessageRole.ASSISTANT
    assert report.run_id == run.id
    assert "Background result" in report.content
    assert str(background_thread.id) in report.content
    assert str(run.id) in report.content

    # GET /conversation shows the report, never the hidden background transcript.
    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()
    app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_thread_repository] = lambda: threads
    client = TestClient(app)
    response = client.get("/conversation", headers=AUTH_HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "INTERNAL_BG_SECRET" not in str(body)
    main_turns = [t for t in body["turns"] if t["thread_id"] == str(main.id)]
    assert len(main_turns) == 1
    assert main_turns[0]["messages"][0]["role"] == "assistant"
    assert "Background result" in main_turns[0]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_agent_loop_run_goal_uses_the_given_thread_without_creating_a_session():
    """Goal mode must not fall back to the anonymous ``uuid4()`` session."""
    goal_id = uuid4()
    thread_id = uuid4()
    repo = MagicMock()
    repo.create = AsyncMock()
    repo.update_state = AsyncMock()
    repo.add_message = AsyncMock(return_value=MagicMock())

    builder = MagicMock()
    builder.build = AsyncMock(return_value=Context(session_id=thread_id))
    reasoner = MagicMock()
    reasoner.reason = AsyncMock(return_value=Decision.respond("Done"))
    executor = MagicMock()
    loop = AgentLoop(
        context_builder=builder,
        reasoner=reasoner,
        executor=executor,
        session_repository=repo,
    )

    result = await loop.run_goal(
        goal_id,
        "Clean up files",
        session_id=thread_id,
    )

    assert result.success is True
    repo.create.assert_not_awaited()
    repo.update_state.assert_not_awaited()
    build_kwargs = builder.build.await_args.kwargs
    assert build_kwargs["session_id"] == thread_id
    assert build_kwargs["mode"].value == "goal"


@pytest.mark.asyncio
async def test_ensure_goal_thread_reuses_the_goal_thread_and_separates_two_goals():
    from cortex.execution import ensure_goal_thread

    threads = FakeThreadRepository([_main()])
    first = Goal(id=uuid4(), description="Audit billing")
    second = Goal(id=uuid4(), description="Audit billing")

    first_thread = await ensure_goal_thread(threads, DEFAULT_CONVERSATION_ID, first)
    again = await ensure_goal_thread(threads, DEFAULT_CONVERSATION_ID, first)
    second_thread = await ensure_goal_thread(threads, DEFAULT_CONVERSATION_ID, second)

    assert again.id == first_thread.id
    assert second_thread.id != first_thread.id
    assert len([t for t in threads.threads.values() if str(t.kind) == "goal"]) == 2
    assert len(threads.create_calls) == 2
