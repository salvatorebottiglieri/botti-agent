"""AgentLoop - Core agentic loop: Think → Act → Observe → Respond."""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from cortex.agentic.consent import ConsentGate
from cortex.agentic.debug import DebugSink, RunContext
from cortex.agentic.models import (
    ChatResponse,
    Decision,
    DecisionType,
    GoalResult,
    MaxIterationsError,
    Mode,
)
from cortex.events import EventEmitter, EventTypes
from cortex.sessions.models import Message, MessageRole, SessionState
from cortex.shared.access import CONSENT_CONTROL, CONSENT_OPTIONS, parse_consent_reply
from cortex.shared.loop_events import (
    AskUserEvent,
    ConsentRequestedEvent,
    ErrorEvent,
    LoopEvent,
    ResponseDoneEvent,
    TextDeltaEvent,
    ThinkingEvent,
    ToolResultEvent,
    ToolStartEvent,
)
from cortex.tools import ASK_USER_CONTROL, ASK_USER_TOOL_NAME, ToolCall, ToolResult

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
        consent_gate: ConsentGate | None = None,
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
        self._consent_gate = consent_gate

    @property
    def session_repository(self) -> SessionRepository | None:
        """The injected session store, for the execution layer's report turn."""
        return self._session_repository

    # ── Debug seam helpers (fail-open: a sink failure never alters the loop) ──

    def _emit_debug(
        self,
        debug_sink: DebugSink | None,
        kind: str,
        payload: dict[str, Any],
    ) -> None:
        """Record one structured process event; a sink failure is logged, never fatal."""
        if debug_sink is None:
            return
        try:
            debug_sink.record(kind, payload)
        except Exception as exc:
            logger.warning(
                "Agent loop debug record %s failed; continuing turn: %r", kind, exc
            )

    def _model_name(self) -> str | None:
        """Best-effort model name from the injected reasoner/LLM, or None."""
        reasoner = self._reasoner
        sources = (reasoner, getattr(reasoner, "_llm", None))
        for source in sources:
            if source is None:
                continue
            for attribute in ("model", "model_name", "_model"):
                value = getattr(source, attribute, None)
                if isinstance(value, str) and value:
                    return value
        return None

    @staticmethod
    def _message_payload(message: Any) -> dict[str, Any]:
        return {
            "role": str(getattr(message, "role", "")),
            "content": getattr(message, "content", ""),
            "tool_call_id": getattr(message, "tool_call_id", None),
            "tool_calls": getattr(message, "tool_calls", None),
        }

    def _prompt_payload(self, context: Any, iteration: int) -> dict[str, Any]:
        tools = list(getattr(context, "tools", []) or [])
        return {
            "iteration": iteration,
            "model": self._model_name(),
            "messages": [
                self._message_payload(message)
                for message in (getattr(context, "conversation", []) or [])
            ],
            "tools": [
                getattr(tool, "name", str(tool)) for tool in tools
            ],
            "system_context": list(getattr(context, "system_context", []) or []),
        }

    @staticmethod
    def _usage_payload(usage: Any) -> dict[str, int] | None:
        if usage is None:
            return None
        if hasattr(usage, "model_dump"):
            data = usage.model_dump()
        elif isinstance(usage, dict):
            data = dict(usage)
        else:
            data = {
                "prompt_tokens": getattr(usage, "prompt_tokens", 0),
                "completion_tokens": getattr(usage, "completion_tokens", 0),
                "total_tokens": getattr(usage, "total_tokens", 0),
            }
        return {
            "prompt_tokens": int(data.get("prompt_tokens", 0) or 0),
            "completion_tokens": int(data.get("completion_tokens", 0) or 0),
            "total_tokens": int(data.get("total_tokens", 0) or 0),
        }

    def _model_response_payload(
        self, decision: Decision, latency_ms: float, iteration: int
    ) -> dict[str, Any]:
        usage = self._usage_payload(decision.usage)
        stop_reason = (
            "responded"
            if decision.decision_type == DecisionType.RESPOND
            else "tool_calls"
        )
        payload: dict[str, Any] = {
            "iteration": iteration,
            "model": self._model_name(),
            "decision": decision.decision_type.value,
            "text": decision.text,
            "reasoning": decision.reasoning,
            "tool_calls": [
                {
                    "id": call.id,
                    "name": call.name,
                    "arguments": call.arguments,
                }
                for call in (decision.tool_calls or [])
            ],
            "usage": usage,
            "prompt_tokens": usage["prompt_tokens"] if usage else 0,
            "completion_tokens": usage["completion_tokens"] if usage else 0,
            "total_tokens": usage["total_tokens"] if usage else 0,
            "latency_ms": latency_ms,
            "stop_reason": stop_reason,
            "finish_reason": stop_reason,
        }
        return payload

    @staticmethod
    def _tool_start_payload(call: Any, iteration: int) -> dict[str, Any]:
        return {
            "iteration": iteration,
            "tool_name": call.name,
            "tool_call_id": call.id,
            "arguments": call.arguments,
        }

    @staticmethod
    def _tool_done_payload(
        call: Any | None, result: Any, iteration: int
    ) -> dict[str, Any]:
        duration = getattr(result, "execution_time_ms", None)
        arguments = getattr(call, "arguments", None) if call is not None else None
        return {
            "iteration": iteration,
            "tool_name": getattr(result, "tool_name", None)
            or (call.name if call is not None else ""),
            "tool_call_id": getattr(result, "tool_call_id", None)
            or (call.id if call is not None else ""),
            "arguments": arguments,
            "success": bool(getattr(result, "success", False)),
            "output": getattr(result, "output", None),
            "error": getattr(result, "error", None),
            "duration_ms": duration,
            "execution_time_ms": duration,
            "control": getattr(result, "control", None),
        }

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
                case AskUserEvent(question=question) | ConsentRequestedEvent(
                    question=question
                ):
                    # A clarifying question and a consent request are the
                    # turn's response text — no TextDeltaEvent is emitted for
                    # either, so pick them up here.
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
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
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

        run_id = run_context.run_id if run_context is not None else None

        # Add user message
        messages.append(Message(
            session_id=session_id,
            role=MessageRole.USER,
            content=user_message,
            run_id=run_id,
        ))

        # Persist the user message when a repository is wired
        await self._add_message(
            session_id, MessageRole.USER, user_message, run_id=run_id
        )

        try:
            # A pending consent resolves before the reasoner runs: an approval
            # re-issues the exact call, a denial is a tool result. The resumed
            # round is part of this turn's context.
            for event in await self._consent_turn(
                session_id,
                user_message,
                messages,
                run_id=run_id,
                debug_sink=debug_sink,
            ):
                yield event

            while iterations < max_iters:
                # 1. Context - build reasoning context
                build_kwargs: dict[str, Any] = {
                    "session_id": session_id,
                    "user_message": user_message,
                    "mode": Mode.CHAT,
                }
                if run_context is not None:
                    build_kwargs["run_context"] = run_context
                if debug_sink is not None:
                    build_kwargs["debug_sink"] = debug_sink
                context = await self._context_builder.build(**build_kwargs)

                # Inject current messages into context
                context.conversation = messages
                self._emit_debug(
                    debug_sink, "prompt", self._prompt_payload(context, iterations)
                )

                # 2. Think - reason about what to do.
                # In stream mode the response text arrives as deltas before the
                # final Decision; each delta is emitted as it lands. Tool-call
                # turns carry no text, so `streamed_parts` stays empty there.
                streamed_parts: list[str] = []
                reason_started = time.perf_counter()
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
                reason_latency_ms = (time.perf_counter() - reason_started) * 1000.0
                self._emit_debug(
                    debug_sink,
                    "model_response",
                    self._model_response_payload(
                        decision, reason_latency_ms, iterations
                    ),
                )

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
                        await self._add_message(
                            session_id,
                            MessageRole.ASSISTANT,
                            text,
                            run_id=run_id,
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
                            self._emit_debug(
                                debug_sink,
                                "tool_start",
                                self._tool_start_payload(ask_call, iterations),
                            )
                            result = await self._executor.execute_single(ask_call)
                            self._emit_debug(
                                debug_sink,
                                "tool_done",
                                self._tool_done_payload(ask_call, result, iterations),
                            )
                            if result.control == ASK_USER_CONTROL:
                                question = result.output or "Could you clarify?"
                                options = list(
                                    (result.metadata or {}).get("options", [])
                                )
                                await self._add_message(
                                    session_id,
                                    MessageRole.ASSISTANT,
                                    question,
                                    run_id=run_id,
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
                                await self._add_message(
                                    session_id,
                                    MessageRole.ASSISTANT,
                                    question,
                                    run_id=run_id,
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

                        # 3. Act - execute tools. The round persists only once
                        # it is known complete: a consent halt re-issues the
                        # exact call next turn, so nothing of it may be stored
                        # (never a partially persisted round).
                        if decision.tool_calls:
                            executed: list[tuple[ToolCall, ToolResult]] = []
                            halted: ToolResult | None = None

                            for call in decision.tool_calls:
                                yield ToolStartEvent(
                                    session_id,
                                    tool_name=call.name,
                                    tool_call_id=call.id,
                                )

                                # The executor is handed the session the call
                                # belongs to (a host access call needs it).
                                call.session_id = session_id
                                self._emit_debug(
                                    debug_sink,
                                    "tool_start",
                                    self._tool_start_payload(call, iterations),
                                )
                                result = await self._executor.execute_single(call)
                                self._emit_debug(
                                    debug_sink,
                                    "tool_done",
                                    self._tool_done_payload(call, result, iterations),
                                )

                                yield ToolResultEvent(
                                    session_id,
                                    tool_name=result.tool_name,
                                    tool_call_id=result.tool_call_id,
                                    success=result.success,
                                    output=result.output,
                                    error=result.error,
                                    execution_time_ms=result.execution_time_ms,
                                )

                                executed.append((call, result))
                                if result.control == CONSENT_CONTROL:
                                    halted = result
                                    break
                                # Only a call that actually ran counts as
                                # used: the halted call is re-issued next
                                # turn, so this turn must not name it.
                                tools_used.append(call.name)

                            if halted is not None:
                                # Consent halts the turn. Persist only the
                                # question (as ask_user does): no tool call or
                                # result of this round, so the resume can
                                # re-issue it verbatim.
                                question = (
                                    (halted.metadata or {}).get("question")
                                    or halted.error
                                    or f"Approve {halted.tool_name}?"
                                )
                                self._emit_debug(
                                    debug_sink,
                                    "consent_requested",
                                    {
                                        "iteration": iterations,
                                        "session_id": str(session_id),
                                        "tool_name": halted.tool_name,
                                        "tool_call_id": halted.tool_call_id,
                                        "question": question,
                                        "options": list(CONSENT_OPTIONS),
                                    },
                                )
                                await self._add_message(
                                    session_id,
                                    MessageRole.ASSISTANT,
                                    question,
                                    run_id=run_id,
                                )
                                await self._emitter.emit(
                                    EventTypes.CONSENT_REQUESTED,
                                    {
                                        "session_id": str(session_id),
                                        "tool_name": halted.tool_name,
                                        "tool_call_id": halted.tool_call_id,
                                        "question": question,
                                    },
                                )
                                yield ConsentRequestedEvent(
                                    session_id,
                                    tool_name=halted.tool_name,
                                    tool_call_id=halted.tool_call_id,
                                    question=question,
                                    options=list(CONSENT_OPTIONS),
                                )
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

                            # 4. Observe - the round joins the conversation and
                            # the session store, in one place shared with the
                            # consent-resume path.
                            await self._persist_round(
                                session_id, executed, messages, run_id=run_id
                            )

                            iterations += 1
                        else:
                            # No tools to execute, respond
                            fallback = "I couldn't determine what tools to use."
                            await self._add_message(
                                session_id,
                                MessageRole.ASSISTANT,
                                fallback,
                                run_id=run_id,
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
            code = "max_iterations" if isinstance(exc, MaxIterationsError) else None
            self._emit_debug(
                debug_sink,
                "error",
                {
                    "error": str(exc),
                    "code": code,
                    "type": type(exc).__name__,
                },
            )
            yield ErrorEvent(
                session_id,
                error=str(exc),
                code=code,
            )
            raise exc

    async def _add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        *,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> None:
        """Persist one message; older test fakes without ``run_id`` stay compatible."""
        repository = self._session_repository
        if repository is None:
            return
        if run_id is None:
            await repository.add_message(
                session_id,
                role,
                content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
            )
            return
        try:
            await repository.add_message(
                session_id,
                role,
                content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
                run_id=run_id,
            )
        except TypeError as exc:
            if "run_id" not in str(exc):
                raise
            await repository.add_message(
                session_id,
                role,
                content,
                tool_calls=tool_calls,
                tool_call_id=tool_call_id,
            )

    async def _consent_turn(
        self,
        session_id: UUID,
        user_message: str,
        messages: list[Message] | None = None,
        *,
        run_id: UUID | None = None,
        debug_sink: DebugSink | None = None,
    ) -> list[LoopEvent]:
        """Resolve a pending consent before the reasoner runs.

        An empty list means the turn is a normal one: no gate, a message that
        is not an answer, or no pending consent at all. An answer resumes the
        exact pending call, persists that round and yields its tool events so
        the caller sees the resumed call.
        """
        gate = self._consent_gate
        if gate is None:
            return []

        decision = parse_consent_reply(user_message)
        if decision is None:
            return []

        # The read-only view is None for an expired pending, but the resolve
        # still owes that denial — and the read itself may raise. Both are
        # inside the try: the loop never sees a gate exception (design residual).
        call: ToolCall | None = None
        try:
            pending = gate.pending_consent(session_id)
            call = pending.call if pending is not None else None
            result = await gate.resolve_consent(session_id, decision)
        except Exception as exc:
            # A gate may raise anything; consent failure is a failed tool
            # result, never an exception out of the loop.
            result = ToolResult(
                tool_call_id=call.id if call is not None else "",
                tool_name=call.name if call is not None else "",
                success=False,
                error=f"the consent gate failed: {exc}",
            )
        if result is None:
            return []

        decision_value = getattr(decision, "value", str(decision))
        self._emit_debug(
            debug_sink,
            "consent_resolved",
            {
                "session_id": str(session_id),
                "decision": decision_value,
                "tool_name": result.tool_name
                or (call.name if call is not None else ""),
                "tool_call_id": result.tool_call_id
                or (call.id if call is not None else ""),
                "success": bool(result.success),
                "output": result.output,
                "error": result.error,
                "duration_ms": result.execution_time_ms,
                "execution_time_ms": result.execution_time_ms,
            },
        )
        resolved_call = call
        if resolved_call is not None:
            self._emit_debug(
                debug_sink,
                "tool_start",
                self._tool_start_payload(resolved_call, 0),
            )
            self._emit_debug(
                debug_sink,
                "tool_done",
                self._tool_done_payload(resolved_call, result, 0),
            )
        else:
            self._emit_debug(
                debug_sink,
                "tool_start",
                {
                    "iteration": 0,
                    "tool_name": result.tool_name,
                    "tool_call_id": result.tool_call_id,
                    "arguments": {},
                },
            )
            self._emit_debug(
                debug_sink,
                "tool_done",
                self._tool_done_payload(None, result, 0),
            )

        if call is not None:
            await self._persist_round(
                session_id, [(call, result)], messages, run_id=run_id
            )
        # An expired approval has no pending call to name, and a TOOL_RESULT
        # must answer a tool-call message, so it persists no tool round: only
        # the failed tool events reach the human.

        return [
            ToolStartEvent(
                session_id,
                tool_name=result.tool_name,
                tool_call_id=result.tool_call_id,
            ),
            ToolResultEvent(
                session_id,
                tool_name=result.tool_name,
                tool_call_id=result.tool_call_id,
                success=result.success,
                output=result.output,
                error=result.error,
                execution_time_ms=result.execution_time_ms,
            ),
        ]

    async def _persist_round(
        self,
        session_id: UUID,
        executed: list[tuple[ToolCall, ToolResult]],
        messages: list[Message] | None,
        *,
        run_id: UUID | None = None,
    ) -> None:
        """Store one completed tool round: the assistant tool-call message
        first, then one TOOL_RESULT per call, in order.

        Providers require an assistant message carrying the tool calls to
        precede the tool messages that answer them, so the order is part of
        the contract. The round goes to the session repository (when wired)
        and to the in-memory ``messages`` conversation (when given); the
        consent-resume path passes one entry and may omit the conversation.
        """
        tool_calls_payload: list[dict[str, Any]] = [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
            for call, _ in executed
        ]
        await self._add_message(
            session_id,
            MessageRole.ASSISTANT,
            "",
            tool_calls=tool_calls_payload,
            run_id=run_id,
        )
        if messages is not None:
            messages.append(Message(
                session_id=session_id,
                role=MessageRole.ASSISTANT,
                content="",
                tool_calls=tool_calls_payload,
                run_id=run_id,
            ))

        for call, result in executed:
            content = (
                result.output or ""
                if result.success
                else f"Error: {result.error}"
            )
            await self._add_message(
                session_id,
                MessageRole.TOOL_RESULT,
                content,
                tool_call_id=call.id,
                run_id=run_id,
            )
            if messages is not None:
                messages.append(Message(
                    session_id=session_id,
                    role=MessageRole.TOOL_RESULT,
                    content=content,
                    tool_call_id=call.id,
                    run_id=run_id,
                ))

    async def run_goal(
        self,
        goal_id: UUID,
        description: str,
        *,
        max_iterations: int | None = None,
        session_id: UUID | None = None,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> GoalResult:
        """
        Run loop for goal mode.

        Longer-running, emits goal.status events.
        Max 100 iterations by default.

        Args:
            goal_id: Unique goal identifier
            description: Goal description
            max_iterations: Optional override
            session_id: The hidden goal thread to execute in (#287); when
                omitted the legacy anonymous session path stays unchanged.
            run_context: Optional sessionless run identifiers.
            debug_sink: Optional structural debug sink.

        Returns:
            GoalResult with completion status

        Raises:
            MaxIterationsError: If loop exceeds max iterations
        """
        max_iters = max_iterations or self._max_goal_iterations
        iterations = 0
        steps_completed: list[str] = []
        provided_thread = session_id is not None
        if session_id is None:
            session_id = uuid4()  # Create session for goal

        # A provided thread is the goal's hidden thread (#287): use it as-is.
        # Without one, persist a real anonymous session when a repository is
        # wired so tool results feed back into context across iterations.
        if not provided_thread and self._session_repository is not None:
            session = await self._session_repository.create()
            await self._session_repository.update_state(session.id, SessionState.ACTIVE)
            session_id = session.id

        run_id = run_context.run_id if run_context is not None else None
        if provided_thread:
            await self._add_message(
                session_id,
                MessageRole.USER,
                description,
                run_id=run_id,
            )

        while iterations < max_iters:
            # 1. Context
            build_kwargs: dict[str, Any] = {
                "session_id": session_id,
                "user_message": description,
                "mode": Mode.GOAL,
                "goal_id": goal_id,
            }
            if run_context is not None:
                build_kwargs["run_context"] = run_context
            if debug_sink is not None:
                build_kwargs["debug_sink"] = debug_sink
            context = await self._context_builder.build(**build_kwargs)
            self._emit_debug(
                debug_sink, "prompt", self._prompt_payload(context, iterations)
            )

            # 2. Think
            reason_started = time.perf_counter()
            try:
                decision = await self._reasoner.reason(context)
            except Exception as exc:
                self._emit_debug(
                    debug_sink,
                    "error",
                    {
                        "error": str(exc),
                        "code": None,
                        "type": type(exc).__name__,
                    },
                )
                raise
            reason_latency_ms = (time.perf_counter() - reason_started) * 1000.0
            self._emit_debug(
                debug_sink,
                "model_response",
                self._model_response_payload(decision, reason_latency_ms, iterations),
            )

            # Handle decision
            match decision.decision_type:
                case DecisionType.RESPOND:
                    # Goal complete; ExecutionModule emits the terminal event.
                    result_message = decision.text or "Goal completed"
                    if provided_thread:
                        await self._add_message(
                            session_id,
                            MessageRole.ASSISTANT,
                            result_message,
                            run_id=run_id,
                        )
                    return GoalResult(
                        goal_id=goal_id,
                        success=True,
                        message=result_message,
                        iterations=iterations,
                        steps_completed=steps_completed,
                    )

                case DecisionType.EXECUTE_TOOLS:
                    # Execute and track
                    if decision.tool_calls:
                        # Persist the assistant's tool-call decision before the
                        # tool messages that answer them (same shape as chat).
                        if self._session_repository is not None:
                            await self._add_message(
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
                                run_id=run_id,
                            )

                        for call in decision.tool_calls:
                            call.session_id = session_id
                            self._emit_debug(
                                debug_sink,
                                "tool_start",
                                self._tool_start_payload(call, iterations),
                            )
                        results = await self._executor.execute_tools(decision.tool_calls)
                        for call, result in zip(decision.tool_calls, results):
                            self._emit_debug(
                                debug_sink,
                                "tool_done",
                                self._tool_done_payload(call, result, iterations),
                            )
                            if getattr(result, "control", None) == "consent_required":
                                self._emit_debug(
                                    debug_sink,
                                    "consent_requested",
                                    {
                                        "iteration": iterations,
                                        "session_id": str(session_id),
                                        "tool_name": result.tool_name,
                                        "tool_call_id": result.tool_call_id,
                                        "question": (
                                            (result.metadata or {}).get("question")
                                            or result.error
                                            or f"Approve {result.tool_name}?"
                                        ),
                                    },
                                )
                        # No human is watching a background goal, so a
                        # consent_required result is passed through as a failed
                        # tool result and the goal continues; only chat halts.

                        # Persist tool results, linked to their calls, so the
                        # next context build sees them.
                        if self._session_repository is not None:
                            for call, result in zip(decision.tool_calls, results):
                                await self._add_message(
                                    session_id,
                                    MessageRole.TOOL_RESULT,
                                    (
                                        result.output or ""
                                        if result.success
                                        else f"Error: {result.error}"
                                    ),
                                    tool_call_id=call.id,
                                    run_id=run_id,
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

        # Exceeded max iterations; ExecutionModule emits the terminal event.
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
