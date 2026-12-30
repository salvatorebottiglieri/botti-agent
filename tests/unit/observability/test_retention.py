"""Retention tiers and the cleanup job (#288, I18).

Visible turns and thread summaries stay until owner deletion; hidden goal/
background raw transcript messages expire after 30 days by default; debug
events expire after 7 days by default. Both windows are configurable and the
CLI cleanup job is idempotent, clock-injectable and only touches its own rows.
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import asyncpg
import pytest
from typer.testing import CliRunner

from cortex.cli import cli
from cortex.config.database import DatabaseSettings
from cortex.config.observability import ObservabilitySettings
from cortex.observability import (
    PostgresRunRepository,
    RetentionPolicy,
    RetentionReport,
    run_retention_cleanup,
)
from cortex.sessions import PostgresThreadRepository

runner = CliRunner()
FIXED_NOW = dt.datetime(2026, 12, 29, 12, 0, 0, tzinfo=dt.UTC)


class FakeDebugEventRepository:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = list(rows)
        self.calls: list[dt.datetime] = []

    async def delete_debug_events_before(self, cutoff: dt.datetime) -> int:
        self.calls.append(cutoff)
        kept = [row for row in self.rows if not row.created_at < cutoff]
        deleted = len(self.rows) - len(kept)
        self.rows = kept
        return deleted


class FakeTranscriptRepository:
    def __init__(
        self,
        messages: list[SimpleNamespace],
        threads: dict[str, SimpleNamespace] | None = None,
    ) -> None:
        self.messages = list(messages)
        self.threads = dict(threads or {})
        self.calls: list[dt.datetime] = []

    async def delete_hidden_transcript_messages(self, cutoff: dt.datetime) -> int:
        self.calls.append(cutoff)
        kept = [
            message
            for message in self.messages
            if message.thread_kind not in ("goal", "background")
            or not message.created_at < cutoff
        ]
        deleted = len(self.messages) - len(kept)
        self.messages = kept
        return deleted


def _row(days_ago: float, **extra):
    return SimpleNamespace(
        created_at=FIXED_NOW - dt.timedelta(days=days_ago), **extra
    )


def test_retention_policy_defaults_match_the_approved_tiers():
    policy = RetentionPolicy()
    assert policy.hidden_transcript_retention_days == 30
    assert policy.debug_event_retention_days == 7

    settings = ObservabilitySettings(_env_file=None)
    assert settings.hidden_transcript_retention_days == 30
    assert settings.debug_event_retention_days == 7


def test_observability_settings_are_configurable_by_env(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("OBSERVABILITY_HIDDEN_TRANSCRIPT_RETENTION_DAYS", "45")
    monkeypatch.setenv("OBSERVABILITY_DEBUG_EVENT_RETENTION_DAYS", "3")
    settings = ObservabilitySettings(_env_file=None)
    assert settings.hidden_transcript_retention_days == 45
    assert settings.debug_event_retention_days == 3


@pytest.mark.asyncio
async def test_debug_events_expire_visible_turns_survive():
    """I18: expired debug events and hidden raw transcripts are deleted; visible turns and summaries survive."""
    debug_repo = FakeDebugEventRepository(
        [_row(8, event_type="old"), _row(2, event_type="fresh")]
    )
    threads_before = {
        "goal-thread": SimpleNamespace(summary="goal summary survives"),
        "main-thread": SimpleNamespace(summary="main summary survives"),
    }
    transcript_repo = FakeTranscriptRepository(
        messages=[
            _row(40, thread_kind="goal", content="old goal transcript"),
            _row(2, thread_kind="goal", content="fresh goal transcript"),
            _row(40, thread_kind="background", content="old background transcript"),
            _row(40, thread_kind="main", content="visible main turn"),
            _row(40, thread_kind="topic", content="visible topic turn"),
            _row(40, thread_kind="legacy", content="visible legacy turn"),
        ],
        threads=dict(threads_before),
    )

    report = await run_retention_cleanup(
        debug_event_repository=debug_repo,
        transcript_repository=transcript_repo,
        now=FIXED_NOW,
        policy=RetentionPolicy(),
    )

    assert isinstance(report, RetentionReport)
    assert report.debug_events_deleted == 1
    assert report.transcript_messages_deleted == 2
    assert debug_repo.calls == [FIXED_NOW - dt.timedelta(days=7)]
    assert transcript_repo.calls == [FIXED_NOW - dt.timedelta(days=30)]
    assert report.debug_cutoff == FIXED_NOW - dt.timedelta(days=7)
    assert report.transcript_cutoff == FIXED_NOW - dt.timedelta(days=30)
    assert [row.event_type for row in debug_repo.rows] == ["fresh"]
    remaining = {message.content for message in transcript_repo.messages}
    assert remaining == {
        "fresh goal transcript",
        "visible main turn",
        "visible topic turn",
        "visible legacy turn",
    }
    # Thread rows and summaries are never touched by cleanup.
    assert set(transcript_repo.threads) == set(threads_before)
    assert transcript_repo.threads["goal-thread"].summary == "goal summary survives"
    assert transcript_repo.threads["main-thread"].summary == "main summary survives"


@pytest.mark.asyncio
async def test_retention_windows_are_configurable():
    debug_repo = FakeDebugEventRepository([_row(2, event_type="two-days")])
    transcript_repo = FakeTranscriptRepository(
        messages=[_row(10, thread_kind="goal", content="ten-days")]
    )

    report = await run_retention_cleanup(
        debug_event_repository=debug_repo,
        transcript_repository=transcript_repo,
        now=FIXED_NOW,
        policy=RetentionPolicy(
            hidden_transcript_retention_days=7,
            debug_event_retention_days=1,
        ),
    )

    assert report.debug_events_deleted == 1
    assert report.transcript_messages_deleted == 1
    assert debug_repo.calls == [FIXED_NOW - dt.timedelta(days=1)]
    assert transcript_repo.calls == [FIXED_NOW - dt.timedelta(days=7)]


@pytest.mark.asyncio
async def test_cleanup_is_idempotent_and_safe_on_empty_stores():
    debug_repo = FakeDebugEventRepository([])
    transcript_repo = FakeTranscriptRepository(messages=[])
    policy = RetentionPolicy()

    first = await run_retention_cleanup(
        debug_event_repository=debug_repo,
        transcript_repository=transcript_repo,
        now=FIXED_NOW,
        policy=policy,
    )
    second = await run_retention_cleanup(
        debug_event_repository=debug_repo,
        transcript_repository=transcript_repo,
        now=FIXED_NOW,
        policy=policy,
    )

    assert (first.debug_events_deleted, first.transcript_messages_deleted) == (0, 0)
    assert (second.debug_events_deleted, second.transcript_messages_deleted) == (0, 0)


@pytest.mark.asyncio
async def test_postgres_repositories_only_touch_their_owned_retention_tables():
    cutoff = FIXED_NOW - dt.timedelta(days=7)
    db = MagicMock()
    db.__aenter__ = AsyncMock(return_value=db)
    db.__aexit__ = AsyncMock(return_value=None)
    db.execute = AsyncMock(return_value="DELETE 3")

    with patch("cortex.observability.repository.DbSession", return_value=db):
        deleted_events = await PostgresRunRepository().delete_debug_events_before(cutoff)
    assert deleted_events == 3
    sql, arg = db.execute.await_args.args
    assert sql.strip() == "DELETE FROM debug_events WHERE created_at < $1"
    assert arg == cutoff
    assert "messages" not in sql and "sessions" not in sql

    db.execute = AsyncMock(return_value="DELETE 4")
    with patch("cortex.sessions.repository.DbSession", return_value=db):
        deleted_messages = await PostgresThreadRepository().delete_hidden_transcript_messages(
            cutoff
        )
    assert deleted_messages == 4
    sql, arg = db.execute.await_args.args
    normalized = " ".join(sql.split())
    assert normalized.startswith("DELETE FROM messages m USING sessions s")
    assert "s.kind IN ('goal', 'background')" in normalized
    assert "m.created_at < $1" in normalized
    assert arg == cutoff
    assert "debug_events" not in sql
    assert "UPDATE sessions" not in sql


@pytest.fixture
def pinned_clock():
    class _FixedClock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return FIXED_NOW

    with patch.object(dt, "datetime", _FixedClock):
        yield FIXED_NOW


@pytest.fixture
def fake_settings(monkeypatch):
    stub = SimpleNamespace(
        database=DatabaseSettings(
            database_url="postgresql://settings:5432/cortex", _env_file=None
        ),
        observability=ObservabilitySettings(
            hidden_transcript_retention_days=30,
            debug_event_retention_days=7,
            _env_file=None,
        ),
    )
    monkeypatch.setattr("cortex.config.loader.get_settings", lambda: stub)
    return stub


@pytest.fixture
def fake_db(monkeypatch):
    conn = AsyncMock()
    conn.execute = AsyncMock(side_effect=["DELETE 4", "DELETE 2"])
    connect = AsyncMock(return_value=conn)
    monkeypatch.setattr(asyncpg, "connect", connect)
    return connect, conn


class TestDebugCleanupCommand:
    def test_deletes_only_expired_debug_events_and_hidden_transcripts(
        self, pinned_clock, fake_settings, fake_db
    ):
        connect, conn = fake_db

        result = runner.invoke(
            cli,
            [
                "debug:cleanup",
                "--db-url",
                "postgresql://flag:5432/cortex",
                "--transcript-days",
                "30",
                "--debug-days",
                "7",
            ],
        )

        assert result.exit_code == 0, result.output
        connect.assert_awaited_once_with("postgresql://flag:5432/cortex")
        assert conn.execute.await_count == 2
        first_sql, first_cutoff = conn.execute.await_args_list[0].args
        second_sql, second_cutoff = conn.execute.await_args_list[1].args
        assert first_sql.strip() == "DELETE FROM debug_events WHERE created_at < $1"
        assert first_cutoff == FIXED_NOW - dt.timedelta(days=7)
        normalized = " ".join(second_sql.split())
        assert normalized.startswith("DELETE FROM messages m USING sessions s")
        assert "s.kind IN ('goal', 'background')" in normalized
        assert second_cutoff == FIXED_NOW - dt.timedelta(days=30)
        assert "Deleted 4" in result.output
        assert "Deleted 2" in result.output

    def test_defaults_come_from_observability_settings(
        self, pinned_clock, fake_settings, fake_db
    ):
        connect, conn = fake_db

        result = runner.invoke(cli, ["debug:cleanup"])

        assert result.exit_code == 0, result.output
        connect.assert_awaited_once_with("postgresql://settings:5432/cortex")
        assert conn.execute.await_args_list[0].args[1] == FIXED_NOW - dt.timedelta(days=7)
        assert conn.execute.await_args_list[1].args[1] == FIXED_NOW - dt.timedelta(days=30)
