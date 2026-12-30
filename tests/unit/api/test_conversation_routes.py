"""Route-level tests for GET /conversation (#285).

The app is the real FastAPI app; only the auth dependency, the thread
repository and (for the legacy compatibility test) the session repository are
overridden. The route must return the one conversation identity and its
visible turns, paginated, without any session list.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import Header, HTTPException
from fastapi.testclient import TestClient

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_session_repository
from cortex.main import create_app
from cortex.sessions.models import Session, SessionState

AUTH_HEADERS = {"Authorization": "Bearer dummy-key"}
FIXED_NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
DEFAULT_CONVERSATION_ID = UUID("00000000-0000-0000-0000-000000000001")


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _message(
    content: str,
    *,
    role: str = "user",
    message_id: UUID | None = None,
    created_at: datetime = FIXED_NOW,
    tool_calls: list[dict] | None = None,
    tool_call_id: str | None = None,
):
    return SimpleNamespace(
        id=message_id or uuid4(),
        role=role,
        content=content,
        tool_calls=tool_calls,
        tool_call_id=tool_call_id,
        created_at=created_at,
    )


def _turn(
    thread_id: UUID,
    *,
    run_id: UUID | None = None,
    thread_kind: str = "main",
    started_at: datetime = FIXED_NOW,
    messages: list | None = None,
):
    return SimpleNamespace(
        thread_id=thread_id,
        run_id=run_id,
        thread_kind=thread_kind,
        started_at=started_at,
        messages=messages or [],
    )


class FakeThreadRepository:
    """Scripted conversation read model; records the route's calls."""

    def __init__(
        self,
        *,
        conversation=None,
        turns: list | None = None,
        next_before: datetime | None = None,
    ):
        self.conversation = conversation or SimpleNamespace(
            id=DEFAULT_CONVERSATION_ID,
            title="Cortex",
            created_at=FIXED_NOW,
        )
        self.turns = turns or []
        self.next_before = next_before
        self.calls: list[tuple] = []

    async def get_default_conversation(self):
        self.calls.append(("get_default_conversation",))
        return self.conversation

    async def conversation_turns(self, conversation_id, *, limit=50, before=None):
        self.calls.append(("conversation_turns", conversation_id, limit, before))
        return SimpleNamespace(
            conversation=self.conversation,
            turns=self.turns,
            next_before=self.next_before,
        )


def build_client(
    thread_repo,
    *,
    override_auth: bool = True,
    auth_dependency=None,
    session_repo=None,
) -> TestClient:
    settings = MagicMock()
    settings.version = "0.1.0"
    with patch("cortex.main.get_settings", return_value=settings):
        app = create_app()

    import cortex.api.dependencies as deps

    thread_repo_dependency = getattr(deps, "get_thread_repository", None)
    if thread_repo_dependency is not None:
        app.dependency_overrides[thread_repo_dependency] = lambda: thread_repo
    if override_auth:
        app.dependency_overrides[get_api_key] = auth_dependency or (lambda: "dummy-key")
    if session_repo is not None:
        app.dependency_overrides[get_session_repository] = lambda: session_repo
    return TestClient(app)


class TestConversationAuth:
    def test_conversation_requires_auth(self):
        repo = FakeThreadRepository()
        client = build_client(repo, override_auth=False)

        response = client.get("/conversation")

        assert response.status_code == 401, response.text
        assert response.json()["detail"]["error"] == "unauthorized"
        assert repo.calls == []

    def test_all_tokens_share_one_conversation(self):
        """I17: any valid bearer token reads the same Conversation and history."""

        async def accept_two_tokens(authorization: str | None = Header(default=None)):
            if authorization not in ("Bearer alpha-token", "Bearer beta-token"):
                raise HTTPException(
                    status_code=401,
                    detail={"error": "unauthorized", "detail": "Invalid API token"},
                )
            return authorization.split()[1]

        thread_id = uuid4()
        repo = FakeThreadRepository(
            turns=[_turn(thread_id, messages=[_message("hello")])]
        )
        client = build_client(repo, auth_dependency=accept_two_tokens)

        first = client.get(
            "/conversation", headers={"Authorization": "Bearer alpha-token"}
        )
        second = client.get(
            "/conversation", headers={"Authorization": "Bearer beta-token"}
        )

        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        assert first.json() == second.json()
        assert first.json()["conversation"]["id"] == str(DEFAULT_CONVERSATION_ID)
        assert first.json()["turns"][0]["messages"][0]["content"] == "hello"


class TestConversationReadModel:
    def test_one_conversation_per_install(self):
        """I1: the route reads the one fixed conversation, with no session list."""
        repo = FakeThreadRepository()
        client = build_client(repo)

        response = client.get("/conversation", headers=AUTH_HEADERS)

        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"conversation", "turns", "next_before"}
        assert set(body["conversation"]) == {"id", "title", "created_at"}
        assert body["conversation"]["id"] == str(DEFAULT_CONVERSATION_ID)
        assert body["conversation"]["title"] == "Cortex"
        assert _parse_dt(body["conversation"]["created_at"]) == FIXED_NOW
        assert body["turns"] == []
        assert body["next_before"] is None
        assert repo.calls == [
            ("get_default_conversation",),
            ("conversation_turns", DEFAULT_CONVERSATION_ID, 50, None),
        ]

        again = client.get("/conversation", headers=AUTH_HEADERS)
        assert again.status_code == 200
        assert again.json()["conversation"] == body["conversation"]

    def test_conversation_returns_turn_shape_and_pagination(self):
        thread_id = uuid4()
        run_id = uuid4()
        started_at = FIXED_NOW - timedelta(minutes=2)
        next_before = FIXED_NOW - timedelta(minutes=10)
        user_message = _message(
            "hello", role="user", created_at=started_at
        )
        assistant_message = _message(
            "hi!",
            role="assistant",
            created_at=started_at + timedelta(seconds=1),
            tool_calls=[{"id": "call_1", "name": "shell"}],
        )
        repo = FakeThreadRepository(
            turns=[
                _turn(
                    thread_id,
                    run_id=run_id,
                    thread_kind="main",
                    started_at=started_at,
                    messages=[user_message, assistant_message],
                )
            ],
            next_before=next_before,
        )
        client = build_client(repo)
        before = FIXED_NOW - timedelta(minutes=5)

        response = client.get(
            "/conversation",
            headers=AUTH_HEADERS,
            params={"limit": 2, "before": before.isoformat()},
        )

        assert response.status_code == 200, response.text
        assert repo.calls[-1] == (
            "conversation_turns",
            DEFAULT_CONVERSATION_ID,
            2,
            before,
        )
        body = response.json()
        assert _parse_dt(body["next_before"]) == next_before
        turn = body["turns"][0]
        assert set(turn) == {
            "thread_id",
            "run_id",
            "thread_kind",
            "started_at",
            "messages",
        }
        assert turn["thread_id"] == str(thread_id)
        assert turn["run_id"] == str(run_id)
        assert turn["thread_kind"] == "main"
        assert _parse_dt(turn["started_at"]) == started_at

        first, second = turn["messages"]
        assert set(first) == {
            "id",
            "role",
            "content",
            "tool_calls",
            "tool_call_id",
            "created_at",
        }
        assert first["id"] == str(user_message.id)
        assert first["role"] == "user"
        assert first["content"] == "hello"
        assert first["tool_calls"] is None
        assert first["tool_call_id"] is None
        assert _parse_dt(first["created_at"]) == started_at
        assert second["role"] == "assistant"
        assert second["content"] == "hi!"
        assert second["tool_calls"] == [{"id": "call_1", "name": "shell"}]

    def test_conversation_accepts_limit_up_to_the_maximum(self):
        repo = FakeThreadRepository()
        client = build_client(repo)

        response = client.get(
            "/conversation", headers=AUTH_HEADERS, params={"limit": 200}
        )

        assert response.status_code == 200, response.text
        assert repo.calls[-1] == (
            "conversation_turns",
            DEFAULT_CONVERSATION_ID,
            200,
            None,
        )

    @pytest.mark.parametrize(
        "params",
        [
            {"limit": 0},
            {"limit": 201},
            {"before": "not-a-date"},
        ],
    )
    def test_conversation_rejects_malformed_query(self, params):
        client = build_client(FakeThreadRepository())

        response = client.get("/conversation", headers=AUTH_HEADERS, params=params)

        assert response.status_code == 422, response.text


class TestLegacySessionLinkage:
    def test_legacy_session_creation_is_linked_to_the_default_conversation(self):
        """Existing POST /sessions keeps its shape and creates a hidden legacy thread."""

        class FakeLegacySessionRepo:
            def __init__(self):
                self.created: list[Session] = []
                self.create_calls: list[bool] = []

            async def create(self, trace_enabled: bool = False) -> Session:
                self.create_calls.append(trace_enabled)
                # Mirrors the DB defaults: default conversation, kind='legacy', title=''.
                session = Session(trace_enabled=trace_enabled)
                self.created.append(session)
                return session

            async def update_state(self, session_id, state: SessionState, ended_at=None):
                return self.created[0].model_copy(update={"state": state})

        session_repo = FakeLegacySessionRepo()
        client = build_client(FakeThreadRepository(), session_repo=session_repo)

        response = client.post("/sessions", headers=AUTH_HEADERS, json={})

        assert response.status_code == 200, response.text
        assert session_repo.create_calls == [False]
        created = session_repo.created[0]
        assert getattr(created, "conversation_id", None) == DEFAULT_CONVERSATION_ID
        assert getattr(created, "kind", None) == "legacy"
        assert getattr(created, "title", None) == ""
        body = response.json()
        assert set(body) == {
            "id",
            "state",
            "created_at",
            "last_activity_at",
            "ended_at",
            "metadata",
            "trace_enabled",
        }
        assert body["id"] == str(created.id)
        assert body["state"] == "active"
        assert body["trace_enabled"] is False
