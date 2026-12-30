"""Tests for additive migration 014 (sessionless conversation, issue #285).

The database schema is pinned at the SQL file seam, following the repository's
migration tests for 011/013: the migration is additive, re-runnable, creates the
conversation/thread/run/debug schema and backfills existing rows without
rewriting them.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = ROOT / "migrations" / "014_sessionless_conversation.sql"
DEFAULT_CONVERSATION_ID = "00000000-0000-0000-0000-000000000001"


def _sql() -> str:
    assert MIGRATION_PATH.is_file(), "migrations/014_sessionless_conversation.sql is missing"
    return MIGRATION_PATH.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _statements(sql: str) -> list[str]:
    """Split top-level SQL statements, ignoring semicolons inside DO $$ blocks."""
    body = "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    statements: list[str] = []
    current: list[str] = []
    in_dollar = False
    index = 0
    while index < len(body):
        if body.startswith("$$", index):
            in_dollar = not in_dollar
            current.append("$$")
            index += 2
            continue
        char = body[index]
        if char == ";" and not in_dollar:
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(char)
        index += 1
    tail = "".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def _create_table_block(sql: str, table: str) -> str:
    match = re.search(
        rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\);", sql, re.DOTALL
    )
    assert match is not None, f"CREATE TABLE IF NOT EXISTS {table} is missing"
    return match.group(1)


def test_migration_is_idempotent_and_backfills() -> None:
    """I15: re-running 014 preserves rows, links them and leaves one main thread."""
    sql = _sql()
    flat = _flat(sql)

    # Default conversation: fixed deterministic id, safe re-insert.
    assert "CREATE TABLE IF NOT EXISTS conversations" in sql
    assert "INSERT INTO conversations (id, title)" in flat
    assert f"VALUES ('{DEFAULT_CONVERSATION_ID}', 'Cortex')" in flat
    assert "ON CONFLICT (id) DO NOTHING" in flat

    # Thread columns on sessions, linked with a DB default so old inserts work.
    assert (
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS conversation_id UUID "
        f"DEFAULT '{DEFAULT_CONVERSATION_ID}' "
        "REFERENCES conversations(id) ON DELETE CASCADE"
    ) in flat
    assert "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'legacy'" in flat
    assert (
        "CHECK (kind IN ('main', 'topic', 'goal', 'background', 'legacy'))"
    ) in flat
    assert "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''" in flat
    assert "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary TEXT" in flat
    assert (
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary_through_message_id UUID "
        "REFERENCES messages(id) ON DELETE SET NULL"
    ) in flat

    # Existing rows are linked without rewriting non-null values.
    assert (
        f"UPDATE sessions SET conversation_id = '{DEFAULT_CONVERSATION_ID}' "
        "WHERE conversation_id IS NULL"
    ) in flat
    assert "ALTER TABLE sessions ALTER COLUMN conversation_id SET NOT NULL" in flat

    # One main thread per conversation, enforced by a unique partial index.
    assert (
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_one_main "
        "ON sessions(conversation_id) WHERE kind = 'main'"
    ) in flat
    assert (
        "CREATE INDEX IF NOT EXISTS idx_sessions_conversation_activity "
        "ON sessions(conversation_id, last_activity_at DESC)"
    ) in flat
    assert (
        "CREATE INDEX IF NOT EXISTS idx_sessions_conversation_kind "
        "ON sessions(conversation_id, kind)"
    ) in flat
    assert (
        "CREATE INDEX IF NOT EXISTS idx_sessions_search ON sessions USING GIN "
        "(to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(summary, '')))"
    ) in flat

    # Backfill chooses the most recently active non-ended legacy session as main;
    # if none exists, a fresh active main row is inserted. Guarded for re-runs.
    assert (
        "IF NOT EXISTS (SELECT 1 FROM sessions WHERE conversation_id = "
        f"'{DEFAULT_CONVERSATION_ID}' AND kind = 'main')"
    ) in flat
    assert "SELECT id FROM sessions WHERE conversation_id = " in flat
    assert "AND kind = 'legacy' AND state <> 'ended'" in flat
    assert "ORDER BY last_activity_at DESC" in flat
    assert "UPDATE sessions SET kind = 'main' WHERE id = (" in flat
    assert "IF NOT FOUND THEN" in flat
    assert "INSERT INTO sessions (state, kind) VALUES ('active', 'main')" in flat

    # Runs: bare UUID cross-module references (no FK to sessions/goals).
    runs = _create_table_block(sql, "runs")
    assert "conversation_id UUID NOT NULL" in runs
    assert "thread_id UUID NOT NULL" in runs
    assert "goal_id UUID" in runs
    assert "REFERENCES sessions" not in runs
    assert "REFERENCES goals" not in runs
    assert "CHECK (kind IN ('chat', 'goal', 'background'))" in _flat(runs)

    # Debug events: FK to runs and one unique seq per run.
    events = _create_table_block(sql, "debug_events")
    assert "run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE" in events
    assert "UNIQUE (run_id, seq)" in events
    assert "CREATE INDEX IF NOT EXISTS idx_debug_events_run ON debug_events(run_id, seq)" in flat

    # Messages gain a nullable run link and search index; legacy rows untouched.
    assert "ALTER TABLE messages ADD COLUMN IF NOT EXISTS run_id UUID" in flat
    assert "CREATE INDEX IF NOT EXISTS idx_messages_run ON messages(run_id) WHERE run_id IS NOT NULL" in flat
    assert (
        "CREATE INDEX IF NOT EXISTS idx_messages_content_search ON messages "
        "USING GIN (to_tsvector('simple', content))"
    ) in flat


def test_migration_is_additive_without_destructive_statements() -> None:
    sql = _sql()
    upper = sql.upper()
    for keyword in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DELETE FROM", "RENAME "):
        assert keyword not in upper, f"014 must be additive, found {keyword}"


def test_every_top_level_statement_is_replay_safe() -> None:
    """Witness: every statement is guarded so a second run is a no-op."""
    statements = _statements(_sql())
    assert statements

    for statement in statements:
        if statement.startswith("DO $$"):
            assert "IF NOT EXISTS" in statement, statement
            continue
        if statement.startswith("UPDATE sessions SET conversation_id"):
            assert "WHERE conversation_id IS NULL" in statement, statement
            continue
        if statement == "ALTER TABLE sessions ALTER COLUMN conversation_id SET NOT NULL":
            continue
        assert "IF NOT EXISTS" in statement or "ON CONFLICT" in statement, statement
