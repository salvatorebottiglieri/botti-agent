"""Chat routes - non-streaming and streaming chat endpoints."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from cortex.api.auth import get_api_key
from cortex.api.dependencies import (
    get_execution_module,
    get_feedback_queue,
    get_interaction_service,
    get_rule_service,
)
from cortex.api.schemas import ChatRequest, ChatResponse, ErrorResponse
from cortex.rules import enqueue_turn
from cortex.shared.loop_events import (
    AskUserEvent,
    ConsentRequestedEvent,
    ErrorEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)

if TYPE_CHECKING:
    from cortex.execution.module import ExecutionModule
    from cortex.interaction.service import InteractionService
    from cortex.rules.interfaces import FeedbackQueue
    from cortex.rules.models import Rule
    from cortex.rules.service import RuleService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post(
    "",
    summary="Chat completion (non-streaming)",
    description="Send a message and receive a response from the agent.",
    responses={
        400: {"model": ErrorResponse, "description": "Bad request"},
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        422: {"model": ErrorResponse, "description": "Validation error"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    },
)
async def chat(
    request: ChatRequest,
    key: str = Depends(get_api_key),
    interaction_service: InteractionService = Depends(get_interaction_service),
    execution_module: ExecutionModule = Depends(get_execution_module),
    rule_service: RuleService = Depends(get_rule_service),
    feedback_queue: FeedbackQueue = Depends(get_feedback_queue),
) -> ChatResponse:
    """
    Non-streaming chat endpoint.

    Args:
        request: Chat request with message and optional session_id
        key: API key (validated by dependency)
        interaction_service: For session management
        execution_module: For running the agentic loop

    Returns:
        ChatResponse with message, iterations, tools_used
    """
    try:
        # Get or create session; a provided-but-unknown session_id is a 404
        if request.session_id:
            session = await interaction_service.get_session(request.session_id)
            if not session:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={"error": "not_found", "detail": "Session not found"},
                )
        session = await interaction_service.get_or_create_session(request.session_id)
        session_id = session.id

        # Read before the turn, as the context bundle does: the row names rules the model saw.
        rules = await _snapshot_rules(rule_service)

        # Run chat
        max_iterations = request.max_iterations or 20

        response = await execution_module.run_chat(
            session_id=session_id,
            user_message=request.message,
            max_iterations=max_iterations,
        )

        # After the answer: a slow or failing classifier never delays the reply.
        await enqueue_turn(
            feedback_queue,
            rules,
            session_id,
            _model_text(response.message, response.notice),
            request.message,
        )

        return ChatResponse(
            session_id=session_id,
            message=response.message,
            iterations=response.iterations,
            tools_used=response.tools_used or [],
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error": "internal_error", "detail": str(e)},
        )


@router.post(
    "/stream",
    summary="Chat completion (streaming SSE)",
    description="Send a message and receive a streaming response via Server-Sent Events.",
)
async def chat_stream(
    request: ChatRequest,
    key: str = Depends(get_api_key),
    interaction_service: InteractionService = Depends(get_interaction_service),
    execution_module: ExecutionModule = Depends(get_execution_module),
    rule_service: RuleService = Depends(get_rule_service),
    feedback_queue: FeedbackQueue = Depends(get_feedback_queue),
) -> StreamingResponse:
    """
    Streaming chat endpoint using Server-Sent Events.

    Session resolution happens before the stream starts: a provided
    session_id that does not exist is an HTTP 404 (same as the
    non-streaming endpoint); an absent session_id creates a session
    through the same policy. The stream itself only iterates
    ``execution_module.stream_chat()`` and maps each LoopEvent to an
    SSE frame (one vocabulary — the event_type IS the wire name).

    Events emitted:
    - thinking: Agent is thinking
    - text: Text delta
    - tool_start: Tool execution starting
    - tool_done: Tool execution completed
    - done: Response complete
    - error: Error occurred
    """
    # Get or create session (before the stream, same policy as non-streaming);
    # a provided-but-unknown session_id is a 404
    if request.session_id:
        session = await interaction_service.get_session(request.session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "detail": "Session not found"},
            )
    session = await interaction_service.get_or_create_session(request.session_id)
    session_id = session.id

    max_iterations = request.max_iterations or 20

    async def event_generator() -> AsyncGenerator[str, None]:
        rules = await _snapshot_rules(rule_service)
        try:
            async for event in execution_module.stream_chat(
                session_id=session_id,
                user_message=request.message,
                max_iterations=max_iterations,
                stream=request.stream,
                # The session is resolved before the stream starts; its opt-in
                # trace flag gates loop-event capture for this turn (#112 T2).
                trace_enabled=session.trace_enabled,
            ):
                match event:
                    case ThinkingEvent():
                        yield _sse_event("thinking", {"message": event.message})
                    case TextDeltaEvent():
                        yield _sse_event("text", {"delta": event.delta})
                    case ToolStartEvent():
                        yield _sse_event(
                            "tool_start",
                            {
                                "tool_name": event.tool_name,
                                "tool_call_id": event.tool_call_id,
                            },
                        )
                    case ToolResultEvent():
                        yield _sse_event(
                            "tool_done",
                            {
                                "tool_name": event.tool_name,
                                "tool_call_id": event.tool_call_id,
                                "success": event.success,
                                "output": event.output,
                                "error": event.error,
                                "execution_time_ms": event.execution_time_ms,
                            },
                        )
                    case AskUserEvent():
                        # The loop paused to ask the user; carry the question and
                        # any model-suggested options for the UI to render as
                        # choices. A `done` frame still follows to close the turn.
                        yield _sse_event(
                            "ask_user",
                            {
                                "question": event.question,
                                "options": event.options,
                            },
                        )
                    case ConsentRequestedEvent():
                        # The loop paused until the user approves or denies a
                        # host call; carry the question and the three answers.
                        # A `done` frame still follows to close the turn.
                        yield _sse_event(
                            "consent_requested",
                            {
                                "tool_name": event.tool_name,
                                "tool_call_id": event.tool_call_id,
                                "question": event.question,
                                "options": event.options,
                            },
                        )
                    case ResponseDoneEvent():
                        # Before the done frame: the row exists before the client sees the answer.
                        await enqueue_turn(
                            feedback_queue,
                            rules,
                            session_id,
                            _model_text(event.message, event.notice),
                            request.message,
                        )
                        yield _sse_event(
                            "done",
                            {
                                "final_message": event.message,
                                "tool_calls": event.tools_used,
                                "iterations": event.iterations,
                            },
                        )
                    case ErrorEvent():
                        # Terminal frame; the loop's reraise stays silent for
                        # expected conditions (e.g. max_iterations).
                        yield _sse_event("error", {"error": event.error, "code": event.code})
                        return
                    case _:
                        # Unknown event types are logged and skipped from the
                        # wire — dropped, but not silent.
                        logger.warning(f"Unhandled loop event: {type(event).__name__}")
        except Exception as exc:
            # Unexpected adapter errors (bugs, serialization) — logged, not silent.
            logger.exception("Unexpected error streaming chat events")
            yield _sse_event("error", {"error": str(exc), "code": None})
            raise

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


def _sse_event(event_type: str, data: dict[str, Any]) -> str:
    """Format data as an SSE event."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


async def _snapshot_rules(rule_service: RuleService) -> list[Rule]:
    """The turn's rules before the turn; a failure costs attribution, not the turn."""
    try:
        return await rule_service.list_active()
    except Exception:
        logger.warning("Reading the active rules failed; not attributing this turn", exc_info=True)
        return []


def _model_text(message: str, notice: str | None) -> str:
    """The assistant turn as the model produced it: the promotion line dropped."""
    return message.removeprefix(f"{notice}\n") if notice else message
