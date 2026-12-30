"""Chat routes - non-streaming and streaming chat endpoints."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any
from uuid import UUID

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
from cortex.execution import ExecutionModule, NoResumableTurn, WireFrame
from cortex.rules import enqueue_turn

if TYPE_CHECKING:
    from cortex.interaction.service import InteractionService
    from cortex.rules.interfaces import FeedbackQueue
    from cortex.rules.models import Rule
    from cortex.rules.service import RuleService
    from cortex.shared.loop_events import ResponseDoneEvent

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
        # Read before the turn, as the context bundle does: the row names rules the model saw.
        rules = await _snapshot_rules(rule_service)
        max_iterations = request.max_iterations or 20

        # Sessionless branch: omitted session_id routes through execution's
        # shared-conversation seam. Test doubles without the seam keep the old
        # absent-session creation path.
        if request.session_id is None and callable(
            getattr(execution_module, "start_sessionless_turn", None)
        ):
            async def on_done(event: ResponseDoneEvent) -> None:
                await enqueue_turn(
                    feedback_queue,
                    rules,
                    event.session_id,
                    _model_text(event.message, event.notice),
                    request.message,
                )

            turn = await execution_module.start_sessionless_turn(
                user_message=request.message,
                max_iterations=max_iterations,
                stream=False,
                trace_enabled=False,
                on_done=on_done,
            )
            final_message = ""
            iterations = 0
            tools_used: list[str] = []
            error_message: str | None = None
            turn_frame_data: dict[str, Any] = {}
            async for frame in turn.frames:
                if frame.event == "turn":
                    turn_frame_data = dict(frame.data)
                elif frame.event == "done":
                    final_message = str(frame.data.get("final_message", ""))
                    iterations = int(frame.data.get("iterations", 0))
                    tools_used = list(frame.data.get("tool_calls", []))
                elif frame.event == "error":
                    error_message = str(frame.data.get("error") or "Chat failed")
            if error_message is not None:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={"error": "internal_error", "detail": error_message},
                )
            thread_id = turn.thread_id or turn.session_id
            if thread_id is None:
                raw_thread = turn_frame_data.get("thread_id") or turn_frame_data.get("session_id")
                thread_id = UUID(raw_thread) if raw_thread else None
            if thread_id is None:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail={"error": "internal_error", "detail": "Missing resolved thread id"},
                )
            conversation_id = turn.conversation_id
            if conversation_id is None and turn_frame_data.get("conversation_id"):
                conversation_id = UUID(str(turn_frame_data["conversation_id"]))
            run_id = turn.run_id
            if run_id is None and turn_frame_data.get("run_id"):
                run_id = UUID(str(turn_frame_data["run_id"]))
            return ChatResponse(
                session_id=thread_id,
                conversation_id=conversation_id,
                thread_id=thread_id,
                run_id=run_id,
                message=final_message,
                iterations=iterations,
                tools_used=tools_used,
            )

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

        # Run chat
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
            conversation_id=getattr(session, "conversation_id", None),
            thread_id=session_id,
            run_id=None,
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
    through the same policy. The turn runs detached in execution
    (``start_turn``) and this response only reads its buffered frames:
    every frame carries ``id: <seq>``, opening at seq 1 with the ``turn``
    frame, then the shipped frames (unchanged names and payload fields).

    Events emitted:
    - turn: The turn opened, carrying turn_id and session_id
    - thinking: Agent is thinking
    - text: Text delta
    - tool_start: Tool execution starting
    - tool_done: Tool execution completed
    - ask_user: The loop is asking a clarifying question
    - consent_requested: The loop is waiting for host-call consent
    - done: Response complete
    - error: Error occurred
    """
    max_iterations = request.max_iterations or 20
    # Read before the turn, as the context bundle does: the row names rules the model saw.
    rules = await _snapshot_rules(rule_service)

    if request.session_id is None and callable(
        getattr(execution_module, "start_sessionless_turn", None)
    ):
        async def on_done_sessionless(event: ResponseDoneEvent) -> None:
            await enqueue_turn(
                feedback_queue,
                rules,
                event.session_id,
                _model_text(event.message, event.notice),
                request.message,
            )

        try:
            stream = await execution_module.start_sessionless_turn(
                user_message=request.message,
                max_iterations=max_iterations,
                stream=request.stream,
                trace_enabled=False,
                on_done=on_done_sessionless,
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error": "internal_error", "detail": str(e)},
            ) from e
        return _streaming_response(stream.frames)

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

    async def on_done(event: ResponseDoneEvent) -> None:
        # Before the done frame: the row exists before the client sees the answer.
        await enqueue_turn(
            feedback_queue,
            rules,
            session_id,
            _model_text(event.message, event.notice),
            request.message,
        )

    stream = execution_module.start_turn(
        session_id=session_id,
        user_message=request.message,
        max_iterations=max_iterations,
        stream=request.stream,
        # The session is resolved before the stream starts; its opt-in
        # trace flag gates loop-event capture for this turn (#112 T2).
        trace_enabled=session.trace_enabled,
        on_done=on_done,
    )
    return _streaming_response(stream.frames)


@router.get(
    "/stream/resume",
    summary="Resume a buffered chat turn (streaming SSE)",
    description=(
        "Replay the buffered frames with seq > after, then continue live until "
        "the turn's terminal frame (done | error)."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Unauthorized"},
        404: {"model": ErrorResponse, "description": "Session or turn not resumable"},
        422: {"model": ErrorResponse, "description": "Validation error"},
    },
)
async def chat_stream_resume(
    turn_id: str,
    after: int,
    session_id: UUID | None = None,
    key: str = Depends(get_api_key),
    interaction_service: InteractionService = Depends(get_interaction_service),
    execution_module: ExecutionModule = Depends(get_execution_module),
) -> StreamingResponse:
    """
    Resume a cut chat turn using Server-Sent Events.

    With ``session_id`` supplied the legacy per-session check runs first
    (existing 404 ``not_found``); with it omitted the owning thread is
    resolved from ``turn_id`` in the turn buffer. Either way the turn is
    validated synchronously so an absent, expired, superseded, mismatched,
    wrong-turn or past-the-end cursor answers ``404 no_resumable_turn`` before
    any byte of stream. Success replays ``seq > after`` and, while the turn is
    still running, continues live until ``done`` or ``error``.
    """
    if session_id is not None:
        session = await interaction_service.get_session(session_id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "not_found", "detail": "Session not found"},
            )
        try:
            stream = execution_module.resume_turn(session_id, turn_id, after)
        except NoResumableTurn as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "no_resumable_turn", "detail": str(exc)},
            ) from exc
        return _streaming_response(stream.frames)

    try:
        stream = execution_module.resume_turn(
            session_id=None, turn_id=turn_id, after=after
        )
    except NoResumableTurn as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": "no_resumable_turn", "detail": str(exc)},
        ) from exc
    return _streaming_response(stream.frames)


async def _sse_stream(frames: AsyncIterator[WireFrame]) -> AsyncIterator[str]:
    """Format each turn frame as an SSE block for StreamingResponse."""
    async for frame in frames:
        yield _sse_frame(frame)


def _sse_frame(frame: WireFrame) -> str:
    """Format one turn frame with its monotonic id and wire event name."""
    return (
        f"id: {frame.seq}\nevent: {frame.event}\n"
        f"data: {json.dumps(frame.data)}\n\n"
    )


def _streaming_response(frames: AsyncIterator[WireFrame]) -> StreamingResponse:
    """Wrap a turn's frames in the shipped text/event-stream response."""
    return StreamingResponse(
        _sse_stream(frames),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering
        },
    )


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
