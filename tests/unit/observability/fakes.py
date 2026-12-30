"""In-memory fakes for observability tests (#286)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from cortex.observability import DebugEvent, DebugEventRepository, Run, RunRepository


class InMemoryRunRepository(RunRepository, DebugEventRepository):
    """A complete in-memory runs/debug_events store with failure switches."""

    def __init__(self) -> None:
        self.runs: dict[UUID, Run] = {}
        self.events: list[DebugEvent] = []
        self._next_event_id = 1
        self.fail_insert_run: Exception | None = None
        self.fail_finish_run: Exception | None = None
        self.fail_insert_event: Exception | None = None
        self.insert_run_calls: list[Run] = []
        self.finish_calls: list[tuple[UUID, dict[str, Any]]] = []
        self.event_calls: list[tuple[UUID, int, str, dict[str, Any]]] = []

    async def insert_run(self, run: Run) -> Run:
        self.insert_run_calls.append(run)
        if self.fail_insert_run is not None:
            raise self.fail_insert_run
        self.runs[run.id] = run.model_copy(deep=True)
        return run

    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None:
        self.finish_calls.append((run_id, dict(fields)))
        if self.fail_finish_run is not None:
            raise self.fail_finish_run
        run = self.runs.get(run_id)
        if run is None:
            return None
        updated = run.model_copy(update=fields)
        self.runs[run_id] = updated
        return updated

    async def get_run(self, run_id: UUID) -> Run | None:
        return self.runs.get(run_id)

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Run]:
        matches = [
            run
            for run in self.runs.values()
            if (thread_id is None or run.thread_id == thread_id)
            and (conversation_id is None or run.conversation_id == conversation_id)
        ]
        matches.sort(key=lambda run: (run.created_at, str(run.id)), reverse=True)
        return matches[:limit]

    async def insert_debug_event(
        self,
        run_id: UUID,
        seq: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> DebugEvent:
        self.event_calls.append((run_id, seq, event_type, payload))
        if self.fail_insert_event is not None:
            raise self.fail_insert_event
        run = self.runs.get(run_id)
        if run is None:
            raise LookupError(f"run {run_id} not found")
        event = DebugEvent(
            id=self._next_event_id,
            run_id=run_id,
            conversation_id=run.conversation_id,
            thread_id=run.thread_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
            created_at=datetime.now(UTC),
        )
        self._next_event_id += 1
        self.events.append(event)
        return event

    async def list_debug_events(
        self,
        run_id: UUID,
        after_seq: int = 0,
        limit: int = 500,
    ) -> list[DebugEvent]:
        matches = [e for e in self.events if e.run_id == run_id and e.seq > after_seq]
        matches.sort(key=lambda e: e.seq)
        return matches[:limit]


class FailingRepository(InMemoryRunRepository):
    """Every persistence call fails; the service must remain fail-open."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_insert_run = RuntimeError("runs unavailable")
        self.fail_finish_run = RuntimeError("runs unavailable")
        self.fail_insert_event = RuntimeError("debug_events unavailable")


def make_uuid():
    return uuid4()
