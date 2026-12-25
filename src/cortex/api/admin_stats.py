"""Read-only statistics collectors for the admin panel (#246).

Every section is collected independently: a failing query turns only its own
section into ``{"unavailable": "<message>"}`` while the response stays 200.
Queries are SELECT-only, never use ``SELECT *`` and never read secrets (the
``api_keys`` query returns aggregates only). The safety store is read from disk
without creating or modifying anything.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cortex.config.models import Settings
from cortex.safety import SafetyStore

if TYPE_CHECKING:
    import asyncpg

_RECENT_LIMIT = 10
_JOURNAL_LIMIT = 20
_BACKUP_LIMIT = 10
_MAX_ERROR_CHARS = 200

_SESSIONS_COUNTS_SQL = """
    SELECT COUNT(*) AS total,
           COUNT(*) FILTER (WHERE state IN ('created', 'active', 'idle')) AS active,
           COUNT(*) FILTER (WHERE state = 'ended') AS ended,
           (SELECT COUNT(*) FROM messages) AS messages
    FROM sessions
"""

_RECENT_SESSIONS_SQL = """
    SELECT id, state, last_activity_at
    FROM sessions
    ORDER BY last_activity_at DESC NULLS LAST
    LIMIT $1
"""

_GOALS_BY_STATUS_SQL = """
    SELECT status, COUNT(*) AS count
    FROM goals
    GROUP BY status
"""

_RECENT_GOALS_SQL = """
    SELECT id, status, description
    FROM goals
    ORDER BY created_at DESC NULLS LAST
    LIMIT $1
"""

_MEMORY_COUNTS_SQL = """
    SELECT (SELECT COUNT(*) FROM facts) AS facts,
           (SELECT COUNT(*) FROM concepts) AS concepts,
           (SELECT COUNT(*) FROM evidence) AS evidence
"""

_CPT_COUNTS_SQL = """
    SELECT COUNT(*) AS cells,
           COALESCE(SUM((
               SELECT SUM(v::numeric)
               FROM jsonb_each_text(counts) AS e(k, v)
           )), 0) AS samples
    FROM bn_cpts
"""

_RULES_BY_STATUS_SQL = """
    SELECT state, COUNT(*) AS count
    FROM rules
    GROUP BY state
"""

_RULES_LEDGER_SQL = """
    SELECT (SELECT COUNT(*) FROM rule_uses) AS uses,
           (SELECT COUNT(*) FROM queued_feedback WHERE status = 'pending')
               AS queued_feedback
"""

_MINION_COUNTS_SQL = """
    SELECT COUNT(*) AS total, COUNT(last_heartbeat_at) AS online
    FROM minions
"""

_RECENT_MINIONS_SQL = """
    SELECT minion_id, last_heartbeat_at
    FROM minions
    ORDER BY registered_at DESC
    LIMIT $1
"""

_TRACE_COUNTS_SQL = """
    SELECT COUNT(*) AS total,
           MIN(created_at) AS oldest,
           MAX(created_at) AS newest
    FROM loop_events
"""

_TOKEN_COUNTS_SQL = """
    SELECT COUNT(*) AS total,
           COUNT(*) FILTER (WHERE revoked_at IS NULL) AS active,
           COUNT(*) FILTER (WHERE revoked_at IS NOT NULL) AS revoked
    FROM api_keys
"""

_BACKUP_NAME = re.compile(r"^cortex-(\d{8}T\d{6}Z)(?:-(\d+))?\.dump$")


def _int(value: Any) -> int:
    if value is None:
        return 0
    return int(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _error_message(exc: Exception) -> str:
    message = f"{type(exc).__name__}: {exc}"
    if len(message) > _MAX_ERROR_CHARS:
        return message[: _MAX_ERROR_CHARS - 3] + "..."
    return message


def _unavailable(exc: Exception) -> dict[str, str]:
    return {"unavailable": _error_message(exc)}


async def _safe_section(
    probe: Callable[[], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    try:
        return await probe()
    except Exception as exc:  # one failing section never breaks the response
        return _unavailable(exc)


def _safe_sync_section(probe: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return probe()
    except Exception as exc:  # one failing section never breaks the response
        return _unavailable(exc)


async def _collect_sessions(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        counts = await conn.fetchrow(_SESSIONS_COUNTS_SQL)
        rows = await conn.fetch(_RECENT_SESSIONS_SQL, _RECENT_LIMIT)

    data = dict(counts) if counts is not None else {}
    recent = [
        {
            "id": str(row["id"]),
            "state": str(row["state"]),
            "last_activity_at": _iso(row["last_activity_at"]),
        }
        for row in rows[:_RECENT_LIMIT]
    ]
    return {
        "total": _int(data.get("total")),
        "active": _int(data.get("active")),
        "ended": _int(data.get("ended")),
        "messages": _int(data.get("messages")),
        "recent": recent,
    }


async def _collect_goals(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        status_rows = await conn.fetch(_GOALS_BY_STATUS_SQL)
        recent_rows = await conn.fetch(_RECENT_GOALS_SQL, _RECENT_LIMIT)

    by_status = {str(row["status"]): _int(row["count"]) for row in status_rows}
    recent = [
        {
            "id": str(row["id"]),
            "status": str(row["status"]),
            "description": str(row["description"] or ""),
        }
        for row in recent_rows[:_RECENT_LIMIT]
    ]
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "recent": recent,
    }


async def _collect_memory(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        counts = await conn.fetchrow(_MEMORY_COUNTS_SQL)
        cpt = await conn.fetchrow(_CPT_COUNTS_SQL)

    data = dict(counts) if counts is not None else {}
    cpt_data = dict(cpt) if cpt is not None else {}
    return {
        "facts": _int(data.get("facts")),
        "concepts": _int(data.get("concepts")),
        "evidence": _int(data.get("evidence")),
        "cpt_cells": _int(cpt_data.get("cells")),
        "cpt_samples": _int(cpt_data.get("samples")),
    }


async def _collect_rules(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        status_rows = await conn.fetch(_RULES_BY_STATUS_SQL)
        ledger = await conn.fetchrow(_RULES_LEDGER_SQL)

    by_status = {str(row["state"]): _int(row["count"]) for row in status_rows}
    data = dict(ledger) if ledger is not None else {}
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "uses": _int(data.get("uses")),
        "queued_feedback": _int(data.get("queued_feedback")),
    }


async def _collect_minions(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        counts = await conn.fetchrow(_MINION_COUNTS_SQL)
        rows = await conn.fetch(_RECENT_MINIONS_SQL, _RECENT_LIMIT)

    data = dict(counts) if counts is not None else {}
    total = _int(data.get("total"))
    online = _int(data.get("online"))
    items = []
    for row in rows[:_RECENT_LIMIT]:
        heartbeat = row["last_heartbeat_at"]
        items.append(
            {
                "minion_id": str(row["minion_id"]),
                "state": "online" if heartbeat is not None else "offline",
                "last_heartbeat_at": _iso(heartbeat),
            }
        )
    return {
        "total": total,
        "online": online,
        "offline": max(total - online, 0),
        "items": items,
    }


async def _collect_traces(
    db_pool: asyncpg.Pool, settings: Settings
) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(_TRACE_COUNTS_SQL)

    data = dict(row) if row is not None else {}
    return {
        "loop_events": _int(data.get("total")),
        "oldest": _iso(data.get("oldest")),
        "newest": _iso(data.get("newest")),
        "retention_days": int(settings.trace.retention_days),
    }


def _backup_sort_key(name: str) -> tuple[int, str, int, str]:
    match = _BACKUP_NAME.match(name)
    if match is None:
        return (0, "", 0, name)
    return (1, match.group(1), int(match.group(2) or 0), name)


def _collect_safety(settings: Settings) -> dict[str, Any]:
    store = Path(settings.safety.store_dir)
    if not store.is_dir():
        return {
            "backups": 0,
            "latest_backup": None,
            "snapshots": 0,
            "journal_entries": 0,
            "recent_journal": [],
            "latest_backups": [],
        }

    backups_dir = store / "backups"
    names: list[str] = []
    if backups_dir.is_dir():
        names = [path.name for path in backups_dir.glob("*.dump") if path.is_file()]
        names.sort(key=_backup_sort_key, reverse=True)
    latest_backups = names[:_BACKUP_LIMIT]

    snapshots_dir = store / "snapshots"
    snapshots = 0
    if snapshots_dir.is_dir():
        snapshots = sum(1 for child in snapshots_dir.iterdir() if child.is_dir())

    entries = SafetyStore(settings.safety).entries()
    recent_journal = list(reversed(entries[-_JOURNAL_LIMIT:]))
    return {
        "backups": len(names),
        "latest_backup": latest_backups[0] if latest_backups else None,
        "snapshots": snapshots,
        "journal_entries": len(entries),
        "recent_journal": recent_journal,
        "latest_backups": latest_backups,
    }


async def _collect_tokens(db_pool: asyncpg.Pool) -> dict[str, Any]:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(_TOKEN_COUNTS_SQL)

    data = dict(row) if row is not None else {}
    return {
        "total": _int(data.get("total")),
        "active": _int(data.get("active")),
        "revoked": _int(data.get("revoked")),
    }


async def collect_stats(
    db_pool: asyncpg.Pool, settings: Settings
) -> dict[str, Any]:
    """Collect read-only statistics, isolating each section's failure."""
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "sessions": await _safe_section(lambda: _collect_sessions(db_pool)),
        "goals": await _safe_section(lambda: _collect_goals(db_pool)),
        "memory": await _safe_section(lambda: _collect_memory(db_pool)),
        "rules": await _safe_section(lambda: _collect_rules(db_pool)),
        "minions": await _safe_section(lambda: _collect_minions(db_pool)),
        "traces": await _safe_section(lambda: _collect_traces(db_pool, settings)),
        "safety": _safe_sync_section(lambda: _collect_safety(settings)),
        "tokens": await _safe_section(lambda: _collect_tokens(db_pool)),
    }
