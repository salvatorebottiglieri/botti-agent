"""PostgreSQL implementation of the observability repositories (#286).

Owns reads and writes of ``runs`` and ``debug_events`` only. Cross-module
references (conversation/thread/goal ids) are bare UUID columns; the module
never imports sessions, execution or agentic.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from cortex.db.session import DbSession
from cortex.observability.interfaces import DebugEventRepository, RunRepository
from cortex.observability.models import DebugEvent, Run, RunKind, RunStatus

_RUN_COLUMNS = (
    "id, conversation_id, thread_id, kind, status, stop_reason, goal_id, "
    "started_at, ended_at, latency_ms, prompt_tokens, completion_tokens, "
    "total_tokens, error, metadata, created_at"
)

_EVENT_COLUMNS = (
    "id, run_id, conversation_id, thread_id, seq, event_type, payload, created_at"
)

_RUN_UPDATE_COLUMNS = frozenset(
    {
        "kind",
        "status",
        "stop_reason",
        "goal_id",
        "started_at",
        "ended_at",
        "latency_ms",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "error",
        "metadata",
    }
)


def _field(row: Any, key: str, default: Any = None) -> Any:
    """Read a column from a dict or asyncpg.Record, tolerating absent keys."""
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


def _row_to_run(row: Any) -> Run:
    raw_kind = _field(row, "kind", RunKind.CHAT.value) or RunKind.CHAT.value
    raw_status = _field(row, "status", RunStatus.PENDING.value) or RunStatus.PENDING.value
    return Run(
        id=_field(row, "id"),
        conversation_id=_field(row, "conversation_id"),
        thread_id=_field(row, "thread_id"),
        kind=RunKind(raw_kind),
        status=RunStatus(raw_status),
        stop_reason=_field(row, "stop_reason"),
        goal_id=_field(row, "goal_id"),
        started_at=_field(row, "started_at"),
        ended_at=_field(row, "ended_at"),
        latency_ms=_field(row, "latency_ms"),
        prompt_tokens=int(_field(row, "prompt_tokens", 0) or 0),
        completion_tokens=int(_field(row, "completion_tokens", 0) or 0),
        total_tokens=int(_field(row, "total_tokens", 0) or 0),
        error=_field(row, "error"),
        metadata=_field(row, "metadata", {}) or {},
        created_at=_field(row, "created_at", datetime.now(UTC)),
    )


def _row_to_event(row: Any) -> DebugEvent:
    return DebugEvent(
        id=int(_field(row, "id")),
        run_id=_field(row, "run_id"),
        conversation_id=_field(row, "conversation_id"),
        thread_id=_field(row, "thread_id"),
        seq=int(_field(row, "seq")),
        event_type=str(_field(row, "event_type", "")),
        payload=_field(row, "payload", {}) or {},
        created_at=_field(row, "created_at", datetime.now(UTC)),
    )


class PostgresRunRepository(RunRepository, DebugEventRepository):
    """PostgreSQL store for runs and their ordered debug events."""

    def __init__(self, session_factory: Callable[[], Any] | None = None) -> None:
        self._session_factory = session_factory

    def _session(self) -> Any:
        """The injected connection factory or the shared asyncpg pool."""
        return self._session_factory() if self._session_factory is not None else DbSession()

    async def insert_run(self, run: Run) -> Run:
        """Insert a new run row."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO runs (
                    id, conversation_id, thread_id, kind, status, stop_reason,
                    goal_id, started_at, ended_at, latency_ms, prompt_tokens,
                    completion_tokens, total_tokens, error, metadata
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
                RETURNING {_RUN_COLUMNS}
                """,
                run.id,
                run.conversation_id,
                run.thread_id,
                RunKind(run.kind).value,
                RunStatus(run.status).value,
                run.stop_reason,
                run.goal_id,
                run.started_at,
                run.ended_at,
                run.latency_ms,
                run.prompt_tokens,
                run.completion_tokens,
                run.total_tokens,
                run.error,
                run.metadata,
            )
            return _row_to_run(row)

    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None:
        """Update a run with allowlisted lifecycle fields; None if unknown."""
        updates = {key: value for key, value in fields.items() if key in _RUN_UPDATE_COLUMNS}
        if not updates:
            return await self.get_run(run_id)

        assignments: list[str] = []
        args: list[Any] = [run_id]
        for index, (key, value) in enumerate(updates.items(), start=2):
            assignments.append(f"{key} = ${index}")
            if key in ("kind", "status") and value is not None:
                value = (
                    RunKind(value).value if key == "kind" else RunStatus(value).value
                )
            args.append(value)

        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                UPDATE runs
                SET {", ".join(assignments)}
                WHERE id = $1
                RETURNING {_RUN_COLUMNS}
                """,
                *args,
            )
            if row is None:
                return None
            return _row_to_run(row)

    async def get_run(self, run_id: UUID) -> Run | None:
        """Return a run by id, or None."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"SELECT {_RUN_COLUMNS} FROM runs WHERE id = $1",
                run_id,
            )
            if row is None:
                return None
            return _row_to_run(row)

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Run]:
        """List runs newest first, optionally filtered by thread/conversation."""
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_RUN_COLUMNS}
                FROM runs
                WHERE ($1::uuid IS NULL OR thread_id = $1)
                  AND ($2::uuid IS NULL OR conversation_id = $2)
                ORDER BY created_at DESC, id DESC
                LIMIT $3
                """,
                thread_id,
                conversation_id,
                limit,
            )
            return [_row_to_run(row) for row in rows]

    async def insert_debug_event(
        self,
        run_id: UUID,
        seq: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> DebugEvent:
        """Append an event, deriving conversation/thread ids from its run row."""
        async with self._session() as db:
            row = await db.fetchrow(
                f"""
                INSERT INTO debug_events (
                    run_id, conversation_id, thread_id, seq, event_type, payload
                )
                SELECT id, conversation_id, thread_id, $2, $3, $4
                FROM runs
                WHERE id = $1
                RETURNING {_EVENT_COLUMNS}
                """,
                run_id,
                seq,
                event_type,
                payload,
            )
            if row is None:
                raise LookupError(f"run {run_id} not found")
            return _row_to_event(row)

    async def list_debug_events(
        self,
        run_id: UUID,
        after_seq: int = 0,
        limit: int = 500,
    ) -> list[DebugEvent]:
        """List debug events for a run with seq > after_seq, ordered by seq."""
        async with self._session() as db:
            rows = await db.fetch(
                f"""
                SELECT {_EVENT_COLUMNS}
                FROM debug_events
                WHERE run_id = $1 AND seq > $2
                ORDER BY seq ASC
                LIMIT $3
                """,
                run_id,
                after_seq,
                limit,
            )
            return [_row_to_event(row) for row in rows]
    async def count_runs_for_thread(self, thread_id: UUID) -> int:
        """Count the runs linked to one thread."""
        async with self._session() as db:
            row = await db.fetchrow(
                "SELECT COUNT(*) AS count FROM runs WHERE thread_id = $1",
                thread_id,
            )
            if row is None:
                return 0
            return int(_field(row, "count", 0) or 0)

    async def delete_debug_events_before(self, cutoff: datetime) -> int:
        """Delete debug events created strictly before ``cutoff``."""
        async with self._session() as db:
            status = await db.execute(
                "DELETE FROM debug_events WHERE created_at < $1", cutoff
            )
        try:
            return int(str(status).rsplit(" ", 1)[-1])
        except (TypeError, ValueError):
            return 0
