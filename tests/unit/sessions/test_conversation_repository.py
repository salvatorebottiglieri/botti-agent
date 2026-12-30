"""Conversation/thread models, migration invariants and repository tests (#285).

The models are read through the `cortex.sessions` door; the Postgres
repositories are exercised with a mocked DbSession so the SQL shape and the row
mapping (including old rows without the new columns) are pinned.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID, uuid4

import pytest

from cortex.sessions.models import MessageRole, Session, SessionState

ROOT = Path(__file__).resolve().parents[3]
MIGRATION_PATH = ROOT / "migrations" / "014_sessionless_conversation.sql"
DEFAULT_CONVERSATION_ID = UUID("00000000-0000-0000-0000-000000000001")
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def _migration_flat() -> str:
    assert MIGRATION_PATH.is_file(), "migrations/014_sessionless_conversation.sql is missing"
    return " ".join(MIGRATION_PATH.read_text(encoding="utf-8").split())


@pytest.fixture
def mock_db_session():
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    session.fetchrow = AsyncMock()
    session.fetch = AsyncMock()
    session.execute = AsyncMock()
    return session


@pytest.fixture
def thread_repo(mock_db_session):
    from cortex.sessions.repository import PostgresThreadRepository

    with patch("cortex.sessions.repository.DbSession") as db_cls:
        db_cls.return_value = mock_db_session
        yield PostgresThreadRepository(), mock_db_session


@pytest.fixture
def session_repo(mock_db_session):
    from cortex.sessions.repository import PostgresSessionRepository

    with patch("cortex.sessions.repository.DbSession") as db_cls:
        db_cls.return_value = mock_db_session
        yield PostgresSessionRepository(), mock_db_session


def _conversation_row(conversation_id: UUID = DEFAULT_CONVERSATION_ID, now: datetime = NOW) -> dict:
    return {
        "id": conversation_id,
        "title": "Cortex",
        "created_at": now,
        "metadata": {},
    }


def _session_row(**overrides) -> dict:
    row = {
        "id": uuid4(),
        "state": "active",
        "trace_enabled": False,
        "created_at": NOW,
        "last_activity_at": NOW,
        "ended_at": None,
        "metadata": {},
    }
    row.update(overrides)
    return row


def _turn_row(
    *,
    thread_id: UUID,
    thread_kind: str,
    run_id: UUID | None,
    turn_key: str,
    started_at: datetime,
    has_older: bool,
    role: str = "user",
    content: str = "message",
    message_id: UUID | None = None,
    created_at: datetime | None = None,
    tool_calls: list[dict] | None = None,
    tool_call_id: str | None = None,
) -> dict:
    return {
        "thread_id": thread_id,
        "run_id": run_id,
        "thread_kind": thread_kind,
        "started_at": started_at,
        "turn_key": turn_key,
        "has_older": has_older,
        "id": message_id or uuid4(),
        "role": role,
        "content": content,
        "tool_calls": tool_calls,
        "tool_call_id": tool_call_id,
        "message_created_at": created_at or started_at,
    }


class TestConversationModels:
    def test_sessions_door_publishes_conversation_and_thread_names(self):
        """The conversation/thread surface is published through cortex.sessions."""
        import cortex.sessions as door

        expected = {
            "Conversation",
            "ThreadKind",
            "DEFAULT_CONVERSATION_ID",
            "Thread",
            "ConversationMessage",
            "ConversationTurn",
            "ConversationPage",
            "ThreadPage",
            "ThreadRepository",
            "PostgresThreadRepository",
        }
        assert expected <= set(door.__all__)
        assert expected <= set(vars(door))

    def test_conversation_defaults_to_the_one_fixed_identity(self):
        from cortex.sessions.models import Conversation

        conversation = Conversation()
        assert conversation.id == DEFAULT_CONVERSATION_ID
        assert conversation.title == "Cortex"
        assert conversation.metadata == {}
        assert conversation.created_at.tzinfo is not None

    def test_thread_kind_has_the_five_base_values(self):
        from cortex.sessions.models import ThreadKind

        assert [kind.value for kind in ThreadKind] == [
            "main",
            "topic",
            "goal",
            "background",
            "legacy",
        ]

    def test_session_thread_fields_have_backward_compatible_defaults(self):
        from cortex.sessions.models import ThreadKind

        session = Session()
        assert session.conversation_id == DEFAULT_CONVERSATION_ID
        assert session.kind == ThreadKind.LEGACY == "legacy"
        assert session.title == ""
        assert session.summary is None
        assert session.summary_through_message_id is None

        from cortex.sessions.models import Message

        message = Message(session_id=session.id, role=MessageRole.USER, content="hi")
        assert message.run_id is None

    def test_conversation_read_models(self):
        from cortex.sessions.models import (
            Conversation,
            ConversationMessage,
            ConversationPage,
            ConversationTurn,
            Thread,
            ThreadKind,
            ThreadPage,
        )

        thread_id = uuid4()
        run_id = uuid4()
        message = ConversationMessage(
            id=uuid4(),
            role=MessageRole.USER,
            content="hello",
            created_at=NOW,
        )
        turn = ConversationTurn(
            thread_id=thread_id,
            run_id=run_id,
            thread_kind=ThreadKind.MAIN,
            started_at=NOW,
            messages=[message],
        )
        page = ConversationPage(
            conversation=Conversation(),
            turns=[turn],
            next_before=NOW - timedelta(minutes=1),
        )
        thread_page = ThreadPage(items=[Session(id=thread_id)], next_before=None)

        assert Thread is Session
        assert message.role == "user"
        assert turn.messages == [message]
        assert page.conversation.id == DEFAULT_CONVERSATION_ID
        assert page.next_before == NOW - timedelta(minutes=1)
        assert [item.id for item in thread_page.items] == [thread_id]

    def test_every_thread_is_linked_to_the_default_conversation(self):
        """I2: every session/thread belongs to the default conversation."""
        flat = _migration_flat()
        assert (
            "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS conversation_id UUID "
            f"DEFAULT '{DEFAULT_CONVERSATION_ID}' REFERENCES conversations(id) ON DELETE CASCADE"
        ) in flat
        assert (
            "UPDATE sessions SET conversation_id = "
            f"'{DEFAULT_CONVERSATION_ID}' WHERE conversation_id IS NULL"
        ) in flat
        assert "ALTER TABLE sessions ALTER COLUMN conversation_id SET NOT NULL" in flat
        assert Session().conversation_id == DEFAULT_CONVERSATION_ID

    def test_exactly_one_main_thread(self):
        """I3: a unique partial index plus a guarded backfill keep one main row."""
        flat = _migration_flat()
        assert (
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_one_main "
            "ON sessions(conversation_id) WHERE kind = 'main'"
        ) in flat
        assert (
            "IF NOT EXISTS (SELECT 1 FROM sessions WHERE conversation_id = "
            f"'{DEFAULT_CONVERSATION_ID}' AND kind = 'main')"
        ) in flat


class TestThreadRepositoryInterface:
    def test_add_message_run_id_is_optional_for_backward_compatibility(self):
        import inspect

        from cortex.sessions.interfaces import SessionRepository

        params = inspect.signature(SessionRepository.add_message).parameters
        assert "run_id" in params
        assert params["run_id"].default is None

    def test_thread_repository_is_abstract_and_declares_the_read_model(self):
        from abc import ABC

        from cortex.sessions.interfaces import ThreadRepository

        assert issubclass(ThreadRepository, ABC)
        for method in (
            "get_default_conversation",
            "create_thread",
            "conversation_turns",
            "search_threads",
            "list_interactive_threads",
            "get_thread_by_id",
        ):
            assert callable(getattr(ThreadRepository, method))
        with pytest.raises(TypeError, match="abstract"):
            ThreadRepository()  # type: ignore[abstract]


class TestPostgresThreadRepository:
    async def test_get_default_conversation_reads_the_fixed_id(self, thread_repo):
        from cortex.sessions.models import Conversation

        repo, db = thread_repo
        db.fetchrow.return_value = _conversation_row()

        result = await repo.get_default_conversation()

        assert isinstance(result, Conversation)
        assert result.id == DEFAULT_CONVERSATION_ID
        assert result.title == "Cortex"
        assert db.fetchrow.call_args.args[1:] == (DEFAULT_CONVERSATION_ID,)

        db.fetchrow.return_value = None
        assert await repo.get_default_conversation() is None

    async def test_create_thread_inserts_an_active_thread_in_the_conversation(
        self, thread_repo
    ):
        repo, db = thread_repo
        conversation_id = uuid4()
        thread_id = uuid4()
        db.fetchrow.return_value = _session_row(
            id=thread_id,
            conversation_id=conversation_id,
            kind="topic",
            title="Travel",
            state="active",
            summary=None,
            summary_through_message_id=None,
        )

        thread = await repo.create_thread(conversation_id, kind="topic", title="Travel")

        assert thread.id == thread_id
        assert thread.conversation_id == conversation_id
        assert thread.kind == "topic"
        assert thread.title == "Travel"
        assert thread.state == "active"
        sql, *args = db.fetchrow.call_args.args
        assert "INSERT INTO sessions" in sql
        assert {"conversation_id", "kind", "title", "state"} <= {
            token.strip(" (),") for token in sql.split()
        }
        assert tuple(args) == (conversation_id, "active", "topic", "Travel")

    async def test_create_thread_rejects_an_unknown_kind(self, thread_repo):
        repo, db = thread_repo

        with pytest.raises(ValueError):
            await repo.create_thread(uuid4(), kind="bogus")

        db.fetchrow.assert_not_awaited()

    async def test_conversation_turns_groups_by_thread_and_run_and_paginates(
        self, thread_repo
    ):
        repo, db = thread_repo
        conversation_id = uuid4()
        db.fetchrow.return_value = _conversation_row(conversation_id)

        main_id, topic_id, legacy_id, goal_id = uuid4(), uuid4(), uuid4(), uuid4()
        run_main, run_topic, run_goal = uuid4(), uuid4(), uuid4()
        t0 = NOW
        t1 = NOW + timedelta(minutes=1)
        t2 = NOW + timedelta(minutes=2)
        t3 = NOW + timedelta(minutes=3)
        rows = [
            # Hidden goal transcript arrives first (and earlier) but is excluded.
            _turn_row(
                thread_id=goal_id,
                thread_kind="goal",
                run_id=run_goal,
                turn_key=f"run:{run_goal}",
                started_at=t0 - timedelta(minutes=5),
                has_older=True,
                content="internal goal transcript",
            ),
            # One legacy thread splits into two turns at user-message boundaries.
            _turn_row(
                thread_id=legacy_id,
                thread_kind="legacy",
                run_id=None,
                turn_key="legacy:1",
                started_at=t0,
                has_older=True,
                role="user",
                content="legacy question",
            ),
            _turn_row(
                thread_id=legacy_id,
                thread_kind="legacy",
                run_id=None,
                turn_key="legacy:1",
                started_at=t0,
                has_older=True,
                role="assistant",
                content="legacy answer",
                created_at=t0 + timedelta(seconds=5),
            ),
            # A run turn groups its messages by (thread, run), not by timestamp window.
            _turn_row(
                thread_id=main_id,
                thread_kind="main",
                run_id=run_main,
                turn_key=f"run:{run_main}",
                started_at=t1,
                has_older=True,
                role="user",
                content="main question",
            ),
            _turn_row(
                thread_id=main_id,
                thread_kind="main",
                run_id=run_main,
                turn_key=f"run:{run_main}",
                started_at=t1,
                has_older=True,
                role="assistant",
                content="main answer",
                created_at=t1 + timedelta(seconds=10),
            ),
            _turn_row(
                thread_id=legacy_id,
                thread_kind="legacy",
                run_id=None,
                turn_key="legacy:2",
                started_at=t2,
                has_older=True,
                role="user",
                content="legacy second question",
            ),
            _turn_row(
                thread_id=topic_id,
                thread_kind="topic",
                run_id=run_topic,
                turn_key=f"run:{run_topic}",
                started_at=t3,
                has_older=True,
                role="user",
                content="topic question",
                tool_calls=[{"id": "call_1"}],
                tool_call_id="call_1",
            ),
        ]
        db.fetch.return_value = rows
        before = NOW

        page = await repo.conversation_turns(conversation_id, limit=7, before=before)

        assert page.conversation.id == conversation_id
        assert page.conversation.title == "Cortex"
        assert [turn.thread_id for turn in page.turns] == [
            legacy_id,
            main_id,
            legacy_id,
            topic_id,
        ]
        assert [turn.thread_kind for turn in page.turns] == [
            "legacy",
            "main",
            "legacy",
            "topic",
        ]
        assert [turn.run_id for turn in page.turns] == [None, run_main, None, run_topic]
        assert [turn.started_at for turn in page.turns] == [t0, t1, t2, t3]
        assert [[m.content for m in turn.messages] for turn in page.turns] == [
            ["legacy question", "legacy answer"],
            ["main question", "main answer"],
            ["legacy second question"],
            ["topic question"],
        ]
        assert [m.role for m in page.turns[0].messages] == ["user", "assistant"]
        assert page.turns[3].messages[0].tool_calls == [{"id": "call_1"}]
        assert page.turns[3].messages[0].tool_call_id == "call_1"
        assert page.next_before == t0

        sql, *args = db.fetch.call_args.args
        assert "s.kind IN ('main', 'topic', 'legacy')" in sql
        assert "goal" not in sql and "background" not in sql
        assert "started_at < $2" in sql
        assert tuple(args) == (conversation_id, before, 7)

    async def test_conversation_turns_next_before_is_null_when_no_older_turn(
        self, thread_repo
    ):
        repo, db = thread_repo
        conversation_id = uuid4()
        db.fetchrow.return_value = _conversation_row(conversation_id)
        main_id = uuid4()
        db.fetch.return_value = [
            _turn_row(
                thread_id=main_id,
                thread_kind="main",
                run_id=uuid4(),
                turn_key="run:r",
                started_at=NOW,
                has_older=False,
                content="only turn",
            )
        ]

        page = await repo.conversation_turns(conversation_id, limit=1)

        assert len(page.turns) == 1
        assert page.next_before is None
        assert db.fetch.call_args.args[1:] == (conversation_id, None, 1)

    async def test_conversation_turns_returns_an_empty_page_without_messages(
        self, thread_repo
    ):
        repo, db = thread_repo
        conversation_id = uuid4()
        db.fetchrow.return_value = _conversation_row(conversation_id)
        db.fetch.return_value = []

        page = await repo.conversation_turns(conversation_id)

        assert page.turns == []
        assert page.next_before is None

    async def test_search_threads_filters_searches_and_paginates(self, thread_repo):
        repo, db = thread_repo
        first_id, second_id, third_id = uuid4(), uuid4(), uuid4()
        rows = [
            _session_row(
                id=first_id,
                conversation_id=DEFAULT_CONVERSATION_ID,
                kind="topic",
                state="active",
                title="Travel",
                summary="flights",
                last_activity_at=NOW,
            ),
            _session_row(
                id=second_id,
                conversation_id=DEFAULT_CONVERSATION_ID,
                kind="topic",
                state="active",
                title="Travel plans",
                summary=None,
                last_activity_at=NOW - timedelta(minutes=1),
            ),
            _session_row(
                id=third_id,
                conversation_id=DEFAULT_CONVERSATION_ID,
                kind="topic",
                state="active",
                title="Travel older",
                summary=None,
                last_activity_at=NOW - timedelta(minutes=2),
            ),
        ]
        db.fetch.return_value = rows
        cutoff = NOW - timedelta(hours=1)

        page = await repo.search_threads(
            q="travel", kind="topic", state="active", limit=2, before=cutoff
        )

        assert [item.id for item in page.items] == [first_id, second_id]
        assert [item.kind for item in page.items] == ["topic", "topic"]
        assert page.items[0].title == "Travel"
        assert page.next_before == NOW - timedelta(minutes=1)

        sql, *args = db.fetch.call_args.args
        flat = " ".join(sql.split())
        assert "plainto_tsquery('simple', $1)" in flat
        assert "s.title" in flat and "s.summary" in flat and "messages" in flat
        assert "s.kind = $2" in flat
        assert "s.state = $3" in flat
        assert "s.last_activity_at < $4" in flat
        assert "LIMIT $5" in flat
        assert tuple(args) == ("travel", "topic", "active", cutoff, 3)

    async def test_search_threads_returns_null_cursor_on_the_last_page(self, thread_repo):
        repo, db = thread_repo
        db.fetch.return_value = [_session_row(kind="main", title="Main")]

        page = await repo.search_threads(q=None, limit=50)

        assert len(page.items) == 1
        assert page.next_before is None
        assert db.fetch.call_args.args[1:] == (None, None, None, None, 51)

    async def test_list_interactive_threads_excludes_hidden_and_ended(self, thread_repo):
        repo, db = thread_repo
        conversation_id = uuid4()
        main_id, topic_id = uuid4(), uuid4()
        db.fetch.return_value = [
            _session_row(
                id=main_id,
                conversation_id=conversation_id,
                kind="main",
                title="Cortex",
            ),
            _session_row(
                id=topic_id,
                conversation_id=conversation_id,
                kind="topic",
                title="Travel",
            ),
        ]

        threads = await repo.list_interactive_threads(conversation_id)

        assert [thread.id for thread in threads] == [main_id, topic_id]
        assert [thread.kind for thread in threads] == ["main", "topic"]
        sql = db.fetch.call_args.args[0]
        flat = " ".join(sql.split())
        assert "s.kind IN ('main', 'topic', 'legacy')" in flat
        assert "s.state <> 'ended'" in flat
        assert db.fetch.call_args.args[1:] == (conversation_id,)

    async def test_get_thread_by_id_maps_thread_or_returns_none(self, thread_repo):
        repo, db = thread_repo
        thread_id = uuid4()
        conversation_id = uuid4()
        db.fetchrow.return_value = _session_row(
            id=thread_id,
            conversation_id=conversation_id,
            kind="topic",
            title="Travel",
            summary="short summary",
        )

        found = await repo.get_thread_by_id(thread_id)

        assert found is not None
        assert found.id == thread_id
        assert found.conversation_id == conversation_id
        assert found.kind == "topic"
        assert found.title == "Travel"
        assert found.summary == "short summary"
        assert db.fetchrow.call_args.args[1:] == (thread_id,)

        db.fetchrow.return_value = None
        assert await repo.get_thread_by_id(thread_id) is None


class TestPostgresSessionRepositoryCompatibility:
    async def test_create_legacy_session_keeps_old_bind_args_and_links_default_conversation(
        self, session_repo
    ):
        repo, db = session_repo
        session_id = uuid4()
        # An old-shaped row: no conversation/thread columns at all.
        db.fetchrow.return_value = _session_row(
            id=session_id, state="created", trace_enabled=True
        )

        session = await repo.create(trace_enabled=True)

        assert db.fetchrow.call_args.args[1:] == (SessionState.CREATED.value, True)
        assert session.conversation_id == DEFAULT_CONVERSATION_ID
        assert session.kind == "legacy"
        assert session.title == ""
        assert session.summary is None
        assert session.summary_through_message_id is None

    async def test_create_thread_legacy_returns_hidden_legacy_thread(self, thread_repo):
        repo, db = thread_repo
        thread_id = uuid4()
        db.fetchrow.return_value = _session_row(
            id=thread_id,
            conversation_id=DEFAULT_CONVERSATION_ID,
            kind="legacy",
            title="",
            state="active",
        )

        thread = await repo.create_thread(DEFAULT_CONVERSATION_ID, kind="legacy")

        assert thread.kind == "legacy"
        assert thread.conversation_id == DEFAULT_CONVERSATION_ID
        assert thread.title == ""

    async def test_add_message_accepts_optional_run_id(self, session_repo):
        repo, db = session_repo
        session_id = uuid4()
        message_id = uuid4()
        run_id = uuid4()
        db.fetchrow.return_value = {
            "id": message_id,
            "session_id": session_id,
            "role": "user",
            "content": "hello",
            "tool_calls": None,
            "tool_call_id": None,
            "run_id": run_id,
            "created_at": NOW,
        }

        result = await repo.add_message(
            session_id=session_id,
            role=MessageRole.USER,
            content="hello",
            run_id=run_id,
        )

        assert result.run_id == run_id
        sql, *args = db.fetchrow.call_args.args
        assert "run_id" in sql
        assert tuple(args) == (session_id, "user", "hello", None, None, run_id)

    async def test_add_message_maps_old_rows_without_run_id(self, session_repo):
        repo, db = session_repo
        session_id = uuid4()
        message_id = uuid4()
        db.fetchrow.return_value = {
            "id": message_id,
            "session_id": session_id,
            "role": "assistant",
            "content": "hi",
            "tool_calls": None,
            "tool_call_id": None,
            "created_at": NOW,
        }

        result = await repo.add_message(
            session_id=session_id,
            role=MessageRole.ASSISTANT,
            content="hi",
        )

        assert result.run_id is None
        assert db.fetchrow.call_args.args[1:] == (
            session_id,
            "assistant",
            "hi",
            None,
            None,
            None,
        )


@pytest.mark.asyncio
async def test_thread_repository_exposes_hidden_messages_and_message_counts(thread_repo):
    """Debug read model: hidden-thread messages and message counts via the repository."""
    repo, session = thread_repo
    thread_id = uuid4()
    row = _session_row(
        id=thread_id,
        kind="goal",
        title="Audit",
        summary="Goal summary",
        conversation_id=DEFAULT_CONVERSATION_ID,
        message_count=2,
    )
    session.fetch.return_value = [row]
    page = await repo.search_threads(q="Audit", kind="goal")
    assert page.items[0].id == thread_id
    assert page.items[0].message_count == 2
    search_sql, *search_args = session.fetch.await_args.args
    assert "message_count" in search_sql
    assert search_args[0] == "Audit"

    session.fetchrow.return_value = row
    fetched = await repo.get_thread_by_id(thread_id)
    assert fetched is not None and fetched.message_count == 2
    get_sql, _ = session.fetchrow.await_args.args
    assert "message_count" in get_sql

    session.fetch.return_value = [
        {
            "id": uuid4(),
            "session_id": thread_id,
            "role": "assistant",
            "content": "INTERNAL GOAL TRANSCRIPT",
            "tool_calls": None,
            "tool_call_id": None,
            "run_id": uuid4(),
            "created_at": NOW,
        }
    ]
    messages = await repo.list_thread_messages(thread_id, limit=10)
    assert [message.content for message in messages] == ["INTERNAL GOAL TRANSCRIPT"]
    messages_sql, *messages_args = session.fetch.await_args.args
    assert "FROM messages" in messages_sql
    assert messages_args == [thread_id, 10]
