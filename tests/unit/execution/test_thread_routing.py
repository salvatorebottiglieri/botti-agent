"""Sessionless thread routing: deterministic-first + injected topic router (#286).

Routing never breaks a turn: a missing/failing topic router falls back to the
main thread of the conversation, and every decision names source, target and
reason (the execution layer records it as ``thread_routed``).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest

from cortex.execution import ThreadRouter, TopicDecision, route_sessionless_message
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Session,
    SessionState,
    ThreadKind,
)


class FakeThreadRepository:
    def __init__(self, threads: list[Session] | None = None) -> None:
        self.threads: dict[UUID, Session] = {t.id: t for t in (threads or [])}
        self.create_calls: list[dict] = []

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
        self.create_calls.append(
            {"conversation_id": conversation_id, "kind": kind, "title": title}
        )
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
        )
        self.threads[thread.id] = thread
        return thread


class ReuseRouter:
    def __init__(self, thread_id: UUID, reason: str = "topic_router_reused") -> None:
        self.thread_id = thread_id
        self.reason = reason
        self.calls: list[tuple[UUID, str, list[Session]]] = []

    async def route(
        self, conversation_id: UUID, user_message: str, threads: list[Session]
    ) -> TopicDecision:
        self.calls.append((conversation_id, user_message, list(threads)))
        return TopicDecision(thread_id=self.thread_id, reason=self.reason)


class NewTopicRouter:
    def __init__(self, title: str) -> None:
        self.title = title

    async def route(self, conversation_id: UUID, user_message: str, threads: list[Session]):
        return TopicDecision(title=self.title, reason="topic_router_created")


class FailingRouter:
    async def route(self, conversation_id: UUID, user_message: str, threads: list[Session]):
        raise RuntimeError("topic router unavailable")


class DeterministicFakeConsentGate:
    pass


def _main_thread(conversation_id: UUID = DEFAULT_CONVERSATION_ID) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=conversation_id,
        kind=ThreadKind.MAIN,
        title="Main",
        state=SessionState.ACTIVE,
    )


def _topic_thread(conversation_id: UUID = DEFAULT_CONVERSATION_ID) -> Session:
    return Session(
        id=uuid4(),
        conversation_id=conversation_id,
        kind=ThreadKind.TOPIC,
        title="Travel",
        state=SessionState.ACTIVE,
    )


@pytest.mark.asyncio
async def test_deterministic_default_routes_to_main_without_topic_router():
    main = _main_thread()
    threads = FakeThreadRepository([main])

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "hello",
        DeterministicFakeConsentGate(),
        threads,
        None,
    )

    assert decision.conversation_id == DEFAULT_CONVERSATION_ID
    assert decision.target_thread_id == main.id
    assert decision.source_thread_id == main.id
    assert decision.created_thread is False
    assert decision.degraded is False
    assert decision.reason == "deterministic_main"
    assert threads.create_calls == []


@pytest.mark.asyncio
async def test_route_creates_main_when_the_conversation_has_none():
    threads = FakeThreadRepository([])

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "hello",
        DeterministicFakeConsentGate(),
        threads,
        None,
    )

    assert decision.target_thread.kind == ThreadKind.MAIN
    assert decision.created_thread is True
    assert threads.create_calls == [
        {"conversation_id": DEFAULT_CONVERSATION_ID, "kind": "main", "title": "Main"}
    ]


@pytest.mark.asyncio
async def test_topic_router_reuses_an_existing_topic_thread():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])
    router = ReuseRouter(topic.id, reason="same_topic")

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "continue planning the trip",
        DeterministicFakeConsentGate(),
        threads,
        router,
    )

    assert decision.target_thread_id == topic.id
    assert decision.source_thread_id == main.id
    assert decision.reason == "same_topic"
    assert decision.created_thread is False
    assert decision.degraded is False
    assert threads.create_calls == []
    # The router saw the conversation's open threads including main + topic.
    assert {t.id for t in router.calls[0][2]} == {main.id, topic.id}


@pytest.mark.asyncio
async def test_topic_router_creates_a_titled_topic_thread():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    router = NewTopicRouter(title="Trip planning")

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "help me plan a trip",
        DeterministicFakeConsentGate(),
        threads,
        router,
    )

    assert decision.target_thread.kind == ThreadKind.TOPIC
    assert decision.target_thread.title == "Trip planning"
    assert decision.created_thread is True
    assert decision.reason == "topic_router_created"
    assert decision.target_thread_id != main.id
    assert threads.create_calls == [
        {
            "conversation_id": DEFAULT_CONVERSATION_ID,
            "kind": "topic",
            "title": "Trip planning",
        }
    ]


@pytest.mark.asyncio
async def test_topic_router_returns_a_thread_instance():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])

    class ThreadReturningRouter:
        async def route(self, conversation_id, user_message, threads):
            return topic

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "continue",
        DeterministicFakeConsentGate(),
        threads,
        ThreadReturningRouter(),
    )

    assert decision.target_thread_id == topic.id


@pytest.mark.asyncio
async def test_topic_router_failure_falls_back_to_main_degraded():
    main = _main_thread()
    threads = FakeThreadRepository([main])

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "ambiguous message",
        DeterministicFakeConsentGate(),
        threads,
        FailingRouter(),
    )

    assert decision.target_thread_id == main.id
    assert decision.source_thread_id == main.id
    assert decision.degraded is True
    assert "fallback" in decision.reason or "failed" in decision.reason
    assert threads.create_calls == []


@pytest.mark.asyncio
async def test_topic_router_returning_unknown_thread_falls_back_to_main():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    router = ReuseRouter(uuid4(), reason="bogus")

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "hello",
        DeterministicFakeConsentGate(),
        threads,
        router,
    )

    assert decision.target_thread_id == main.id
    assert decision.degraded is True


@pytest.mark.asyncio
async def test_thread_router_wrapper_delegates_and_serializes_event_payload():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])
    router = ThreadRouter(
        threads, consent_gate=DeterministicFakeConsentGate(), topic_router=ReuseRouter(topic.id)
    )

    decision = await router.route(DEFAULT_CONVERSATION_ID, "topic message")

    assert decision.target_thread_id == topic.id
    payload = decision.to_event_payload()
    assert payload["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert payload["source_thread_id"] == str(main.id)
    assert payload["target_thread_id"] == str(topic.id)
    assert payload["reason"] == "topic_router_reused"
    assert payload["degraded"] is False
    assert payload["created_thread"] is False


class PendingConsentGate:
    """Minimal gate double: pending consents keyed by thread id."""

    def __init__(self, pendings: dict[UUID, Any] | None = None) -> None:
        self.pendings = dict(pendings or {})
        self.pending_calls: list[UUID] = []

    def pending_consent(self, session_id: UUID) -> Any:
        self.pending_calls.append(session_id)
        return self.pendings.get(session_id)

    async def resolve_consent(self, session_id: UUID, decision: Any) -> None:
        return None


class FakeRunRepository:
    def __init__(self, runs: list[Any] | None = None) -> None:
        self.runs = list(runs or [])

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Any]:
        matches = [
            run
            for run in self.runs
            if (thread_id is None or run.thread_id == thread_id)
            and (conversation_id is None or run.conversation_id == conversation_id)
        ]
        matches.sort(key=lambda run: run.created_at, reverse=True)
        return matches[:limit]


def _pending(thread_id: UUID, *, expires_at: float = 1000.0) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        session_id=thread_id,
        call=SimpleNamespace(id="call_1", name="shell", arguments={}),
        question="Approve shell?",
        expires_at=expires_at,
    )


def _run(
    thread_id: UUID,
    *,
    stop_reason: str | None,
    created_at: Any = None,
    conversation_id: UUID = DEFAULT_CONVERSATION_ID,
) -> Any:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    return SimpleNamespace(
        id=uuid4(),
        thread_id=thread_id,
        conversation_id=conversation_id,
        kind="chat",
        status="completed",
        stop_reason=stop_reason,
        metadata={},
        created_at=created_at or datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_consent_reply_routes_to_owning_thread_before_topic_router():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])
    gate = PendingConsentGate({topic.id: _pending(topic.id)})

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "approve",
        gate,
        threads,
        FailingRouter(),
    )

    assert decision.target_thread_id == topic.id
    assert decision.source_thread_id == main.id
    assert decision.degraded is False
    assert "consent" in decision.reason
    assert threads.create_calls == []


@pytest.mark.asyncio
async def test_consent_reply_without_pending_falls_through_to_deterministic_main():
    main = _main_thread()
    threads = FakeThreadRepository([main])
    gate = PendingConsentGate({})

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "approve",
        gate,
        threads,
        None,
    )

    assert decision.target_thread_id == main.id
    assert decision.reason == "deterministic_main"
    assert gate.pending_calls == [main.id]


@pytest.mark.asyncio
async def test_ask_user_reply_routes_to_thread_whose_latest_run_waits():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])
    runs = FakeRunRepository(
        [
            _run(main.id, stop_reason="responded"),
            _run(topic.id, stop_reason="ask_user"),
        ]
    )

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "option A",
        DeterministicFakeConsentGate(),
        threads,
        ReuseRouter(main.id),
        run_repository=runs,
    )

    assert decision.target_thread_id == topic.id
    assert decision.source_thread_id == main.id
    assert "ask_user" in decision.reason
    assert decision.degraded is False


@pytest.mark.asyncio
async def test_pending_consent_precedes_an_ask_user_wait():
    main = _main_thread()
    topic = _topic_thread()
    legacy = Session(
        id=uuid4(),
        conversation_id=DEFAULT_CONVERSATION_ID,
        kind=ThreadKind.LEGACY,
        title="Legacy",
        state=SessionState.ACTIVE,
    )
    threads = FakeThreadRepository([main, topic, legacy])
    gate = PendingConsentGate({legacy.id: _pending(legacy.id)})
    runs = FakeRunRepository([_run(topic.id, stop_reason="ask_user")])

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "deny",
        gate,
        threads,
        ReuseRouter(main.id),
        run_repository=runs,
    )

    assert decision.target_thread_id == legacy.id
    assert "consent" in decision.reason


@pytest.mark.asyncio
async def test_ask_user_wait_is_ignored_once_a_newer_run_answered_it():
    main = _main_thread()
    topic = _topic_thread()
    threads = FakeThreadRepository([main, topic])
    from datetime import UTC, datetime

    runs = FakeRunRepository(
        [
            _run(
                topic.id,
                stop_reason="ask_user",
                created_at=datetime(2026, 12, 29, 9, 0, tzinfo=UTC),
            ),
            _run(
                topic.id,
                stop_reason="responded",
                created_at=datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
            ),
        ]
    )

    decision = await route_sessionless_message(
        DEFAULT_CONVERSATION_ID,
        "another topic",
        DeterministicFakeConsentGate(),
        threads,
        None,
        run_repository=runs,
    )

    assert decision.target_thread_id == main.id
    assert decision.reason == "deterministic_main"
