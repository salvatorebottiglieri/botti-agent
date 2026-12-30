"""The notification module: mapping, wire contract, scheduled delivery, schema, ownership.

Issue #249 / #258-#259. Tests enter through the `cortex.notifications` door and
replace the database and the HTTP transport at their seams.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from cortex.events import BaseEvent
from cortex.notifications import (
    InMemoryPushSubscriptionRepository,
    Notification,
    NotificationKind,
    NotificationPublisher,
    PostgresPushSubscriptionRepository,
    notification_for_event,
)

ROOT = Path(__file__).parents[2]

GOAL_ID = "11111111-1111-1111-1111-111111111111"
SESSION_ID = "22222222-2222-2222-2222-222222222222"


def _event(event_type: str, payload: dict[str, Any]) -> BaseEvent:
    return BaseEvent.create(event_type=event_type, payload=payload, source_module="test")


def _goal_completed_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "goal_id": GOAL_ID,
        "description": "Ship the feature",
        "message": "All done",
        "iterations": 3,
        "timestamp": 1234.5,
    }
    payload.update(overrides)
    return payload


def _goal_failed_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "goal_id": GOAL_ID,
        "description": "Ship the feature",
        "error": "boom",
        "timestamp": 1234.5,
    }
    payload.update(overrides)
    return payload


def _consent_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": SESSION_ID,
        "tool_name": "shell",
        "tool_call_id": "call_1",
        "question": "Approve shell? rm -rf /tmp/x is outside the policy",
    }
    payload.update(overrides)
    return payload


class RecordingTransport(httpx.AsyncBaseTransport):
    """An httpx MockTransport stand-in that records requests and can fail."""

    def __init__(
        self,
        *,
        status_code: int = 204,
        error: Exception | None = None,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.requests: list[httpx.Request] = []
        self.status_code = status_code
        self.error = error
        self.gate = gate
        self.started = asyncio.Event()
        self.completed = asyncio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.started.set()
        if self.gate is not None:
            await self.gate.wait()
        if self.error is not None:
            raise self.error
        self.completed.set()
        return httpx.Response(self.status_code, request=request)


def _client(transport: httpx.AsyncBaseTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport)


# ─── Pure mapping: notification_for_event ──────────────────────────────────


class TestNotificationForEvent:
    def test_goal_completed_maps_to_the_goal_terminal_wire_contract(self) -> None:
        notification = notification_for_event("goal.completed", _goal_completed_payload())

        assert notification is not None
        assert notification.key == f"goal:{GOAL_ID}:completed"
        assert notification.kind is NotificationKind.GOAL_TERMINAL
        assert notification.to_wire() == {
            "kind": "goal_terminal",
            "goal_id": GOAL_ID,
            "status": "completed",
            "description": "Ship the feature",
            "message": "All done",
            "error": None,
        }

    def test_goal_failed_maps_to_the_goal_terminal_wire_contract(self) -> None:
        notification = notification_for_event("goal.failed", _goal_failed_payload())

        assert notification is not None
        assert notification.key == f"goal:{GOAL_ID}:failed"
        assert notification.kind is NotificationKind.GOAL_TERMINAL
        assert notification.to_wire() == {
            "kind": "goal_terminal",
            "goal_id": GOAL_ID,
            "status": "failed",
            "description": "Ship the feature",
            "message": None,
            "error": "boom",
        }

    def test_goal_without_description_or_message_uses_empty_and_null(self) -> None:
        notification = notification_for_event("goal.completed", {"goal_id": GOAL_ID})

        assert notification is not None
        wire = notification.to_wire()
        assert wire["description"] == ""
        assert wire["message"] is None
        assert wire["error"] is None

    def test_consent_requested_maps_to_the_consent_pending_wire_contract(self) -> None:
        notification = notification_for_event("consent.requested", _consent_payload())

        assert notification is not None
        assert notification.key == f"consent:{SESSION_ID}:call_1"
        assert notification.kind is NotificationKind.CONSENT_PENDING
        assert notification.to_wire() == {
            "kind": "consent_pending",
            "session_id": SESSION_ID,
            "tool_name": "shell",
            "tool_call_id": "call_1",
            "question": "Approve shell? rm -rf /tmp/x is outside the policy",
        }

    def test_consent_payload_has_no_answer_fields(self) -> None:
        """N-1: the consent payload is navigation only — no answer/option/action."""
        notification = notification_for_event("consent.requested", _consent_payload())

        assert notification is not None
        wire = notification.to_wire()
        for forbidden in (
            "answer",
            "option",
            "options",
            "action",
            "decision",
            "approve",
            "deny",
        ):
            assert forbidden not in wire, f"{forbidden!r} must not travel in the payload"
        assert set(wire) == {
            "kind",
            "session_id",
            "tool_name",
            "tool_call_id",
            "question",
        }

    def test_wire_payload_is_facts_not_rendered_text(self) -> None:
        """N-11: facts only — the app composes title and body."""
        notification = notification_for_event("goal.completed", _goal_completed_payload())

        assert notification is not None
        wire = notification.to_wire()
        assert "title" not in wire
        assert "body" not in wire
        assert wire["description"] == "Ship the feature"

    @pytest.mark.parametrize(
        ("event_type", "payload"),
        [
            ("goal.created", {"goal_id": GOAL_ID}),
            ("goal.completed", {}),
            ("goal.completed", {"goal_id": None}),
            ("goal.failed", {}),
            ("consent.requested", {"session_id": SESSION_ID}),
            ("consent.requested", {"tool_call_id": "call_1"}),
            ("consent.requested", {}),
            ("unknown.event", {"goal_id": GOAL_ID}),
        ],
    )
    def test_unmapped_or_incomplete_events_return_none(
        self, event_type: str, payload: dict[str, Any]
    ) -> None:
        assert notification_for_event(event_type, payload) is None


class TestNotificationModel:
    def test_to_wire_puts_kind_first_and_does_not_alias_fields(self) -> None:
        fields = {"goal_id": "g", "status": "completed"}
        notification = Notification(
            key="goal:g:completed",
            kind=NotificationKind.GOAL_TERMINAL,
            fields=fields,
        )

        wire = notification.to_wire()

        assert wire == {"kind": "goal_terminal", "goal_id": "g", "status": "completed"}
        assert list(wire)[0] == "kind"
        fields["goal_id"] = "mutated"
        assert wire["goal_id"] == "g"

    def test_kind_values_are_the_dart_contract_strings(self) -> None:
        assert NotificationKind.GOAL_TERMINAL.value == "goal_terminal"
        assert NotificationKind.CONSENT_PENDING.value == "consent_pending"


# ─── Subscription repositories ─────────────────────────────────────────────


class TestInMemoryPushSubscriptionRepository:
    @pytest.mark.asyncio
    async def test_upsert_keeps_same_id_on_repeat_and_label_when_omitted(self) -> None:
        repo = InMemoryPushSubscriptionRepository()

        first = await repo.upsert("https://ntfy.example/alice", "Pixel")
        again = await repo.upsert("https://ntfy.example/alice")

        assert again.id == first.id
        assert again.created_at == first.created_at
        assert again.updated_at >= first.updated_at
        assert again.device_label == "Pixel"
        assert await repo.list_all() == [again]

    @pytest.mark.asyncio
    async def test_upsert_replaces_the_label_when_given(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        first = await repo.upsert("https://ntfy.example/alice", "Pixel")

        updated = await repo.upsert("https://ntfy.example/alice", "Fold")

        assert updated.id == first.id
        assert updated.device_label == "Fold"

    @pytest.mark.asyncio
    async def test_remove_reports_whether_a_row_was_removed(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        first = await repo.upsert("https://ntfy.example/one")
        second = await repo.upsert("https://ntfy.example/two")

        assert await repo.remove(first.id) is True
        assert await repo.remove(first.id) is False
        assert await repo.list_all() == [second]



class TestPostgresPushSubscriptionRepository:
    @pytest.mark.asyncio
    async def test_upsert_uses_on_conflict_on_endpoint_and_returns_the_row(self) -> None:
        row = {
            "id": uuid4(),
            "endpoint": "https://ntfy.example/alice",
            "device_label": "Pixel",
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        }
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)
        session.fetchrow = AsyncMock(return_value=row)
        repo = PostgresPushSubscriptionRepository(session_factory=lambda: session)
        subscription = await repo.upsert("https://ntfy.example/alice", "Pixel")

        assert subscription.id == row["id"]
        assert subscription.endpoint == row["endpoint"]
        assert subscription.device_label == "Pixel"
        query = " ".join(session.fetchrow.await_args.args[0].split())
        assert "INSERT INTO push_subscriptions" in query
        assert "ON CONFLICT (endpoint) DO UPDATE" in query
        assert "COALESCE( EXCLUDED.device_label, push_subscriptions.device_label )" in query
        assert "updated_at = NOW()" in query
        assert "RETURNING id, endpoint, device_label, created_at, updated_at" in query
        assert session.fetchrow.await_args.args[1:] == (
            "https://ntfy.example/alice",
            "Pixel",
        )

    @pytest.mark.asyncio
    async def test_remove_reports_bool_and_list_all_maps_rows(self) -> None:
        row = {
            "id": uuid4(),
            "endpoint": "https://ntfy.example/alice",
            "device_label": None,
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "updated_at": datetime(2026, 1, 1, tzinfo=UTC),
        }
        session = MagicMock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)
        session.fetchrow = AsyncMock(side_effect=[{"?column?": 1}, None])
        session.fetch = AsyncMock(return_value=[row])
        repo = PostgresPushSubscriptionRepository(session_factory=lambda: session)
        assert await repo.remove(row["id"]) is True
        assert await repo.remove(row["id"]) is False
        listed = await repo.list_all()

        assert [s.id for s in listed] == [row["id"]]
        delete_query = " ".join(session.fetchrow.await_args_list[0].args[0].split())
        assert "DELETE FROM push_subscriptions WHERE id = $1" in delete_query
        select_query = session.fetch.await_args.args[0]
        assert "FROM push_subscriptions" in select_query
        assert "ORDER BY created_at" in select_query


# ─── Publisher ─────────────────────────────────────────────────────────────


class TestNotificationPublisher:
    @pytest.mark.asyncio
    async def test_handler_schedules_and_returns_before_the_post_completes(self) -> None:
        """N-5: handle_event never awaits the network."""
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/alice")
        gate = asyncio.Event()
        transport = RecordingTransport(gate=gate)
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            await asyncio.wait_for(
                publisher.handle_event(_event("goal.completed", _goal_completed_payload())),
                timeout=0.5,
            )
            await asyncio.wait_for(transport.started.wait(), timeout=0.5)
            assert transport.completed.is_set() is False
            gate.set()
            await publisher.idle()
            assert transport.completed.is_set() is True
        finally:
            await client.aclose()

    @pytest.mark.asyncio
    async def test_publisher_posts_the_wire_payload_once_per_endpoint(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/one")
        await repo.upsert("https://ntfy.example/two")
        transport = RecordingTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            await publisher.handle_event(_event("goal.failed", _goal_failed_payload()))
            await publisher.idle()
        finally:
            await client.aclose()

        assert sorted(str(request.url) for request in transport.requests) == [
            "https://ntfy.example/one",
            "https://ntfy.example/two",
        ]
        expected = {
            "kind": "goal_terminal",
            "goal_id": GOAL_ID,
            "status": "failed",
            "description": "Ship the feature",
            "message": None,
            "error": "boom",
        }
        for request in transport.requests:
            assert request.method == "POST"
            assert request.headers["content-type"] == "application/json"
            assert json.loads(request.content) == expected

    @pytest.mark.asyncio
    async def test_publisher_dedupes_by_key(self) -> None:
        """N-4: a repeated event key posts once per endpoint."""
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/alice")
        transport = RecordingTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)
        event = _event("consent.requested", _consent_payload())

        try:
            await publisher.handle_event(event)
            await publisher.handle_event(event)
            await publisher.idle()
        finally:
            await client.aclose()

        assert len(transport.requests) == 1

    @pytest.mark.asyncio
    async def test_empty_registry_posts_nothing(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        transport = RecordingTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            await publisher.handle_event(_event("goal.completed", _goal_completed_payload()))
            await publisher.idle()
        finally:
            await client.aclose()

        assert transport.requests == []

    @pytest.mark.asyncio
    async def test_non_2xx_is_logged_and_dropped(self, caplog: pytest.LogCaptureFixture) -> None:
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/alice")
        transport = RecordingTransport(status_code=500)
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            with caplog.at_level(logging.WARNING, logger="cortex.notifications.publisher"):
                await publisher.handle_event(
                    _event("goal.completed", _goal_completed_payload())
                )
                await publisher.idle()
        finally:
            await client.aclose()

        assert len(transport.requests) == 1
        assert any("500" in record.message for record in caplog.records), [
            record.message for record in caplog.records
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectError("connection refused"),
            httpx.ReadTimeout("timed out"),
        ],
    )
    async def test_unreachable_endpoint_is_logged_and_not_raised(
        self, caplog: pytest.LogCaptureFixture, error: Exception
    ) -> None:
        """N-5: transport errors and timeouts are logged and dropped."""
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/alice")
        transport = RecordingTransport(error=error)
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            with caplog.at_level(logging.WARNING, logger="cortex.notifications.publisher"):
                await publisher.handle_event(
                    _event("goal.completed", _goal_completed_payload())
                )
                await publisher.idle()
        finally:
            await client.aclose()

        assert len(transport.requests) == 1
        assert any(str(error) in record.message for record in caplog.records), [
            record.message for record in caplog.records
        ]

    @pytest.mark.asyncio
    async def test_one_failing_endpoint_does_not_stop_the_next(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        class FlakyTransport(httpx.AsyncBaseTransport):
            def __init__(self) -> None:
                self.urls: list[str] = []

            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                self.urls.append(str(request.url))
                if str(request.url).endswith("/bad"):
                    raise httpx.ConnectError("connection refused")
                return httpx.Response(204, request=request)

        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/bad")
        await repo.upsert("https://ntfy.example/good")
        transport = FlakyTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            with caplog.at_level(logging.WARNING, logger="cortex.notifications.publisher"):
                await publisher.handle_event(
                    _event("goal.completed", _goal_completed_payload())
                )
                await publisher.idle()
        finally:
            await client.aclose()

        assert sorted(transport.urls) == [
            "https://ntfy.example/bad",
            "https://ntfy.example/good",
        ]

    @pytest.mark.asyncio
    async def test_non_http_endpoint_is_skipped_without_a_request(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("ftp://ntfy.example/alice")
        transport = RecordingTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            await publisher.handle_event(_event("goal.completed", _goal_completed_payload()))
            await publisher.idle()
        finally:
            await client.aclose()

        assert transport.requests == []

    @pytest.mark.asyncio
    async def test_repository_read_failure_is_logged_and_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        repo = MagicMock()
        repo.list_all = AsyncMock(side_effect=RuntimeError("db down"))
        publisher = NotificationPublisher(repo)

        try:
            with caplog.at_level(logging.WARNING, logger="cortex.notifications.publisher"):
                await publisher.handle_event(
                    _event("goal.completed", _goal_completed_payload())
                )
                await publisher.idle()
        finally:
            await publisher.aclose()

        assert any("db down" in record.message for record in caplog.records)

    @pytest.mark.asyncio
    async def test_aclose_cancels_pending_deliveries(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        await repo.upsert("https://ntfy.example/alice")
        gate = asyncio.Event()
        transport = RecordingTransport(gate=gate)
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client)

        try:
            await publisher.handle_event(
                _event("goal.completed", _goal_completed_payload())
            )
            await asyncio.wait_for(transport.started.wait(), timeout=0.5)

            await publisher.aclose()
            gate.set()
            await asyncio.sleep(0)

            assert transport.completed.is_set() is False
            assert client.is_closed is False
        finally:
            await client.aclose()

    @pytest.mark.asyncio
    async def test_aclose_closes_a_client_it_created(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created: list[httpx.AsyncClient] = []

        class RecordingClient(httpx.AsyncClient):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                created.append(self)

        monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
        publisher = NotificationPublisher(InMemoryPushSubscriptionRepository())

        await publisher.aclose()

        assert len(created) == 1
        assert created[0].is_closed is True

    @pytest.mark.asyncio
    async def test_dedupe_cache_is_bounded(self) -> None:
        repo = InMemoryPushSubscriptionRepository()
        transport = RecordingTransport()
        client = _client(transport)
        publisher = NotificationPublisher(repo, client=client, max_keys=2)
        events = [
            _event(
                "goal.completed",
                _goal_completed_payload(goal_id=f"00000000-0000-0000-0000-00000000000{n}"),
            )
            for n in range(3)
        ]

        try:
            for event in events:
                await publisher.handle_event(event)
            await publisher.idle()
            # The first key was evicted (max_keys=2), so replaying it posts again;
            # the last two are still deduped.
            before = len(transport.requests)
            await publisher.handle_event(events[1])
            await publisher.handle_event(events[2])
            await publisher.idle()
            assert len(transport.requests) == before
            await publisher.handle_event(events[0])
            await publisher.idle()
        finally:
            await client.aclose()


# ─── Schema and ownership (N-10, M-1, M-3) ─────────────────────────────────

BASELINE_TABLES = {
    "api_keys",
    "bn_cpts",
    "concepts",
    "conversations",
    "debug_events",
    "evidence",
    "facts",
    "goals",
    "goal_steps",
    "loop_events",
    "messages",
    "minions",
    "queued_feedback",
    "rules",
    "rule_uses",
    "runs",
    "schema_migrations",
    "sessions",
}

_TABLE_DEF = re.compile(r"CREATE TABLE (?:IF NOT EXISTS )?([a-z_][a-z0-9_]*)", re.IGNORECASE)
_TABLE_ACCESS = re.compile(
    r"\b(?:FROM|INTO|UPDATE|TABLE|JOIN)\s+push_subscriptions\b", re.IGNORECASE
)


def test_schema_adds_only_push_subscriptions() -> None:
    """N-10: push_subscriptions is the only new table."""
    tables: set[str] = set()
    for path in sorted((ROOT / "migrations").glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        tables |= {match.group(1) for match in _TABLE_DEF.finditer(text)}

    assert tables == BASELINE_TABLES | {"push_subscriptions"}, sorted(
        tables ^ (BASELINE_TABLES | {"push_subscriptions"})
    )


def test_push_subscriptions_migration_is_additive_and_constrained() -> None:
    migration = ROOT / "migrations" / "013_push_subscriptions.sql"

    assert migration.is_file(), "013_push_subscriptions.sql is missing"
    text = migration.read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS push_subscriptions" in text
    assert "CHECK (length(endpoint) <= 2048 AND endpoint ~* '^https?://')" in text
    assert "CHECK (device_label IS NULL OR length(device_label) <= 120)" in text
    assert "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()" in text
    assert "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()" in text


def test_push_subscriptions_is_owned_by_notifications_module() -> None:
    """M-1/M-3: only cortex.notifications queries the push_subscriptions table."""
    root = ROOT / "src" / "cortex"
    owners = [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*.py"))
        if _TABLE_ACCESS.search(path.read_text(encoding="utf-8"))
    ]

    assert owners == ["notifications/repository.py"], owners
    api_queries = [
        path.relative_to(root).as_posix()
        for path in sorted((root / "api").rglob("*.py"))
        if _TABLE_ACCESS.search(path.read_text(encoding="utf-8"))
    ]
    assert api_queries == [], api_queries
    assert not _TABLE_ACCESS.search((root / "main.py").read_text(encoding="utf-8"))
