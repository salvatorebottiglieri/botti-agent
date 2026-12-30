"""ObservabilityService — run lifecycle and fail-open debug recording (#286/#288).

Every persistence operation is fail-open: a database or recorder failure logs a
warning and returns a safe value (an untracked ``Run`` on start, ``None`` on
finish, no-op on record), never raising into the caller's turn. Debug storage is
strictly separate from the opt-in pseudonymized ``loop_events`` trace store.

Each run gets exactly one ``run_started`` event at seq 1 (when its row is
persisted) and one ``run_finished`` event from ``finish_run``; per-run event
``seq`` is gap-free and monotonic even when an event insert fails (a failed
insert does not consume a sequence number).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from cortex.observability.interfaces import DebugEventRepository, RunRepository
from cortex.observability.models import (
    RetentionPolicy,
    RetentionReport,
    Run,
    RunKind,
    RunStatus,
    retention_cutoffs,
)
from cortex.observability.repository import PostgresRunRepository

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED}
)


class ObservabilityService:
    """Published door for the Run lifecycle and structured debug events."""

    def __init__(
        self,
        repository: RunRepository | DebugEventRepository | None = None,
        debug_event_repository: DebugEventRepository | None = None,
        *,
        run_repository: RunRepository | None = None,
    ) -> None:
        default_repository: PostgresRunRepository | None = None
        if (
            repository is None
            and run_repository is None
            and debug_event_repository is None
        ):
            default_repository = PostgresRunRepository()
        chosen = repository or default_repository
        self._runs: Any = run_repository or chosen
        self._events: Any = debug_event_repository or chosen
        self._next_seq: dict[UUID, int] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._envelopes: dict[UUID, dict[str, Any]] = {}
        self._finalized: set[UUID] = set()
        self._singletons: set[tuple[UUID, str]] = set()

    def _lock_for(self, run_id: UUID) -> asyncio.Lock:
        """One lock per run serializes seq assignment and insertion."""
        lock = self._locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[run_id] = lock
        return lock

    async def start_run(
        self,
        conversation_id: UUID,
        thread_id: UUID,
        kind: str,
        *,
        goal_id: UUID | None = None,
    ) -> Run:
        """Create a Run linked to conversation/thread and persist it fail-open."""
        try:
            kind_value = RunKind(kind)
        except ValueError:
            logger.warning("Unknown run kind %r; recording as chat", kind)
            kind_value = RunKind.CHAT

        now = datetime.now(UTC)
        run = Run(
            id=uuid4(),
            conversation_id=conversation_id,
            thread_id=thread_id,
            kind=kind_value,
            status=RunStatus.RUNNING,
            goal_id=goal_id,
            started_at=now,
            created_at=now,
        )
        self._next_seq.setdefault(run.id, 1)
        self._envelopes[run.id] = {
            "run_id": str(run.id),
            "conversation_id": str(conversation_id),
            "thread_id": str(thread_id),
            "kind": kind_value.value,
            "goal_id": str(goal_id) if goal_id is not None else None,
        }
        try:
            stored = await self._runs.insert_run(run)
            result = stored if stored is not None else run
        except Exception as exc:
            logger.warning(
                "Observability: starting run %s failed; continuing untracked (%r)",
                run.id,
                exc,
            )
            return run
        self._next_seq.setdefault(result.id, 1)
        if result.id != run.id:
            self._envelopes[result.id] = self._envelopes.pop(run.id, {})
        return result

    async def finish_run(
        self,
        run_id: UUID,
        *,
        status: str,
        stop_reason: str | None = None,
        usage: dict[str, int] | None = None,
        latency_ms: int | None = None,
        error: str | None = None,
    ) -> Run | None:
        """Finish a Run; returns the stored row or None on failure/unknown."""
        try:
            status_value = RunStatus(status)
        except ValueError:
            logger.warning("Observability: unknown run status %r for %s", status, run_id)
            return None
        if status_value not in TERMINAL_RUN_STATUSES:
            logger.warning(
                "Observability: non-terminal status %r cannot finish run %s",
                status,
                run_id,
            )
            return None
        if run_id in self._finalized:
            logger.debug("Observability: run %s already finalized", run_id)
            return await self._get_run(run_id)

        fields: dict[str, Any] = {
            "status": status_value,
            "stop_reason": stop_reason,
            "latency_ms": int(round(latency_ms)) if latency_ms is not None else None,
            "error": error,
            "ended_at": datetime.now(UTC),
        }
        usage_payload: dict[str, int] = {}
        if usage is not None:
            prompt = int(usage.get("prompt_tokens", usage.get("prompt", 0)) or 0)
            completion = int(
                usage.get("completion_tokens", usage.get("completion", 0)) or 0
            )
            total = int(
                usage.get("total_tokens", usage.get("total", prompt + completion)) or 0
            )
            usage_payload = {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": total,
            }
            fields.update(usage_payload)

        try:
            stored = cast(
                "Run | None",
                await self._runs.finish_run_record(run_id, **fields),
            )
        except Exception as exc:
            logger.warning(
                "Observability: finishing run %s failed; leaving it as recorded (%r)",
                run_id,
                exc,
            )
            return None
        if stored is None:
            return None

        self._finalized.add(run_id)
        envelope = self._envelopes.get(run_id, {})
        await self.record(
            run_id,
            "run_finished",
            {
                **envelope,
                "status": status_value.value,
                "stop_reason": stop_reason,
                "latency_ms": fields["latency_ms"],
                "usage": usage_payload or None,
                "error": error,
            },
        )
        return stored

    async def _get_run(self, run_id: UUID) -> Run | None:
        try:
            return cast("Run | None", await self._runs.get_run(run_id))
        except Exception as exc:
            logger.warning(
                "Observability: reading run %s failed; returning None (%r)", run_id, exc
            )
            return None

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Run]:
        """List runs newest first; a storage failure returns an empty list."""
        lister = getattr(self._runs, "list_runs", None)
        if not callable(lister):
            return []
        try:
            runs = lister(
                thread_id, conversation_id=conversation_id, limit=limit
            )
            if hasattr(runs, "__await__"):
                runs = await runs
            return list(runs)
        except Exception as exc:
            logger.warning(
                "Observability: listing runs failed; returning empty (%r)", exc
            )
            return []

    async def record(self, run_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        """Append a debug event with the next per-run seq; fail-open, never raises.

        Sequence numbers are assigned only after a successful insert, so a
        dropped event never leaves a gap in the persisted per-run stream.
        """
        lock = self._lock_for(run_id)
        async with lock:
            if event_type in ("run_started", "run_finished") and (
                run_id,
                event_type,
            ) in self._singletons:
                logger.debug(
                    "Observability: duplicate %s for run %s ignored",
                    event_type,
                    run_id,
                )
                return
            seq = self._next_seq.get(run_id, 1)
            try:
                await self._events.insert_debug_event(
                    run_id, seq, event_type, dict(payload)
                )
            except Exception as exc:
                logger.warning(
                    "Observability: recording %s for run %s failed; event dropped (%r)",
                    event_type,
                    run_id,
                    exc,
                )
                return
            self._next_seq[run_id] = seq + 1
            if event_type in ("run_started", "run_finished"):
                self._singletons.add((run_id, event_type))


async def run_retention_cleanup(
    *,
    debug_event_repository: Any,
    transcript_repository: Any,
    now: datetime,
    policy: RetentionPolicy | None = None,
) -> RetentionReport:
    """Delete expired debug events and hidden raw transcripts only.

    Visible conversation turns and thread summaries are never touched: the
    transcript repository deletes rows only for hidden ``goal``/``background``
    threads. Safe to call repeatedly (strict ``created_at < cutoff``).
    """
    chosen = policy or RetentionPolicy()
    debug_cutoff, transcript_cutoff = retention_cutoffs(now, chosen)
    debug_events_deleted = int(
        await debug_event_repository.delete_debug_events_before(debug_cutoff)
    )
    transcript_messages_deleted = int(
        await transcript_repository.delete_hidden_transcript_messages(
            transcript_cutoff
        )
    )
    return RetentionReport(
        debug_events_deleted=debug_events_deleted,
        transcript_messages_deleted=transcript_messages_deleted,
        debug_cutoff=debug_cutoff,
        transcript_cutoff=transcript_cutoff,
    )
