"""Read-only authenticated debug routes for the observability seam (#288).

Exposes searchable/filterable hidden threads, a thread's runs and internal
transcript, a run record and its ordered debug events. Every route is a GET
under the existing bearer auth; no route mutates data and none reads or writes
the opt-in ``loop_events`` trace store.
"""

from __future__ import annotations

import inspect
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_run_repository, get_thread_repository
from cortex.api.schemas import (
    DebugEventPageResponse,
    DebugEventResponse,
    DebugRunResponse,
    DebugRunResponseEnvelope,
    DebugThreadDetailResponse,
    DebugThreadMessageResponse,
    DebugThreadPageResponse,
    DebugThreadSummaryResponse,
)
from cortex.observability import Run
from cortex.sessions import DEFAULT_CONVERSATION_ID

if TYPE_CHECKING:
    from cortex.observability import RunRepository
    from cortex.sessions.interfaces import ThreadRepository

router = APIRouter(prefix="/debug", tags=["debug"])

ThreadKindFilter = Literal["main", "topic", "goal", "background", "legacy"]
ThreadStateFilter = Literal["created", "active", "idle", "ended"]


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def _run_count_for(thread: Any, run_repo: RunRepository | None) -> int:
    stored = int(getattr(thread, "run_count", 0) or 0)
    if run_repo is None:
        return stored
    counted: int | None = None
    counter = getattr(run_repo, "count_runs_for_thread", None)
    if callable(counter):
        try:
            counted = int(await _maybe_await(counter(thread.id)))
        except Exception:
            counted = None
    if counted is None:
        lister = getattr(run_repo, "list_runs", None)
        if callable(lister):
            try:
                runs = await _maybe_await(lister(thread.id))
                counted = len(list(runs or []))
            except Exception:
                counted = None
    return max(stored, counted or 0)


async def _run_count(thread: Any, run_repo: RunRepository | None) -> int:
    return await _run_count_for(thread, run_repo)


def _thread_summary(thread: Any, run_count: int) -> DebugThreadSummaryResponse:
    kind = getattr(thread, "kind", "")
    state = getattr(thread, "state", "")
    return DebugThreadSummaryResponse(
        id=thread.id,
        conversation_id=getattr(thread, "conversation_id", None)
        or DEFAULT_CONVERSATION_ID,
        kind=str(kind),
        state=str(state),
        title=getattr(thread, "title", "") or "",
        summary=getattr(thread, "summary", None),
        message_count=int(getattr(thread, "message_count", 0) or 0),
        run_count=run_count,
        last_activity_at=getattr(thread, "last_activity_at")
        or getattr(thread, "created_at"),
        created_at=getattr(thread, "created_at"),
    )


def _run_response(run: Run) -> DebugRunResponse:
    return DebugRunResponse(
        id=run.id,
        conversation_id=run.conversation_id,
        thread_id=run.thread_id,
        kind=str(run.kind),
        status=str(run.status),
        stop_reason=run.stop_reason,
        goal_id=run.goal_id,
        started_at=run.started_at,
        ended_at=run.ended_at,
        latency_ms=run.latency_ms,
        prompt_tokens=run.prompt_tokens,
        completion_tokens=run.completion_tokens,
        total_tokens=run.total_tokens,
        error=run.error,
        metadata=dict(run.metadata or {}),
    )


def _run_time_key(run: Any) -> float:
    for attribute in ("created_at", "started_at"):
        value = getattr(run, attribute, None)
        timestamp = getattr(value, "timestamp", None)
        if callable(timestamp):
            return float(timestamp())
    return 0.0


async def _runs_for_thread(thread_id: UUID, run_repo: RunRepository | None) -> list[Any]:
    if run_repo is None:
        return []
    lister = getattr(run_repo, "list_runs", None)
    if not callable(lister):
        return []
    runs: Any = None
    try:
        runs = lister(thread_id)
        if inspect.isawaitable(runs):
            runs = await runs
    except TypeError:
        try:
            runs = lister(thread_id=thread_id)
            if inspect.isawaitable(runs):
                runs = await runs
        except Exception:
            return []
    except Exception:
        return []
    values = list(runs or [])
    values.sort(key=_run_time_key, reverse=True)
    return values


async def _messages_for_thread(
    thread_repo: ThreadRepository,
    thread_id: UUID,
    *,
    limit: int,
    before: datetime | None,
) -> list[Any]:
    for name in (
        "list_thread_messages",
        "get_thread_messages",
        "thread_messages",
        "messages_for_thread",
        "get_messages",
    ):
        lister = getattr(thread_repo, name, None)
        if not callable(lister):
            continue
        try:
            try:
                result = lister(thread_id, limit=limit, before=before)
            except TypeError:
                result = lister(thread_id, limit, before)
            values = list(await _maybe_await(result) or [])
        except Exception:
            continue
        if values:
            return values
    store = getattr(thread_repo, "messages", None)
    if isinstance(store, dict):
        return list(store.get(thread_id, []))
    return []


@router.get(
    "/threads",
    response_model=DebugThreadPageResponse,
    summary="Search hidden threads",
    description=(
        "Read-only search/filter across all hidden threads (main, topic, goal, "
        "background, legacy): q searches title, summary and message content."
    ),
)
async def list_debug_threads(
    q: str | None = None,
    kind: ThreadKindFilter | None = None,
    state: ThreadStateFilter | None = None,
    limit: int = Query(50, ge=1, le=200),
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    run_repo: RunRepository | None = Depends(get_run_repository),
    key: str = Depends(get_api_key),
) -> DebugThreadPageResponse:
    """Return a page of hidden threads matching the search/filter."""
    try:
        page = await thread_repo.search_threads(
            q=q,
            kind=kind,
            state=state,
            limit=limit,
            before=before,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "internal_error", "detail": str(exc)},
        ) from exc
    items = [
        _thread_summary(thread, await _run_count(thread, run_repo))
        for thread in page.items
    ]
    return DebugThreadPageResponse(items=items, next_before=page.next_before)


@router.get(
    "/threads/{thread_id}",
    response_model=DebugThreadDetailResponse,
    summary="Inspect one hidden thread",
    description=(
        "Read-only full hidden thread view: summary, newest-first runs and "
        "paginated messages (including goal/background internal transcripts)."
    ),
)
async def get_debug_thread(
    thread_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    run_repo: RunRepository | None = Depends(get_run_repository),
    key: str = Depends(get_api_key),
) -> DebugThreadDetailResponse:
    """Return a hidden thread's summary, runs and messages."""
    try:
        thread = await thread_repo.get_thread_by_id(thread_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "internal_error", "detail": str(exc)},
        ) from exc
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "Thread not found"},
        )
    runs = await _runs_for_thread(thread_id, run_repo)
    messages = await _messages_for_thread(
        thread_repo, thread_id, limit=limit, before=before
    )
    run_count = max(
        int(getattr(thread, "run_count", 0) or 0),
        len(runs) if run_repo is None else await _run_count(thread, run_repo),
    )
    thread_summary = _thread_summary(thread, run_count)
    message_count = max(
        int(getattr(thread, "message_count", 0) or 0), len(messages)
    )
    thread_summary.message_count = message_count
    return DebugThreadDetailResponse(
        thread=thread_summary,
        runs=[_run_response(run) for run in runs],
        messages=[
            DebugThreadMessageResponse(
                id=message.id,
                thread_id=getattr(message, "session_id", thread_id) or thread_id,
                run_id=getattr(message, "run_id", None),
                role=str(message.role),
                content=message.content,
                tool_calls=getattr(message, "tool_calls", None),
                tool_call_id=getattr(message, "tool_call_id", None),
                created_at=message.created_at,
            )
            for message in messages
        ],
    )


@router.get(
    "/runs/{run_id}",
    response_model=DebugRunResponseEnvelope,
    summary="Inspect one run",
    description="Read-only Run record (status, timing, token usage, error).",
)
async def get_debug_run(
    run_id: UUID,
    run_repo: RunRepository | None = Depends(get_run_repository),
    key: str = Depends(get_api_key),
) -> DebugRunResponseEnvelope:
    """Return one Run by id, or 404."""
    run: Run | None = None
    if run_repo is not None:
        try:
            run = cast("Run | None", await _maybe_await(run_repo.get_run(run_id)))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error": "internal_error", "detail": str(exc)},
            ) from exc
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "Run not found"},
        )
    return DebugRunResponseEnvelope(run=_run_response(run))


@router.get(
    "/runs/{run_id}/events",
    response_model=DebugEventPageResponse,
    summary="Read a run's ordered debug events",
    description=(
        "Read-only debug event stream for one run, ordered by per-run seq and "
        "filtered by seq > after_seq."
    ),
)
async def get_debug_run_events(
    run_id: UUID,
    after_seq: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    run_repo: RunRepository | None = Depends(get_run_repository),
    key: str = Depends(get_api_key),
) -> DebugEventPageResponse:
    """Return ordered debug events for a run, or 404 when the run is missing."""
    run: Run | None = None
    if run_repo is not None:
        try:
            run = cast("Run | None", await _maybe_await(run_repo.get_run(run_id)))
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error": "internal_error", "detail": str(exc)},
            ) from exc
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "Run not found"},
        )
    events: list[Any] = []
    if run_repo is not None:
        lister = getattr(run_repo, "list_debug_events", None)
        if callable(lister):
            try:
                events = list(
                    await _maybe_await(
                        lister(run_id, after_seq=after_seq, limit=limit)
                    )
                )
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={"error": "internal_error", "detail": str(exc)},
                ) from exc
    events.sort(key=lambda event: event.seq)
    next_after_seq = events[-1].seq if len(events) >= limit and events else None
    return DebugEventPageResponse(
        events=[
            DebugEventResponse(
                id=int(event.id),
                run_id=event.run_id,
                conversation_id=event.conversation_id,
                thread_id=event.thread_id,
                seq=int(event.seq),
                event_type=str(event.event_type),
                payload=dict(event.payload or {}),
                created_at=event.created_at,
            )
            for event in events
        ],
        next_after_seq=next_after_seq,
    )
