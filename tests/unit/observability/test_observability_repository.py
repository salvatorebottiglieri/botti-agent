"""Postgres observability repository SQL/row mapping tests (#286)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from cortex.observability import PostgresRunRepository

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def _run_row(**overrides):
    row = {
        "id": uuid4(),
        "conversation_id": uuid4(),
        "thread_id": uuid4(),
        "kind": "chat",
        "status": "running",
        "stop_reason": None,
        "goal_id": None,
        "started_at": NOW,
        "ended_at": None,
        "latency_ms": None,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "error": None,
        "metadata": {},
        "created_at": NOW,
    }
    row.update(overrides)
    return row


def _event_row(**overrides):
    row = {
        "id": 1,
        "run_id": uuid4(),
        "conversation_id": uuid4(),
        "thread_id": uuid4(),
        "seq": 1,
        "event_type": "thread_routed",
        "payload": {"reason": "deterministic_main"},
        "created_at": NOW,
    }
    row.update(overrides)
    return row


@pytest.fixture
def db_and_repo():
    db = MagicMock()
    db.__aenter__ = AsyncMock(return_value=db)
    db.__aexit__ = AsyncMock(return_value=None)
    db.fetchrow = AsyncMock()
    db.fetch = AsyncMock()
    with patch("cortex.observability.repository.DbSession") as db_cls:
        db_cls.return_value = db
        yield db, PostgresRunRepository()


@pytest.mark.asyncio
async def test_insert_run_maps_row_and_passes_run_fields(db_and_repo):
    db, repo = db_and_repo
    row = _run_row()
    db.fetchrow.return_value = row

    from cortex.observability import Run, RunKind, RunStatus

    run = Run(
        id=row["id"],
        conversation_id=row["conversation_id"],
        thread_id=row["thread_id"],
        kind=RunKind.CHAT,
        status=RunStatus.RUNNING,
        started_at=NOW,
    )
    stored = await repo.insert_run(run)

    assert stored.id == row["id"]
    assert stored.status == "running"
    sql, *args = db.fetchrow.call_args.args
    assert "INSERT INTO runs" in sql
    assert args[0] == run.id
    assert args[1] == run.conversation_id
    assert args[2] == run.thread_id
    assert args[3] == "chat"
    assert args[4] == "running"


@pytest.mark.asyncio
async def test_finish_run_record_updates_allowlisted_fields(db_and_repo):
    db, repo = db_and_repo
    run_id = uuid4()
    row = _run_row(id=run_id, status="completed")
    db.fetchrow.return_value = row

    result = await repo.finish_run_record(
        run_id,
        status="completed",
        latency_ms=42,
        ignored_field="never written",
    )

    assert result is not None and result.status == "completed"
    sql, *args = db.fetchrow.call_args.args
    assert "UPDATE runs" in sql
    assert "status = $2" in sql
    assert "latency_ms = $3" in sql
    assert "ignored_field" not in sql
    assert args[0] == run_id
    assert args[1] == "completed"
    assert args[2] == 42


@pytest.mark.asyncio
async def test_get_run_and_insert_event_and_list_events(db_and_repo):
    db, repo = db_and_repo
    run_id = uuid4()
    db.fetchrow.return_value = _run_row(id=run_id)
    assert (await repo.get_run(run_id)).id == run_id

    event = _event_row(run_id=run_id)
    db.fetchrow.return_value = event
    inserted = await repo.insert_debug_event(
        run_id, 1, "thread_routed", {"reason": "deterministic_main"}
    )
    assert inserted.seq == 1
    sql, *args = db.fetchrow.call_args.args
    assert "INSERT INTO debug_events" in sql
    assert "FROM runs" in sql
    assert tuple(args) == (run_id, 1, "thread_routed", {"reason": "deterministic_main"})

    db.fetch.return_value = [
        _event_row(run_id=run_id, id=1, seq=1),
        _event_row(run_id=run_id, id=2, seq=2),
    ]
    events = await repo.list_debug_events(run_id, after_seq=0, limit=500)
    assert [e.seq for e in events] == [1, 2]
    sql, *args = db.fetch.call_args.args
    assert "FROM debug_events" in sql
    assert tuple(args) == (run_id, 0, 500)
