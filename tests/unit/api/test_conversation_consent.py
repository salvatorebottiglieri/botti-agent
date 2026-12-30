"""Conversation-level pending consent and consent-reply routing (#287).

The route seam is the real FastAPI app over a fake thread repository and a fake
``ConsentGate``; the routing seam drives ``route_sessionless_message`` and a real
``AgentLoop`` through ``ExecutionModule`` so an approval re-issues the exact
call once and a deny/expiry never executes it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from cortex.agentic import AgentLoop, Decision
from cortex.agentic.models import Context
from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_consent_gate, get_thread_repository
from cortex.execution import ExecutionModule, route_sessionless_message
from cortex.goals import InMemoryGoalRepository
from cortex.main import create_app
from cortex.observability import ObservabilityService
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    Session,
    SessionState,
    ThreadKind,
)
from cortex.shared.access import (
    CONSENT_OPTIONS,
    ConsentDecision,
)
from cortex.tools import PendingConsent, ToolCall, ToolResult
from tests.unit.observability.fakes import InMemoryRunRepository

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


class FakeThreadRepository:
    def __init__(self, threads: list[Session] | None = None, run_ids=None) -> None:
        self.threads: dict[UUID, Session] = {t.id: t for t in threads or []}
        self.run_ids: dict[UUID, UUID] = run_ids or {}

    async def get_default_conversation(self) -> Conversation:
        return Conversation(id=DEFAULT_CONVERSATION_ID)

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        return self.threads.get(thread_id)

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Session]:
        return [
            t
            for t in self.threads.values()
            if t.conversation_id == conversation_id
            and str(t.kind) in ("main", "topic", "legacy")
            and str(t.state) != "ended"
        ]

    async def list_threads(self, conversation_id: UUID) -> list[Session]:
        return [t for t in self.threads.values() if t.conversation_id == conversation_id]

    async def get_message_thread(self, session_id: UUID) -> Session | None:
        return self.threads.get(session_id)

    async def latest_run_id(self, thread_id: UUID) -> UUID | None:
        return self.run_ids.get(thread_id)

    async def create_thread(self, conversation_id: UUID, *, kind: str, title: str = "") -> Session:
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
        )
        self.threads[thread.id] = thread
        return thread


class FakeGate:
    """A pending consent gate keyed by thread id."""

    def __init__(self, pendings: dict[UUID, PendingConsent] | None = None) -> None:
        self.pendings = dict(pendings or {})
        self.pending_calls: list[UUID] = []
        self.resolve_calls: list[tuple[UUID, ConsentDecision]] = []
        self.resolve_result: ToolResult | None = None
        self.resolve_returns_none = False

    def pending_consent(self, session_id: UUID) -> PendingConsent | None:
        self.pending_calls.append(session_id)
        return self.pendings.get(session_id)

    async def resolve_consent(self, session_id: UUID, decision: ConsentDecision):
        self.resolve_calls.append((session_id, decision))
        if self.resolve_returns_none:
            return None
        return self.resolve_result


def _thread(kind: ThreadKind = ThreadKind.MAIN, title: str | None = None) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=kind,
        title=title if title is not None else str(kind),
        state=SessionState.ACTIVE,
        created_at=NOW,
        last_activity_at=NOW,
    )


def _pending(thread_id: UUID, *, expires_at: float, call_id: str = "call_1") -> PendingConsent:
    return PendingConsent(
        session_id=thread_id,
        call=ToolCall(id=call_id, name="shell", arguments={"command": "ls"}),
        question="Approve shell? ls",
        expires_at=expires_at,
    )


def build_client(thread_repo, gate, *, authenticate: bool = True) -> TestClient:
    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()
    if authenticate:
        app.dependency_overrides[get_api_key] = lambda: "dummy-key"
    app.dependency_overrides[get_thread_repository] = lambda: thread_repo
    app.dependency_overrides[get_consent_gate] = lambda: gate
    return TestClient(app)


class TestConversationPendingConsentRoute:
    def test_requires_a_bearer_token_and_never_reads_the_gate(self):
        thread = _thread()
        gate = FakeGate({thread.id: _pending(thread.id, expires_at=1000.0)})
        client = build_client(FakeThreadRepository([thread]), gate, authenticate=False)

        missing = client.get("/conversation/pending-consent")
        bad = client.get(
            "/conversation/pending-consent",
            headers={"Authorization": "Bearer wrong"},
        )

        assert missing.status_code == 401, missing.text
        assert bad.status_code == 401, bad.text
        assert gate.pending_calls == []

    def test_returns_the_earliest_answerable_pending_in_exact_shape(self):
        main, early, late = (
            _thread(ThreadKind.MAIN),
            _thread(ThreadKind.TOPIC, "Early"),
            _thread(ThreadKind.LEGACY, "Late"),
        )
        run_id = uuid4()
        thread_repo = FakeThreadRepository([main, early, late], {early.id: run_id})
        gate = FakeGate(
            {
                late.id: _pending(late.id, expires_at=2000.0, call_id="late"),
                early.id: _pending(early.id, expires_at=500.0, call_id="early"),
            }
        )
        client = build_client(thread_repo, gate)

        response = client.get("/conversation/pending-consent", headers=AUTH_HEADERS)

        assert response.status_code == 200, response.text
        assert response.json() == {
            "conversation_id": str(DEFAULT_CONVERSATION_ID),
            "thread_id": str(early.id),
            "session_id": str(early.id),
            "run_id": str(run_id),
            "tool_name": "shell",
            "tool_call_id": "early",
            "question": "Approve shell? ls",
            "options": list(CONSENT_OPTIONS),
        }
        # Read-only: never resolves or mutates the gate.
        assert gate.resolve_calls == []
        assert gate.pendings[early.id].call.id == "early"

    def test_returns_404_when_none_expired_or_disabled(self):
        thread = _thread()
        for gate in (FakeGate({}), None):
            client = build_client(FakeThreadRepository([thread]), gate)
            response = client.get("/conversation/pending-consent", headers=AUTH_HEADERS)
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == {
                "error": "not_found",
                "detail": "No pending consent",
            }

        # Expired pending reads as None from the gate -> 404.
        expired_gate = FakeGate({})
        client = build_client(FakeThreadRepository([thread]), expired_gate)
        response = client.get("/conversation/pending-consent", headers=AUTH_HEADERS)
        assert response.status_code == 404
        assert expired_gate.resolve_calls == []

    def test_ignores_pending_consent_on_a_hidden_thread(self):
        main, goal = _thread(ThreadKind.MAIN), _thread(ThreadKind.GOAL, "Hidden")
        # Fake thread repo's interactive list excludes goal; gate has a pending on it.
        gate = FakeGate({goal.id: _pending(goal.id, expires_at=1.0)})
        client = build_client(FakeThreadRepository([main, goal]), gate)

        response = client.get("/conversation/pending-consent", headers=AUTH_HEADERS)

        assert response.status_code == 404, response.text
        assert gate.resolve_calls == []


class TestConsentReplyRouting:
    @pytest.mark.asyncio
    async def test_consent_reply_routes_to_owning_thread_before_topic_router(self):
        main, topic = _thread(ThreadKind.MAIN), _thread(ThreadKind.TOPIC)
        threads = FakeThreadRepository([main, topic])
        gate = FakeGate({topic.id: _pending(topic.id, expires_at=999.0)})

        class FailingRouter:
            async def route(self, conversation_id, user_message, threads):
                raise AssertionError("topic router must not run for a consent answer")

        decision = await route_sessionless_message(
            DEFAULT_CONVERSATION_ID,
            "deny",
            gate,
            threads,
            FailingRouter(),
        )

        assert decision.target_thread_id == topic.id
        assert decision.degraded is False
        assert "consent" in decision.reason
        assert decision.source_thread_id == main.id

    @pytest.mark.asyncio
    async def test_consent_answer_route_through_real_loop_approves_once_and_denies_never_executes(
        self,
    ):
        main, topic = _thread(ThreadKind.MAIN), _thread(ThreadKind.TOPIC)
        threads = FakeThreadRepository([main, topic])
        call = ToolCall(id="call_1", name="shell", arguments={"command": "ls"})
        pending = _pending(topic.id, expires_at=999.0, call_id=call.id)
        pending = PendingConsent(
            session_id=topic.id,
            call=call,
            question=pending.question,
            expires_at=pending.expires_at,
        )
        gate = FakeGate({topic.id: pending})
        gate.resolve_result = ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=True,
            output="approved output",
            execution_time_ms=2.0,
        )

        builder = MagicMock()
        builder.max_messages = 20
        seen_sessions: list[UUID] = []

        async def build(session_id, user_message, mode, **kwargs):
            seen_sessions.append(session_id)
            return Context(session_id=session_id)

        builder.build = AsyncMock(side_effect=build)
        reasoner = MagicMock()
        reasoner.reason = AsyncMock(return_value=Decision.respond("Done."))
        executor = MagicMock()
        executor.execute_single = AsyncMock()
        session_repo = MagicMock()
        session_repo.get_messages = AsyncMock(return_value=[])
        session_repo.add_message = AsyncMock(return_value=MagicMock())
        loop = AgentLoop(
            context_builder=builder,
            reasoner=reasoner,
            executor=executor,
            session_repository=session_repo,
            consent_gate=gate,
        )
        run_repository = InMemoryRunRepository()
        module = ExecutionModule(
            agent_loop=loop,
            goal_repository=InMemoryGoalRepository(),
            observability_service=ObservabilityService(repository=run_repository),
            thread_repository=threads,
            consent_gate=gate,
        )

        stream = await module.start_sessionless_turn(user_message="approve", stream=False)
        frames = [frame async for frame in stream.frames]

        assert frames[0].data["thread_id"] == str(topic.id)
        assert frames[-1].event == "done"
        assert gate.resolve_calls == [(topic.id, ConsentDecision.APPROVE)]
        assert seen_sessions == [topic.id]
        executor.execute_single.assert_not_awaited()
        run = await run_repository.get_run(UUID(frames[0].data["run_id"]))
        assert run is not None and str(run.status) == "completed"

        # Deny routes to the owning thread too and never executes the call.
        deny_call = ToolCall(id="call_2", name="shell", arguments={"command": "rm"})
        deny_pending = PendingConsent(
            session_id=topic.id,
            call=deny_call,
            question="Approve shell? rm",
            expires_at=999.0,
        )
        deny_gate = FakeGate({topic.id: deny_pending})
        deny_gate.resolve_result = ToolResult(
            tool_call_id=deny_call.id,
            tool_name=deny_call.name,
            success=False,
            error="permission denied: you denied the pending call",
        )
        deny_loop = AgentLoop(
            context_builder=builder,
            reasoner=reasoner,
            executor=executor,
            session_repository=session_repo,
            consent_gate=deny_gate,
        )
        deny_module = ExecutionModule(
            agent_loop=deny_loop,
            goal_repository=InMemoryGoalRepository(),
            observability_service=ObservabilityService(repository=InMemoryRunRepository()),
            thread_repository=threads,
            consent_gate=deny_gate,
        )

        deny_stream = await deny_module.start_sessionless_turn(user_message="deny", stream=False)
        deny_frames = [frame async for frame in deny_stream.frames]

        assert deny_frames[0].data["thread_id"] == str(topic.id)
        assert deny_gate.resolve_calls == [(topic.id, ConsentDecision.DENY)]
        executor.execute_single.assert_not_awaited()

        # Expired pending: not answerable, never executes.
        expired_gate = FakeGate({})
        expired_gate.resolve_returns_none = True
        expired_loop = AgentLoop(
            context_builder=builder,
            reasoner=reasoner,
            executor=executor,
            session_repository=session_repo,
            consent_gate=expired_gate,
        )
        expired_module = ExecutionModule(
            agent_loop=expired_loop,
            goal_repository=InMemoryGoalRepository(),
            observability_service=ObservabilityService(repository=InMemoryRunRepository()),
            thread_repository=threads,
            consent_gate=expired_gate,
        )
        expired_stream = await expired_module.start_sessionless_turn(
            user_message="approve", stream=False
        )
        expired_frames = [frame async for frame in expired_stream.frames]

        assert expired_frames[-1].event == "done"
        # An expired pending is not answerable, so it never routes as a consent
        # owner and no call is executed.
        assert all(sid != topic.id for sid, _decision in expired_gate.resolve_calls)
        assert executor.execute_single.assert_not_awaited() is None
