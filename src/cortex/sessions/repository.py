"""PostgreSQL implementations of the session and thread repositories."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from cortex.db.session import DbSession
from cortex.sessions.interfaces import SessionRepository, ThreadRepository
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
    Thread,
    ThreadKind,
    ThreadPage,
)

VISIBLE_THREAD_KINDS = frozenset(
    {ThreadKind.MAIN.value, ThreadKind.TOPIC.value, ThreadKind.LEGACY.value}
)

_SESSION_COLUMNS = (
    "id, conversation_id, kind, title, summary, summary_through_message_id, "
    "state, trace_enabled, created_at, last_activity_at, ended_at, metadata"
)

_MESSAGE_COLUMNS = (
    "id, session_id, role, content, tool_calls, tool_call_id, run_id, created_at"
)


def _field(row: Any, key: str, default: Any = None) -> Any:
    """Read a column from a dict or asyncpg.Record, tolerating absent columns.

    Old unit-test rows and pre-014 SELECT shapes do not carry the new thread /
    run columns; a missing column falls back to the backward-compatible default.
    """
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        getter = getattr(row, "get", None)
        if callable(getter):
            try:
                return getter(key, default)
            except TypeError:
                return default
        return default


def _row_to_session(row: Any) -> Session:
    """Convert a sessions row to a Session/Thread model (old rows tolerated)."""
    return Session(
        id=_field(row, "id"),
        state=_field(row, "state", SessionState.CREATED.value),
        trace_enabled=bool(_field(row, "trace_enabled", False)),
        created_at=_field(row, "created_at"),
        last_activity_at=_field(row, "last_activity_at"),
        ended_at=_field(row, "ended_at"),
        metadata=_field(row, "metadata", {}) or {},
        conversation_id=_field(row, "conversation_id") or DEFAULT_CONVERSATION_ID,
        kind=ThreadKind(_field(row, "kind") or ThreadKind.LEGACY.value),
        title=_field(row, "title", "") or "",
        summary=_field(row, "summary"),
        summary_through_message_id=_field(row, "summary_through_message_id"),
        message_count=int(_field(row, "message_count", 0) or 0),
        run_count=int(_field(row, "run_count", 0) or 0),
    )


def _row_to_message(row: Any) -> Message:
    """Convert a messages row to a Message model (old rows tolerated)."""
    return Message(
        id=_field(row, "id"),
        session_id=_field(row, "session_id"),
        role=_field(row, "role"),
        content=_field(row, "content"),
        tool_calls=_field(row, "tool_calls"),
        tool_call_id=_field(row, "tool_call_id"),
        run_id=_field(row, "run_id"),
        created_at=_field(row, "created_at"),
    )


def _row_to_conversation(row: Any) -> Conversation:
    """Convert a conversations row to the Conversation model."""
    return Conversation(
        id=_field(row, "id", DEFAULT_CONVERSATION_ID),
        title=_field(row, "title", "Cortex") or "Cortex",
        created_at=_field(row, "created_at", datetime.now(UTC)),
        metadata=_field(row, "metadata", {}) or {},
    )


class PostgresSessionRepository(SessionRepository):
    """
    PostgreSQL implementation of session storage.

    Uses the shared db session for connection pooling.
    """

    def __init__(self, session_factory: Callable[[], Any] | None = None) -> None:
        self._session_factory = session_factory

    def _session(self) -> Any:
        """The injected connection factory or the shared asyncpg pool."""
        return self._session_factory() if self._session_factory is not None else DbSession()

    async def create(self, trace_enabled: bool = False) -> Session:
        """Create a new session in the database.

        trace_enabled opts the session into loop-trace capture (default off).
        The DB defaults fill conversation_id (the default conversation) and
        kind='legacy', so old INSERT shapes remain source-compatible.
        """
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO sessions (state, trace_enabled)
                VALUES ($1, $2)
                RETURNING {_SESSION_COLUMNS}
                """,
                SessionState.CREATED.value,
                trace_enabled,
            )
            return _row_to_session(row)

    async def get(self, session_id: UUID) -> Session | None:
        """Get a session by ID."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                SELECT {_SESSION_COLUMNS}
                FROM sessions
                WHERE id = $1
                """,
                session_id,
            )
            if row is None:
                return None
            return _row_to_session(row)

    async def update_state(
        self,
        session_id: UUID,
        state: SessionState,
        ended_at: datetime | None = None,
    ) -> Session | None:
        """Update session state."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                UPDATE sessions
                SET state = $1, ended_at = $2
                WHERE id = $3
                RETURNING {_SESSION_COLUMNS}
                """,
                state.value,
                ended_at,
                session_id,
            )
            if row is None:
                return None
            return _row_to_session(row)

    async def update_activity(self, session_id: UUID) -> None:
        """Update last_activity_at timestamp."""
        async with self._session() as db:
            await db.execute(
                """
                UPDATE sessions
                SET last_activity_at = $1
                WHERE id = $2
                """,
                datetime.now(UTC),
                session_id,
            )

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message:
        """Add a message to a session."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id, run_id)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING {_MESSAGE_COLUMNS}
                """,
                session_id,
                role.value,
                content,
                tool_calls,
                tool_call_id,
                run_id,
            )
            # Also update session activity
            await db.execute(
                "UPDATE sessions SET last_activity_at = $1 WHERE id = $2",
                datetime.now(UTC),
                session_id,
            )
            return _row_to_message(row)

    async def get_messages(
        self,
        session_id: UUID,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        """Get messages for a session, newest first."""
        async with self._session() as db:
            if before:
                rows = await db.fetch(
                    f"""
                    SELECT {_MESSAGE_COLUMNS}
                    FROM messages
                    WHERE session_id = $1 AND created_at < $2
                    ORDER BY created_at DESC
                    LIMIT $3
                    """,
                    session_id,
                    before,
                    limit,
                )
            else:
                rows = await db.fetch(
                    f"""
                    SELECT {_MESSAGE_COLUMNS}
                    FROM messages
                    WHERE session_id = $1
                    ORDER BY created_at DESC
                    LIMIT $2
                    """,
                    session_id,
                    limit,
                )
            # Return in chronological order (oldest first)
            return [_row_to_message(row) for row in reversed(rows)]

    async def list_active(self, limit: int = 10) -> list[Session]:
        """List active sessions, most recent first."""
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_SESSION_COLUMNS}
                FROM sessions
                WHERE state IN ('created', 'active', 'idle')
                ORDER BY last_activity_at DESC
                LIMIT $1
                """,
                limit,
            )
            return [_row_to_session(row) for row in rows]


class PostgresThreadRepository(ThreadRepository):
    """PostgreSQL implementation of the conversation/thread read model."""

    def __init__(self, session_factory: Callable[[], Any] | None = None) -> None:
        self._session_factory = session_factory

    def _session(self) -> Any:
        """The injected connection factory or the shared asyncpg pool."""
        return self._session_factory() if self._session_factory is not None else DbSession()

    async def get_default_conversation(self) -> Conversation | None:
        """Return the fixed default Conversation, or None when missing."""
        async with self._session() as db:
            row = await db.fetchrow(
                """
                SELECT id, title, created_at, metadata
                FROM conversations
                WHERE id = $1
                """,
                DEFAULT_CONVERSATION_ID,
            )
            if row is None:
                return None
            return _row_to_conversation(row)

    async def create_thread(
        self,
        conversation_id: UUID,
        *,
        kind: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Thread:
        """Create an active hidden thread in the conversation."""
        kind_value = ThreadKind(kind).value
        async with self._session() as db:
            if metadata is not None:
                row = await db.fetchrow(
                    f"""
                    INSERT INTO sessions (conversation_id, state, kind, title, metadata)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING {_SESSION_COLUMNS}
                    """,
                    conversation_id,
                    SessionState.ACTIVE.value,
                    kind_value,
                    title,
                    metadata,
                )
            else:
                row = await db.fetchrow(
                    f"""
                    INSERT INTO sessions (conversation_id, state, kind, title)
                    VALUES ($1, $2, $3, $4)
                    RETURNING {_SESSION_COLUMNS}
                    """,
                    conversation_id,
                    SessionState.ACTIVE.value,
                    kind_value,
                    title,
                )
            return _row_to_session(row)

    async def conversation_turns(
        self,
        conversation_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ConversationPage:
        """Read visible turns grouped by (thread, run), oldest turn first.

        Visible threads are `main`, `topic` and `legacy`. Messages with a
        `run_id` group by `(thread, run)`; legacy rows without a run group by
        each user message boundary. `before` is an exclusive upper bound on a
        turn's first-message timestamp; the newest `limit` turns beneath it are
        returned oldest-first with `next_before` set while older turns remain.
        """
        async with self._session() as db:
            conversation_row = await db.fetchrow(
                """
                SELECT id, title, created_at, metadata
                FROM conversations
                WHERE id = $1
                """,
                conversation_id,
            )
            conversation = (
                _row_to_conversation(conversation_row)
                if conversation_row is not None
                else Conversation(id=conversation_id)
            )

            rows = await db.fetch(
                """
                WITH visible AS (
                    SELECT m.id, m.session_id, m.role, m.content, m.tool_calls,
                           m.tool_call_id, m.run_id, m.created_at,
                           s.kind AS thread_kind
                    FROM messages m
                    JOIN sessions s ON s.id = m.session_id
                    WHERE s.conversation_id = $1
                      AND s.kind IN ('main', 'topic', 'legacy')
                ),
                numbered AS (
                    SELECT v.*,
                           SUM(CASE WHEN v.role = 'user' THEN 1 ELSE 0 END) OVER (
                               PARTITION BY v.session_id
                               ORDER BY v.created_at ASC, v.id ASC
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                           ) AS legacy_turn_seq
                    FROM visible v
                ),
                keyed AS (
                    SELECT n.*,
                           CASE
                               WHEN n.run_id IS NOT NULL THEN 'run:' || n.run_id::text
                               ELSE 'legacy:' || n.legacy_turn_seq::text
                           END AS turn_key
                    FROM numbered n
                ),
                turn_groups AS (
                    SELECT k.session_id AS thread_id,
                           k.thread_kind,
                           k.turn_key,
                           k.run_id,
                           MIN(k.created_at) AS started_at
                    FROM keyed k
                    GROUP BY k.session_id, k.thread_kind, k.turn_key, k.run_id
                ),
                eligible AS (
                    SELECT tg.*,
                           ROW_NUMBER() OVER (
                               ORDER BY tg.started_at DESC, tg.thread_id DESC, tg.turn_key DESC
                           ) AS rn
                    FROM turn_groups tg
                    WHERE $2::timestamptz IS NULL OR tg.started_at < $2
                ),
                page_turns AS (
                    SELECT * FROM eligible WHERE rn <= $3
                ),
                meta AS (
                    SELECT EXISTS (SELECT 1 FROM eligible WHERE rn > $3) AS has_older
                )
                SELECT pt.thread_id, pt.run_id, pt.thread_kind, pt.started_at,
                       pt.turn_key, meta.has_older,
                       k.id, k.role, k.content, k.tool_calls, k.tool_call_id,
                       k.created_at AS message_created_at
                FROM page_turns pt
                JOIN keyed k
                  ON k.session_id = pt.thread_id AND k.turn_key = pt.turn_key
                CROSS JOIN meta
                ORDER BY pt.started_at ASC, pt.thread_id ASC, pt.turn_key ASC,
                         k.created_at ASC, k.id ASC
                """,
                conversation_id,
                before,
                limit,
            )

            turns_by_key: dict[tuple[UUID, str], ConversationTurn] = {}
            order: list[tuple[UUID, str]] = []
            for row in rows:
                raw_kind = _field(row, "thread_kind")
                if raw_kind not in VISIBLE_THREAD_KINDS:
                    continue
                thread_id = _field(row, "thread_id")
                turn_key = _field(row, "turn_key", "")
                key = (thread_id, turn_key)
                turn = turns_by_key.get(key)
                if turn is None:
                    turn = ConversationTurn(
                        thread_id=thread_id,
                        run_id=_field(row, "run_id"),
                        thread_kind=ThreadKind(raw_kind),
                        started_at=_field(row, "started_at"),
                        messages=[],
                    )
                    turns_by_key[key] = turn
                    order.append(key)
                turn.messages.append(
                    ConversationMessage(
                        id=_field(row, "id"),
                        role=_field(row, "role"),
                        content=_field(row, "content"),
                        tool_calls=_field(row, "tool_calls"),
                        tool_call_id=_field(row, "tool_call_id"),
                        created_at=_field(
                            row, "message_created_at", _field(row, "created_at")
                        ),
                    )
                )

            turns = [turns_by_key[key] for key in order]
            has_older = bool(_field(rows[0], "has_older", False)) if rows else False
            next_before = turns[0].started_at if turns and has_older else None
            return ConversationPage(
                conversation=conversation,
                turns=turns,
                next_before=next_before,
            )

    async def search_threads(
        self,
        *,
        q: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ThreadPage:
        """Search all hidden threads by text, kind and state, newest first."""
        fetch_limit = limit + 1
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_SESSION_COLUMNS},
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                WHERE ($1::text IS NULL OR to_tsvector(
                           'simple',
                           coalesce(s.title, '') || ' ' || coalesce(s.summary, '') || ' ' ||
                           coalesce((
                               SELECT string_agg(m.content, ' ')
                               FROM messages m
                               WHERE m.session_id = s.id
                           ), '')
                       ) @@ plainto_tsquery('simple', $1))
                  AND ($2::text IS NULL OR s.kind = $2)
                  AND ($3::text IS NULL OR s.state = $3)
                  AND ($4::timestamptz IS NULL OR s.last_activity_at < $4)
                ORDER BY s.last_activity_at DESC, s.id DESC
                LIMIT $5
                """,
                q,
                kind,
                state,
                before,
                fetch_limit,
            )
            has_more = len(rows) > limit
            page_rows = rows[:limit] if has_more else rows
            items = [_row_to_session(row) for row in page_rows]
            next_before = (
                items[-1].last_activity_at if has_more and items else None
            )
            return ThreadPage(items=items, next_before=next_before)

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Thread]:
        """List non-ended visible threads of a conversation."""
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_SESSION_COLUMNS}
                FROM sessions s
                WHERE s.conversation_id = $1
                  AND s.kind IN ('main', 'topic', 'legacy')
                  AND s.state <> 'ended'
                ORDER BY s.last_activity_at DESC, s.id DESC
                """,
                conversation_id,
            )
            return [_row_to_session(row) for row in rows]

    async def list_threads(self, conversation_id: UUID) -> list[Thread]:
        """List every thread of a conversation (all kinds), newest activity first."""
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_SESSION_COLUMNS}
                FROM sessions s
                WHERE s.conversation_id = $1
                ORDER BY s.last_activity_at DESC, s.id DESC
                """,
                conversation_id,
            )
            return [_row_to_session(row) for row in rows]

    async def get_thread_by_id(self, thread_id: UUID) -> Thread | None:
        """Get a thread by id, or None when missing."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                SELECT {_SESSION_COLUMNS},
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count
                FROM sessions s
                WHERE s.id = $1
                """,
                thread_id,
            )
            if row is None:
                return None
            return _row_to_session(row)

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message:
        """Persist one message in a thread and return the stored row."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id, run_id)
                VALUES ($1, $2, $3, $4, $5, $6)
                RETURNING {_MESSAGE_COLUMNS}
                """,
                session_id,
                role.value,
                content,
                tool_calls,
                tool_call_id,
                run_id,
            )
            await db.execute(
                "UPDATE sessions SET last_activity_at = $1 WHERE id = $2",
                datetime.now(UTC),
                session_id,
            )
            return _row_to_message(row)

    async def latest_run_id(self, thread_id: UUID) -> UUID | None:
        """Return the newest message run id of a thread, or None."""
        async with self._session() as db:
            row = await db.fetchrow(
                """
                SELECT run_id
                FROM messages
                WHERE session_id = $1 AND run_id IS NOT NULL
                ORDER BY created_at DESC, id DESC
                LIMIT 1
                """,
                thread_id,
            )
            if row is None:
                return None
            value = _field(row, "run_id")
            if isinstance(value, UUID):
                return value
            if isinstance(value, str):
                try:
                    return UUID(value)
                except ValueError:
                    return None
            return None

    async def update_summary(
        self,
        thread_id: UUID,
        summary: str,
        summary_through_message_id: UUID | None = None,
    ) -> Thread | None:
        """Persist a thread summary and its bounded message watermark."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                UPDATE sessions
                SET summary = $2, summary_through_message_id = $3
                WHERE id = $1
                RETURNING {_SESSION_COLUMNS}
                """,
                thread_id,
                summary,
                summary_through_message_id,
            )
            if row is None:
                return None
            return _row_to_session(row)
    async def list_thread_messages(
        self,
        thread_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        """Read one hidden thread's messages for the debug detail read model."""
        async with self._session() as db:
            if before is not None:
                rows = await db.fetch(
                    f"""
                    SELECT {_MESSAGE_COLUMNS}
                    FROM messages
                    WHERE session_id = $1 AND created_at < $2
                    ORDER BY created_at DESC, id DESC
                    LIMIT $3
                    """,
                    thread_id,
                    before,
                    limit,
                )
            else:
                rows = await db.fetch(
                    f"""
                    SELECT {_MESSAGE_COLUMNS}
                    FROM messages
                    WHERE session_id = $1
                    ORDER BY created_at DESC, id DESC
                    LIMIT $2
                    """,
                    thread_id,
                    limit,
                )
            return [_row_to_message(row) for row in reversed(rows)]

    async def delete_hidden_transcript_messages(self, cutoff: datetime) -> int:
        """Delete hidden goal/background raw transcript rows older than cutoff."""
        async with self._session() as db:
            status = await db.execute(
                """
                DELETE FROM messages m
                USING sessions s
                WHERE m.session_id = s.id
                  AND s.kind IN ('goal', 'background')
                  AND m.created_at < $1
                """,
                cutoff,
            )
        try:
            return int(str(status).rsplit(" ", 1)[-1])
        except (TypeError, ValueError):
            return 0
