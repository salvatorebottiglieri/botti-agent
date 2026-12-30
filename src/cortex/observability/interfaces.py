"""Repository interfaces for the observability module (#286)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any
from uuid import UUID

from cortex.observability.models import DebugEvent, Run


class RunRepository(ABC):
    """Persistence contract for run lifecycle rows."""

    @abstractmethod
    async def insert_run(self, run: Run) -> Run:
        """Persist a new run and return the stored row."""
        ...

    @abstractmethod
    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None:
        """Update the run with the given fields; None when the run is unknown."""
        ...

    @abstractmethod
    async def get_run(self, run_id: UUID) -> Run | None:
        """Return a run by id, or None when it does not exist."""
        ...

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Run]:
        """List runs newest first (optionally by thread/conversation).

        Defaults to an empty list so a minimal fake repository stays
        source-compatible; Postgres queries ``runs`` ordered by creation.
        """
        return []

    async def count_runs_for_thread(self, thread_id: UUID) -> int:
        """Count the runs linked to one thread; default derives from list_runs."""
        return len(await self.list_runs(thread_id, limit=1000))

    async def list_debug_events(
        self,
        run_id: UUID,
        after_seq: int = 0,
        limit: int = 500,
    ) -> list[DebugEvent]:
        """Read a run's ordered debug events through the combined door.

        Defaults to an empty list so a minimal RunRepository fake stays
        source-compatible; Postgres implements it on the same repository.
        """
        return []

class DebugEventRepository(ABC):
    """Persistence contract for append-only debug events."""

    @abstractmethod
    async def insert_debug_event(
        self,
        run_id: UUID,
        seq: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> DebugEvent:
        """Append one debug event for a run and return the stored row."""
        ...

    @abstractmethod
    async def list_debug_events(
        self,
        run_id: UUID,
        after_seq: int = 0,
        limit: int = 500,
    ) -> list[DebugEvent]:
        """List a run's debug events ordered by seq (oldest first)."""
        ...

    async def delete_debug_events_before(self, cutoff: datetime) -> int:
        """Delete debug events created strictly before ``cutoff``.

        Defaults to zero so a minimal fake repository stays source-compatible;
        Postgres deletes only from ``debug_events``.
        """
        return 0
