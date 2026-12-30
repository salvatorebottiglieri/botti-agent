"""Conversation routes - the single visible conversation read model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query, status

from cortex.api.auth import get_api_key
from cortex.api.dependencies import get_thread_repository
from cortex.api.schemas import (
    ConversationMessageResponse,
    ConversationPageResponse,
    ConversationResponse,
    ConversationTurnResponse,
)

if TYPE_CHECKING:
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
