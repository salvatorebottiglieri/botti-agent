"""Conversation routes - the single visible conversation read model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_consent_gate, get_thread_repository
from cortex.api.schemas import (
    ConversationMessageResponse,
    ConversationPageResponse,
    ConversationPendingConsent,
    ConversationResponse,
    ConversationTurnResponse,
)
from cortex.execution import find_consent_thread
from cortex.sessions import DEFAULT_CONVERSATION_ID
from cortex.shared.access import CONSENT_OPTIONS

if TYPE_CHECKING:
    from cortex.agentic.consent import ConsentGate
    from cortex.sessions.interfaces import ThreadRepository

router = APIRouter(tags=["conversation"])


@router.get(
    "/conversation",
    response_model=ConversationPageResponse,
    summary="Read the single conversation",
    description=(
        "Returns the one Conversation identity and its visible turns "
        "(main, topic and legacy threads) ordered chronologically, grouped by "
        "(thread, run) and paginated with limit/before/next_before."
    ),
)
async def read_conversation(
    limit: int = Query(50, ge=1, le=200),
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    key: str = Depends(get_api_key),
) -> ConversationPageResponse:
    """Read the conversation identity and its visible turns."""
    conversation = await thread_repo.get_default_conversation()
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "error": "internal_error",
                "detail": "Default conversation not found",
            },
        )
    page = await thread_repo.conversation_turns(
        conversation.id, limit=limit, before=before
    )
    return ConversationPageResponse(
        conversation=ConversationResponse(
            id=conversation.id,
            title=conversation.title,
            created_at=conversation.created_at,
        ),
        turns=[
            ConversationTurnResponse(
                thread_id=turn.thread_id,
                run_id=turn.run_id,
                thread_kind=str(turn.thread_kind),
                started_at=turn.started_at,
                messages=[
                    ConversationMessageResponse(
                        id=message.id,
                        role=str(message.role),
                        content=message.content,
                        tool_calls=message.tool_calls,
                        tool_call_id=message.tool_call_id,
                        created_at=message.created_at,
                    )
                    for message in turn.messages
                ],
            )
            for turn in page.turns
        ],
        next_before=page.next_before,
    )


async def _resolve_conversation_id(thread_repo: ThreadRepository) -> UUID:
    getter = getattr(thread_repo, "get_default_conversation", None)
    if callable(getter):
        try:
            conversation = await getter()
        except Exception:
            conversation = None
        if conversation is not None:
            return cast("UUID", conversation.id)
    return DEFAULT_CONVERSATION_ID


def _run_time_key(run: Any) -> float:
    for attribute in ("created_at", "started_at"):
        value = getattr(run, attribute, None)
        timestamp = getattr(value, "timestamp", None)
        if callable(timestamp):
            return float(timestamp())
        if isinstance(value, int | float) and not isinstance(value, bool):
            return float(value)
    return 0.0


async def _run_id_from_app_state(thread_id: UUID) -> UUID | None:
    """Best-effort latest run id when the app state carries a run store."""
    try:
        from cortex.api.dependencies import get_app_state
    except Exception:
        return None
    try:
        state = get_app_state()
    except Exception:
        return None
    for key in ("run_repository", "observability_service", "observability"):
        source = state.get(key) if isinstance(state, dict) else None
        if source is None:
            continue
        lister = getattr(source, "list_runs", None)
        if not callable(lister):
            continue
        try:
            runs = lister(thread_id)
            if hasattr(runs, "__await__"):
                runs = await runs
            values = list(runs or [])
        except Exception:
            continue
        if values:
            latest = max(values, key=_run_time_key)
            raw = getattr(latest, "id", None)
            if isinstance(raw, UUID):
                return raw
            if isinstance(raw, str):
                try:
                    return UUID(raw)
                except ValueError:
                    continue
    return None


async def _latest_run_id(thread_repo: ThreadRepository, thread: Any) -> UUID | None:
    thread_id = getattr(thread, "id", None)
    if thread_id is None:
        return None
    for name in ("latest_run_id", "latest_run_for_thread", "latest_run"):
        method = getattr(thread_repo, name, None)
        if not callable(method):
            continue
        try:
            value = method(thread_id)
            if hasattr(value, "__await__"):
                value = await value
        except Exception:
            continue
        if value is None:
            continue
        if isinstance(value, UUID):
            return value
        if isinstance(value, str):
            try:
                return UUID(value)
            except ValueError:
                continue
        candidate = getattr(value, "id", None)
        if isinstance(candidate, UUID):
            return candidate
        if isinstance(candidate, str):
            try:
                return UUID(candidate)
            except ValueError:
                continue
    metadata = getattr(thread, "metadata", None) or {}
    if isinstance(metadata, dict):
        raw = metadata.get("run_id") or metadata.get("latest_run_id")
        if isinstance(raw, UUID):
            return raw
        if isinstance(raw, str):
            try:
                return UUID(raw)
            except ValueError:
                return None
    return await _run_id_from_app_state(thread_id)


@router.get(
    "/conversation/pending-consent",
    response_model=ConversationPendingConsent,
    summary="Read the conversation's pending consent",
    description=(
        "Returns the answerable pending consent across the conversation's "
        "interactive threads (earliest expires_at when several), or 404 "
        "when none is answerable. Read-only."
    ),
)
async def read_conversation_pending_consent(
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    consent_gate: ConsentGate | None = Depends(get_consent_gate),
    key: str = Depends(get_api_key),
) -> ConversationPendingConsent:
    """Read the conversation's answerable pending consent, or 404."""
    if consent_gate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "No pending consent"},
        )
    conversation_id = await _resolve_conversation_id(thread_repo)
    thread = await find_consent_thread(conversation_id, thread_repo, consent_gate)
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "No pending consent"},
        )
    pending = consent_gate.pending_consent(thread.id)
    if pending is None:
        # The pending expired between the two reads: never answerable.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "not_found", "detail": "No pending consent"},
        )
    return ConversationPendingConsent(
        conversation_id=conversation_id,
        thread_id=thread.id,
        session_id=thread.id,
        run_id=await _latest_run_id(thread_repo, thread),
        tool_name=pending.call.name,
        tool_call_id=pending.call.id,
        question=pending.question,
        options=list(CONSENT_OPTIONS),
    )
