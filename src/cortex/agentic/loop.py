"""AgentLoop - Core agentic loop: Think → Act → Observe → Respond."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from cortex.agentic.models import (
    ChatResponse,
    Decision,
    DecisionType,
    GoalResult,
    MaxIterationsError,
    Mode,
)
from cortex.events import EventEmitter
from cortex.sessions.models import Message, MessageRole, SessionState
from cortex.shared.loop_events import (
    AskUserEvent,
    ErrorEvent,
    LoopEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from cortex.tools import ASK_USER_CONTROL, ASK_USER_TOOL_NAME

if TYPE_CHECKING:
    from cortex.agentic.context_builder import ContextBuilder
    from cortex.agentic.executor import LoopExecutor
    from cortex.agentic.notices import PromotionNotices
    from cortex.agentic.reasoner import Reasoner
    from cortex.events import EventBus
    from cortex.llm.models import UsageStats
    from cortex.sessions.interfaces import SessionRepository

logger = logging.getLogger(__name__)


class AgentLoop:
    """
    Core agentic loop: Think → Act → Observe → Respond

    Two modes:
    - CHAT: Interactive conversation
    - GOAL: Background task execution

    The loop:
    1. Context: Build context from session, memory, tools
    2. Think: Ask LLM to reason and decide
    3. Act: Execute tools if needed
    4. Observe: Collect results
    5. Respond: Return to user (or continue loop)
    """

    def __init__(
        self,
        context_builder: ContextBuilder,
        reasoner: Reasoner,
        executor: LoopExecutor,
        event_bus: EventBus | None = None,
        session_repository: SessionRepository | None = None,
        max_chat_iterations: int = 20,
        max_goal_iterations: int = 100,
        now: Callable[[], float] = time.monotonic,
        notices: PromotionNotices | None = None,
    ):
        self._context_builder = context_builder
        self._reasoner = reasoner
        self._executor = executor
        self._emitter = EventEmitter(event_bus, source_module="agent_loop")
        self._session_repository = session_repository
        self._max_chat_iterations = max_chat_iterations
        self._max_goal_iterations = max_goal_iterations
        self._now = now
        self._notices = notices

    async def run_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
    ) -> ChatResponse:
        """
        Run loop for chat mode.

        Drain wrapper over stream_chat(): consumes the generator, accumulates
        the response text from TextDeltaEvent deltas and the final metadata
        from ResponseDoneEvent, and returns the resulting ChatResponse.
        Progress events (thinking, tool start/result) and ErrorEvent are
        ignored — the generator re-raises the original exception, so errors
        propagate unchanged.

        Args:
            session_id: Current session
            user_message: The user's message
            max_iterations: Optional override for max iterations

        Returns:
            ChatResponse with message and metadata

        Raises:
            MaxIterationsError: If loop exceeds max iterations
        """
        response_text = ""
        tools_used: list[str] = []
        iterations = 0
        usage: UsageStats | None = None
        latency_ms: float | None = None
        notice: str | None = None
        async for event in self.stream_chat(
            session_id=session_id,
            user_message=user_message,
            max_iterations=max_iterations,
        ):
            match event:
                case TextDeltaEvent(delta=delta):
                    response_text += delta
                case AskUserEvent(question=question):
                    # A clarifying question is the turn's response text — no
                    # TextDeltaEvent is emitted for it, so pick it up here.
                    response_text += question
                case ResponseDoneEvent(tools_used=used, iterations=iters):
                    tools_used, iterations = used, iters
                    usage, latency_ms = event.usage, event.latency_ms
                    notice = event.notice
                # Ignore progress events; stream_chat re-raises the original exception
                case _:
                    pass
        return ChatResponse(
            message=response_text,
            tools_used=tools_used,
            iterations=iterations,
            session_id=session_id,
            usage=usage,
            latency_ms=latency_ms,
            notice=notice,
        )

    async def stream_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
        stream: bool = False,
    ) -> AsyncGenerator[LoopEvent, None]:
        """
        Run loop for chat mode, streaming progress events.

        Args:
            stream: When True, the response is produced token-by-token via
                ``reasoner.reason_stream`` — each text delta is yielded as its
                own ``TextDeltaEvent`` as it arrives. When False (default) the
                whole response is emitted as a single ``TextDeltaEvent``, and
                the event ordering is unchanged (``thinking`` before ``text``).

        Yields:
            LoopEvent progress signals as the loop runs: a ThinkingEvent per
            iteration, ToolStartEvent/ToolResultEvent per tool call, a
            TextDeltaEvent with the response text, then ResponseDoneEvent.

        Errors:
            On any failure an ErrorEvent is yielded first — code
            "max_iterations" for MaxIterationsError, else None — and then the
            original exception propagates out of the generator.

        Raises:
            MaxIterationsError: If loop exceeds max iterations
        """
        max_iters = max_iterations or self._max_chat_iterations
        iterations = 0
        tools_used: list[str] = []
        messages: list[Message] = []
        started_at = self._now()
        total_usage: UsageStats | None = None

        # A pending promotion opens the turn: fixed copy, not the model's
        # words, so it is its own delta and never enters the response `text`.
        # With nothing pending the loop emits exactly what it did before.
        notice = self._notices.take() if self._notices is not None else None
        prefix = f"{notice}\n" if notice else ""
        if prefix:
            yield TextDeltaEvent(session_id, delta=prefix)

        # Seed history from the repository so multi-turn context works. The
        # limit mirrors the context builder's window (max_messages - 1) so
        # the seeded conversation never exceeds what the builder expects.
        if self._session_repository is not None:
            history = await self._session_repository.get_messages(
                session_id, limit=self._context_builder.max_messages - 1
            )
            messages.extend(history)

        # Add user message
        messages.append(Message(
            session_id=session_id,
            role=MessageRole.USER,
            content=user_message,
        ))

        # Persist the user message when a repository is wired
        if self._session_repository is not None:
            await self._session_repository.add_message(
                session_id, MessageRole.USER, user_message
            )

        try:
            while iterations < max_iters:
                # 1. Context - build reasoning context
                context = await self._context_builder.build(
                    session_id=session_id,
                    user_message=user_message,
                    mode=Mode.CHAT,
                )

                # Inject current messages into context
                context.conversation = messages

                # 2. Think - reason about what to do.
                # In stream mode the response text arrives as deltas before the
                # final Decision; each delta is emitted as it lands. Tool-call
                # turns carry no text, so `streamed_parts` stays empty there.
                streamed_parts: list[str] = []
                if stream:
                    decision = None
                    async for item in self._reasoner.reason_stream(context):
                        if isinstance(item, Decision):
                            decision = item
                        else:
                            streamed_parts.append(item)
                            yield TextDeltaEvent(session_id, delta=item)
                    if decision is None:
                        raise ValueError("reason_stream ended without a Decision")
                else:
                    decision = await self._reasoner.reason(context)

                # Accumulate per-call usage so the final done event carries
                # the whole task's token spend (prompt/completion/total).
                if decision.usage is not None:
                    total_usage = (
                        total_usage + decision.usage
                        if total_usage is not None
                        else decision.usage
                    )

                # Emit the reasoning step for this iteration. In stream mode the
                # response deltas have already been yielded, so this lands after
                # them — harmless (consumers ignore it or no-op once the thinking
                # placeholder is gone), and it keeps tool turns' ordering intact.
                yield ThinkingEvent(session_id, message=decision.reasoning)

                # Handle decision
                match decision.decision_type:
                    case DecisionType.RESPOND:
                        # Prefer the streamed text; fall back to decision.text.
                        text = (
                            "".join(streamed_parts)
                            if streamed_parts
                            else (decision.text or "I'm not sure how to respond.")
                        )
                        if self._session_repository is not None:
                            await self._session_repository.add_message(
                                session_id, MessageRole.ASSISTANT, text
                            )
                        # Emit the full text as one delta unless it already
                        # streamed out piece by piece.
                        if not streamed_parts:
                            yield TextDeltaEvent(session_id, delta=text)
                        yield self._done_event(
                            session_id,
                            prefix + text,
                            tools_used,
                            iterations,
                            total_usage=total_usage,
                            started_at=started_at,
                            notice=notice,
                        )
                        return

                    case DecisionType.EXECUTE_TOOLS:
                        # ask_user short-circuit (B2): a clarifying question is
                        # not an executable tool round. If the model called
                        # ask_user, halt and surface the question — persisting it
                        # as a normal assistant message, with NO tool_call/
                        # tool_result stored, so a provider never sees a dangling
                        # tool call. Asking supersedes any other call this turn.
                        ask_call = next(
                            (
                                c for c in (decision.tool_calls or [])
                                if c.name == ASK_USER_TOOL_NAME
                            ),
                            None,
                        )
                        if ask_call is not None:
                            # Executed once; the turn always halts here (never
                            # falls through to the normal path, which would
                            # re-execute the same call).
                            ask_call.session_id = session_id
                            result = await self._executor.execute_single(ask_call)
                            if result.control == ASK_USER_CONTROL:
                                question = result.output or "Could you clarify?"
                                options = list(
                                    (result.metadata or {}).get("options", [])
                                )
                                if self._session_repository is not None:
                                    await self._session_repository.add_message(
                                        session_id, MessageRole.ASSISTANT, question
                                    )
                                yield AskUserEvent(
                                    session_id,
                                    question=question,
                                    options=options,
                                )
                            else:
                                # Malformed ask_user (e.g. blank question): surface
                                # the tool error as the turn's response instead of
                                # asking, and stop.
                                question = (
                                    result.error
                                    or "I couldn't ask a clarifying question."
                                )
                                if self._session_repository is not None:
                                    await self._session_repository.add_message(
                                        session_id, MessageRole.ASSISTANT, question
                                    )
                                yield TextDeltaEvent(session_id, delta=question)
                            yield self._done_event(
                                session_id,
                                prefix + question,
                                tools_used,
                                iterations,
                                total_usage=total_usage,
                                started_at=started_at,
                                notice=notice,
                            )
                            return

                        # 3. Act - execute tools
                        if decision.tool_calls:
                            # Record the assistant's tool-call decision in the
                            # conversation (internal shape — the LLM provider
                            # translates to its own wire format). Providers
                            # require an assistant message with the tool calls
                            # to precede the tool messages that answer them.
                            messages.append(Message(
                                session_id=session_id,
                                role=MessageRole.ASSISTANT,
                                content="",
                                tool_calls=[
                                    {
                                        "id": call.id,
                                        "name": call.name,
                                        "arguments": call.arguments,
                                    }
                                    for call in decision.tool_calls
                                ],
                            ))

                            # Persist the assistant tool-call message before the
                            # tool messages that answer them (same shape as run_goal).
                            if self._session_repository is not None:
                                await self._session_repository.add_message(
                                    session_id,
                                    MessageRole.ASSISTANT,
                                    "",
                                    tool_calls=[
                                        {
                                            "id": call.id,
                                            "name": call.name,
                                            "arguments": call.arguments,
                                        }
                                        for call in decision.tool_calls
                                    ],
                                )

                            for call in decision.tool_calls:
                                # Track tools used
                                tools_used.append(call.name)

                                yield ToolStartEvent(
                                    session_id,
                                    tool_name=call.name,
                                    tool_call_id=call.id,
                                )

                                # The executor is handed the session the call
                                # belongs to (a host access call needs it).
                                call.session_id = session_id
                                result = await self._executor.execute_single(call)

                                yield ToolResultEvent(
                                    session_id,
                                    tool_name=result.tool_name,
                                    tool_call_id=result.tool_call_id,
                                    success=result.success,
                                    output=result.output,
                                    error=result.error,
                                    execution_time_ms=result.execution_time_ms,
                                )

                                # Persist the tool result, linked to its call,
                                # so the next context build sees it.
                                if self._session_repository is not None:
                                    await self._session_repository.add_message(
                                        session_id,
                                        MessageRole.TOOL_RESULT,
                                        (
                                            result.output or ""
                                            if result.success
                                            else f"Error: {result.error}"
                                        ),
                                        tool_call_id=call.id,
                                    )

                                # 4. Observe - add tool result to conversation
                                msg = Message(
                                    session_id=session_id,
                                    role=MessageRole.TOOL_RESULT,
                                    content=(
                                        result.output or ""
                                        if result.success
                                        else f"Error: {result.error}"
                                    ),
                                    tool_call_id=call.id,
                                )
                                messages.append(msg)

                            iterations += 1
                        else:
                            # No tools to execute, respond
                            fallback = "I couldn't determine what tools to use."
                            if self._session_repository is not None:
                                await self._session_repository.add_message(
                                    session_id, MessageRole.ASSISTANT, fallback
                                )
                            yield TextDeltaEvent(session_id, delta=fallback)
                            yield self._done_event(
                                session_id,
                                prefix + fallback,
                                tools_used,
                                iterations,
                                total_usage=total_usage,
                                started_at=started_at,
                                notice=notice,
                            )
                            return

            # Exceeded max iterations
            raise MaxIterationsError(max_iters)
        except Exception as exc:
            yield ErrorEvent(
                session_id,
                error=str(exc),
                code="max_iterations" if isinstance(exc, MaxIterationsError) else None,
            )
            raise exc

    async def run_goal(
        self,
        goal_id: UUID,
        description: str,
        *,
        max_iterations: int | None = None,
    ) -> GoalResult:
        """
        Run loop for goal mode.

        Longer-running, emits goal.status events.
        Max 100 iterations by default.

        Args:
            goal_id: Unique goal identifier
            description: Goal description
            max_iterations: Optional override

        Returns:
            GoalResult with completion status

        Raises:
            MaxIterationsError: If loop exceeds max iterations
        """
        max_iters = max_iterations or self._max_goal_iterations
        iterations = 0
        steps_completed: list[str] = []
        session_id = uuid4()  # Create session for goal

        # Persist a real session when a repository is wired, so tool
        # results feed back into context across iterations (mirrors chat).
        if self._session_repository is not None:
            session = await self._session_repository.create()
            await self._session_repository.update_state(session.id, SessionState.ACTIVE)
            session_id = session.id

        # Emit start event
        await self._emit_goal_event(goal_id, "started", {
            "description": description,
            "timestamp": time.time(),
        })

        while iterations < max_iters:
            # 1. Context
            context = await self._context_builder.build(
                session_id=session_id,
                user_message=description,
                mode=Mode.GOAL,
                goal_id=goal_id,
            )

            # 2. Think
            decision = await self._reasoner.reason(context)

            # Handle decision
            match decision.decision_type:
                case DecisionType.RESPOND:
                    # Goal complete
                    await self._emit_goal_event(goal_id, "completed", {
                        "message": decision.text,
                        "iterations": iterations,
                        "timestamp": time.time(),
                    })

                    return GoalResult(
                        goal_id=goal_id,
                        success=True,
                        message=decision.text or "Goal completed",
                        iterations=iterations,
                        steps_completed=steps_completed,
                    )

                case DecisionType.EXECUTE_TOOLS:
                    # Execute and track
                    if decision.tool_calls:
                        # Persist the assistant's tool-call decision before the
                        # tool messages that answer them (same shape as chat).
                        if self._session_repository is not None:
                            await self._session_repository.add_message(
                                session_id,
                                MessageRole.ASSISTANT,
                                "",
                                tool_calls=[
                                    {
                                        "id": call.id,
                                        "name": call.name,
                                        "arguments": call.arguments,
                                    }
                                    for call in decision.tool_calls
                                ],
                            )

                        for call in decision.tool_calls:
                            call.session_id = session_id
                        results = await self._executor.execute_tools(decision.tool_calls)

                        # Persist tool results, linked to their calls, so the
                        # next context build sees them.
                        if self._session_repository is not None:
                            for call, result in zip(decision.tool_calls, results):
                                await self._session_repository.add_message(
                                    session_id,
                                    MessageRole.TOOL_RESULT,
                                    (
                                        result.output or ""
                                        if result.success
                                        else f"Error: {result.error}"
                                    ),
                                    tool_call_id=call.id,
                                )

                        # Track steps
                        for call in decision.tool_calls:
                            steps_completed.append(call.name)

                        iterations += 1

                        # Emit progress event
                        await self._emit_goal_event(goal_id, "progress", {
                            "iterations": iterations,
                            "steps": steps_completed[-5:],  # Last 5 steps
                            "timestamp": time.time(),
                        })
                    else:
                        # No tools, goal stuck
                        return GoalResult(
                            goal_id=goal_id,
                            success=False,
                            message="Could not determine actions for goal",
                            iterations=iterations,
                            steps_completed=steps_completed,
                            error="No tools selected",
                        )

        # Exceeded max iterations
        await self._emit_goal_event(goal_id, "failed", {
            "error": f"Exceeded {max_iters} iterations",
            "iterations": iterations,
            "timestamp": time.time(),
        })

        raise MaxIterationsError(max_iters)

    async def _emit_goal_event(
        self, goal_id: UUID, status: str, data: dict[str, Any]
    ) -> None:
        """Emit a goal status event."""
        await self._emitter.emit(
            f"goal.{status}",
            {"goal_id": str(goal_id), **data},
        )

    def _done_event(
        self,
        session_id: UUID,
        text: str,
        tools_used: list[str],
        iterations: int,
        *,
        total_usage: UsageStats | None,
        started_at: float,
        notice: str | None = None,
    ) -> ResponseDoneEvent:
        """Build the final done event, computing usage and latency once."""
        return ResponseDoneEvent(
            session_id,
            message=text,
            tools_used=tools_used,
            iterations=iterations,
            usage=total_usage,
            latency_ms=(self._now() - started_at) * 1000.0,
            notice=notice,
        )
