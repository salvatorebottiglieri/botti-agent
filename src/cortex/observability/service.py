"""ObservabilityService — run lifecycle and fail-open debug recording (#286).

Every persistence operation is fail-open: a database or recorder failure logs a
warning and returns a safe value (an untracked ``Run`` on start, ``None`` on
finish, no-op on record), never raising into the caller's turn. Debug storage is
strictly separate from the opt-in pseudonymized ``loop_events`` trace store.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from cortex.observability.interfaces import DebugEventRepository, RunRepository
from cortex.observability.models import Run, RunKind, RunStatus
from cortex.observability.repository import PostgresRunRepository

logger = logging.getLogger(__name__)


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

        run = Run(
            id=uuid4(),
            conversation_id=conversation_id,
            thread_id=thread_id,
            kind=kind_value,
            status=RunStatus.RUNNING,
            goal_id=goal_id,
            started_at=datetime.now(UTC),
            created_at=datetime.now(UTC),
        )
        self._next_seq.setdefault(run.id, 1)
        try:
            stored = await self._runs.insert_run(run)
            return stored if stored is not None else run
        except Exception as exc:
            logger.warning(
                "Observability: starting run %s failed; continuing untracked (%r)",
                run.id,
                exc,
            )
            return run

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

        fields: dict[str, Any] = {
            "status": status_value,
            "stop_reason": stop_reason,
            "latency_ms": int(round(latency_ms)) if latency_ms is not None else None,
            "error": error,
            "ended_at": datetime.now(UTC),
        }
        if usage is not None:
            prompt = int(usage.get("prompt_tokens", usage.get("prompt", 0)) or 0)
            completion = int(
                usage.get("completion_tokens", usage.get("completion", 0)) or 0
            )
            total = int(
                usage.get("total_tokens", usage.get("total", prompt + completion)) or 0
            )
            fields.update(
                {
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "total_tokens": total,
                }
            )

        try:
            return cast(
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
        """Append a debug event with the next per-run seq; fail-open, never raises."""
        seq = self._next_seq.get(run_id, 1)
        self._next_seq[run_id] = seq + 1
        try:
            await self._events.insert_debug_event(run_id, seq, event_type, dict(payload))
        except Exception as exc:
            logger.warning(
                "Observability: recording %s for run %s failed; event dropped (%r)",
                event_type,
                run_id,
                exc,
            )
