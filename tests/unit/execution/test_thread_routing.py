"""Sessionless thread routing: deterministic-first + injected topic router (#286).

Routing never breaks a turn: a missing/failing topic router falls back to the
main thread of the conversation, and every decision names source, target and
reason (the execution layer records it as ``thread_routed``).
"""

from __future__ import annotations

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
