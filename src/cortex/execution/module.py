"""Execution Module - wraps AgentLoop with goal lifecycle management."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterable, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

from cortex.agentic.debug import DebugSink, RunContext
from cortex.agentic.loop import AgentLoop
from cortex.agentic.models import ChatResponse, GoalResult, MaxIterationsError
from cortex.events import EventEmitter
from cortex.execution.routing import (
    ThreadRouter,
    ensure_background_thread,
    ensure_goal_thread,
    ensure_main_thread,
)
from cortex.execution.turns import NoResumableTurn, TurnBuffer, TurnStream, encode_frame
from cortex.goals import GoalRepository
from cortex.goals.models import Goal, GoalStatus
from cortex.observability import ObservabilityService, Run, RunKind, RunStatus
from cortex.sessions import DEFAULT_CONVERSATION_ID
from cortex.sessions.models import MessageRole, Thread
from cortex.shared.loop_events import (
    AskUserEvent,
    ConsentRequestedEvent,
    ErrorEvent,
    ResponseDoneEvent,
)

if TYPE_CHECKING:
    from cortex.agentic.consent import ConsentGate
    from cortex.events import EventBus
    from cortex.memory.conversation_extractor import ConversationFactExtractor
    from cortex.sessions.interfaces import SessionRepository, ThreadRepository
    from cortex.shared.loop_events import LoopEvent
    from cortex.trace.recorder import TraceRecorder

logger = logging.getLogger(__name__)


@dataclass
class _RunDebugSink:
    """Synchronous structural DebugSink bound to a run and observability service.

    The agentic protocol is synchronous (``record(kind, payload) -> None``) while
    persistence is async; each record chains the service call after the previous
    one and ``flush`` awaits the chain before the run is finished, preserving
    exact event order and ensuring no debug event is lost. The service itself is
    fail-open: a recorder failure logs a warning and never breaks the run.
    """

    observability: ObservabilityService | None
    run_id: UUID
    _tail: asyncio.Task[None] | None = field(default=None, init=False)
    _tasks: list[asyncio.Task[None]] = field(default_factory=list, init=False)
    _seen: set[str] = field(default_factory=set, init=False)

    def record(self, kind: str, payload: dict[str, Any]) -> None:
        self._seen.add(kind)
        if self.observability is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning(
                "Debug sink record %s called outside a running loop; dropped", kind
            )
            return
        previous = self._tail
        task = loop.create_task(self._record_after(previous, kind, payload))
        self._tail = task
        self._tasks.append(task)
        task.add_done_callback(self._forget)

    def has_recorded(self, kind: str) -> bool:
        """Whether this run's loop already emitted an event of ``kind``."""
        return kind in self._seen

    def _forget(self, task: asyncio.Task[None]) -> None:
        if task in self._tasks:
            self._tasks.remove(task)

    async def _record_after(
        self,
        previous: asyncio.Task[None] | None,
        kind: str,
        payload: dict[str, Any],
    ) -> None:
        if previous is not None:
            await asyncio.gather(previous, return_exceptions=True)
        if self.observability is None:
            return
        try:
            await self.observability.record(self.run_id, kind, payload)
        except Exception:
            logger.warning("Debug sink record failed; continuing turn", exc_info=True)

    async def flush(self) -> None:
        while True:
            pending = [task for task in self._tasks if not task.done()]
            if not pending:
                return
            await asyncio.gather(*pending, return_exceptions=True)


class ExecutionModule:
    """
    Execution Module wraps the AgentLoop.

    Goals are persisted through the `GoalRepository` the composition root
    injects (Postgres-backed in production) so goal state survives restarts;
    goals left `running` at shutdown are resumed on startup by
    `resume_in_flight()`.

    Handles:
    - Chat mode execution
    - Goal lifecycle management
    - Event subscriptions

    Subscribes to:
    - goal.created
    - recommendation.executed

    Emits:
    - goal.status
    - goal.completed
    - goal.failed
    """

    def __init__(
        self,
        agent_loop: AgentLoop,
        goal_repository: GoalRepository,
        event_bus: EventBus | None = None,
        trace_recorder: TraceRecorder | None = None,
        conversation_extractor: ConversationFactExtractor | None = None,
        turn_buffer: TurnBuffer | None = None,
        observability_service: ObservabilityService | None = None,
        thread_repository: ThreadRepository | None = None,
        thread_router: ThreadRouter | None = None,
        topic_router: Any | None = None,
        consent_gate: ConsentGate | None = None,
        observability: ObservabilityService | None = None,
        session_repository: SessionRepository | None = None,
        run_repository: Any | None = None,
    ) -> None:
        self._agent_loop = agent_loop
        self._event_bus = event_bus
        self._emitter = EventEmitter(event_bus, source_module="execution_module")
        # Required, never constructed here: the repository belongs to the
        # composition root, as the trace recorder and the extractor below do.
        self._goal_repository = goal_repository
        self._goal_results: dict[UUID, GoalResult] = {}
        # Trace capture (issue #112 T2): the recorder is injected by the
        # composition root (src/cortex/main.py) — the module never constructs
        # trace machinery itself. None means capture is disabled even when a
        # session's trace flag is on.
        self._trace_recorder = trace_recorder
        # Conversation fact extraction (issue #82) is injected here by the
        # composition root; None disables extraction (e.g. in unit tests).
        self._conversation_extractor = conversation_extractor
        # One process-local buffer per session, owned by the loop's module so the
        # turn outlives its HTTP reader (ADR-0035). Tests inject a bounded clock.
        self._turn_buffer = turn_buffer if turn_buffer is not None else TurnBuffer()
        # Sessionless conversation seam (#286): runs/debug events, routing and
        # the default conversation are all injected by the composition root.
        self._observability = observability_service or observability
        self._thread_repository = thread_repository
        self._session_repository = session_repository
        self._run_repository = run_repository
        self._topic_router = topic_router
        self._consent_gate = consent_gate
        # Threads whose latest sessionless run halted on ask_user (#287), keyed
        # by conversation: the reply routes back there before deterministic/topic
        # routing and the wait is consumed when the reply starts.
        self._ask_user_waits: dict[UUID, UUID] = {}
        # Goal -> hidden thread / open run linkage for the same process (#287).
        self._goal_threads: dict[UUID, Thread] = {}
        self._goal_runs: dict[UUID, Run] = {}
        self._thread_router = thread_router
        if self._thread_router is None and thread_repository is not None:
            self._thread_router = ThreadRouter(
                thread_repository=thread_repository,
                consent_gate=consent_gate,
                topic_router=topic_router,
                run_repository=self._run_repository or self._observability,
                ask_user_waits=self._ask_user_waits,
            )
        elif isinstance(self._thread_router, ThreadRouter):
            if getattr(self._thread_router, "_run_repository", None) is None:
                self._thread_router._run_repository = (
                    self._run_repository or self._observability
                )
            if getattr(self._thread_router, "_ask_user_waits", None) is None:
                self._thread_router._ask_user_waits = self._ask_user_waits
        # Strong references to background goal tasks so they are never
        # garbage-collected before running (the dropped-task anti-pattern);
        # each task removes itself once it finishes.
        self._goal_tasks: set[asyncio.Task[None]] = set()
        # Strong references to detached background runs (#287).
        self._background_tasks: set[asyncio.Task[None]] = set()
        # Same strong-reference pattern for detached chat turns (ADR-0035):
        # the response is a reader, the turn outlives a client disconnect.
        self._turn_tasks: set[asyncio.Task[None]] = set()

    async def run_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
    ) -> ChatResponse:
        """
        Run a chat interaction.

        Args:
            session_id: Current session
            user_message: User's message
            max_iterations: Optional iteration limit

        Returns:
            ChatResponse
        """
        await self._extract_user_facts(user_message, session_id)
        try:
            return await self._agent_loop.run_chat(
                session_id=session_id,
                user_message=user_message,
                max_iterations=max_iterations,
            )
        except MaxIterationsError:
            return ChatResponse(
                message="I ran out of iterations. Please try a simpler request.",
                iterations=max_iterations or 20,
            )

    async def stream_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
        stream: bool = False,
        trace_enabled: bool = False,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> AsyncGenerator[LoopEvent, None]:
        """
        Stream chat progress events as a transparent passthrough.

        Delegates to ``self._agent_loop.stream_chat(...)`` unchanged and
        yields events as-is — including the yield-then-reraise error
        contract: ``MaxIterationsError`` (and any other exception) is NOT
        swallowed, unlike ``run_chat()``'s fallback.

        When ``trace_enabled`` (the resolved session opted into loop-trace
        capture, issue #111/#112) AND a ``trace_recorder`` was injected at the
        composition root, each yielded event is handed to the TraceRecorder:
        PII-bearing fields are pseudonymized via the rizzo-pii sidecar and the
        event is persisted to ``loop_events`` in seq order before being
        yielded. Capture is fail-closed — pseudonymizer or persistence
        failures never alter or interrupt the stream delivered to the caller.
        Without an injected recorder, trace-enabled turns run untraced (pure
        passthrough); untraced sessions always persist nothing.

        Args:
            session_id: Current session
            user_message: User's message
            max_iterations: Optional iteration limit
            stream: When True, the response text is emitted token-by-token
                (one TextDeltaEvent per delta); forwarded to the agent loop.
            trace_enabled: Forwarded from the resolved session; gates trace
                capture for this turn (capture additionally requires an
                injected recorder). Goal-mode and drain paths are out of
                scope in v1.

        Yields:
            LoopEvent progress signals (thinking, tool_start, tool_done,
            text, done, error).
        """
        await self._extract_user_facts(user_message, session_id)
        if run_context is None and debug_sink is None:
            loop_stream: AsyncIterable[LoopEvent] = self._agent_loop.stream_chat(
                session_id=session_id,
                user_message=user_message,
                max_iterations=max_iterations,
                stream=stream,
            )
        else:
            loop_stream = self._agent_loop.stream_chat(
                session_id=session_id,
                user_message=user_message,
                max_iterations=max_iterations,
                stream=stream,
                run_context=run_context,
                debug_sink=debug_sink,
            )
        recorder = self._trace_recorder
        events: AsyncIterable[LoopEvent] = (
            recorder.capture(session_id, loop_stream)
            if trace_enabled and recorder is not None
            else loop_stream
        )
        async for event in events:
            yield event

    def start_turn(
        self,
        *,
        session_id: UUID,
        user_message: str,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,
    ) -> TurnStream:
        """Open a buffered turn, run it detached, and return its frame stream.

        The loop runs in an ``asyncio.Task`` held in ``_turn_tasks``; the HTTP
        response only reads the buffer, so a disconnect stops the reader and
        never the turn (ADR-0035). The opening ``turn`` frame is already at seq
        1 when this returns.
        """
        turn_id = self._turn_buffer.open(session_id, user_message)
        task = asyncio.create_task(
            self._run_turn(
                turn_id,
                session_id=session_id,
                user_message=user_message,
                max_iterations=max_iterations,
                stream=stream,
                trace_enabled=trace_enabled,
                on_done=on_done,
            )
        )
        self._turn_tasks.add(task)
        task.add_done_callback(self._turn_tasks.discard)
        return TurnStream(
            turn_id=turn_id,
            frames=self._turn_buffer.follow(session_id, turn_id, 0),
        )

    async def start_sessionless_turn(
        self,
        *,
        user_message: str,
        conversation_id: UUID | None = None,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,
    ) -> TurnStream:
        """Route a sessionless message, create a Run, and start a buffered turn."""
        if self._thread_router is None:
            if self._thread_repository is None:
                raise RuntimeError("Sessionless turn requires a thread repository")
            self._thread_router = ThreadRouter(
                thread_repository=self._thread_repository,
                consent_gate=self._consent_gate,
                topic_router=self._topic_router,
            )

        if conversation_id is None:
            conversation_id = await self._resolve_conversation_id()

        decision = await self._thread_router.route(conversation_id, user_message)
        thread_id = decision.target_thread_id
        # An ask_user wait is consumed as soon as its reply is routed in (the
        # loop may ask again on this new turn, re-arming the wait).
        waiting_thread = self._ask_user_waits.get(decision.conversation_id)
        if waiting_thread is not None and (
            waiting_thread == thread_id or decision.reason == "ask_user_waiting"
        ):
            self._ask_user_waits.pop(decision.conversation_id, None)
        run = await self._start_run(decision.conversation_id, thread_id)
        await self._record(
            run.id,
            "thread_routed",
            decision.to_event_payload(),
        )

        turn_id = self._turn_buffer.open(
            thread_id,
            user_message,
            conversation_id=run.conversation_id,
            thread_id=thread_id,
            run_id=run.id,
        )
        task = asyncio.create_task(
            self._run_sessionless_turn(
                turn_id,
                thread_id=thread_id,
                user_message=user_message,
                run=run,
                max_iterations=max_iterations,
                stream=stream,
                trace_enabled=trace_enabled,
                on_done=on_done,
            )
        )
        self._turn_tasks.add(task)
        task.add_done_callback(self._turn_tasks.discard)
        return TurnStream(
            turn_id=turn_id,
            frames=self._turn_buffer.follow(thread_id, turn_id, 0),
            session_id=thread_id,
            conversation_id=run.conversation_id,
            thread_id=thread_id,
            run_id=run.id,
        )

    def resume_turn(
        self,
        session_id: UUID | None = None,
        turn_id: str = "",
        after: int = 0,
    ) -> TurnStream:
        """Validate and attach synchronously, then return the turn's frame stream.

        When ``session_id`` is omitted the owning thread is resolved from the
        in-memory turn registry by ``turn_id``; an unknown turn raises the same
        ``NoResumableTurn`` as the per-thread checks.
        """
        if session_id is None:
            session_id = self._turn_buffer.session_for_turn(turn_id)
            if session_id is None:
                raise NoResumableTurn(f"No resumable turn {turn_id}")
        return TurnStream(
            turn_id=turn_id,
            frames=self._turn_buffer.follow(session_id, turn_id, after),
            session_id=session_id,
        )

    async def _resolve_conversation_id(self) -> UUID:
        repository = self._thread_repository
        getter = getattr(repository, "get_default_conversation", None) if repository else None
        if callable(getter):
            try:
                conversation = await getter()
                if conversation is not None:
                    return cast("UUID", conversation.id)
            except Exception:
                logger.warning(
                    "Reading the default conversation failed; using the fixed id",
                    exc_info=True,
                )
        return DEFAULT_CONVERSATION_ID

    async def _start_run(
        self,
        conversation_id: UUID,
        thread_id: UUID,
        kind: str = "chat",
        *,
        goal_id: UUID | None = None,
    ) -> Run:
        run: Run
        if self._observability is not None:
            try:
                if goal_id is not None:
                    run = await self._observability.start_run(
                        conversation_id, thread_id, kind, goal_id=goal_id
                    )
                else:
                    run = await self._observability.start_run(
                        conversation_id, thread_id, kind
                    )
            except Exception:
                logger.warning("Starting run failed; continuing untracked", exc_info=True)
                run = self._untracked_run(
                    conversation_id, thread_id, kind, goal_id
                )
        else:
            run = self._untracked_run(conversation_id, thread_id, kind, goal_id)
        await self._record(
            run.id,
            "run_started",
            {
                "run_id": str(run.id),
                "conversation_id": str(conversation_id),
                "thread_id": str(thread_id),
                "kind": str(RunKind(kind).value if kind in {k.value for k in RunKind} else kind),
                "goal_id": str(goal_id) if goal_id is not None else None,
                "status": RunStatus.RUNNING.value,
            },
        )
        return run

    @staticmethod
    def _untracked_run(
        conversation_id: UUID,
        thread_id: UUID,
        kind: str,
        goal_id: UUID | None,
    ) -> Run:
        try:
            kind_value = RunKind(kind)
        except ValueError:
            kind_value = RunKind.CHAT
        return Run(
            id=uuid4(),
            conversation_id=conversation_id,
            thread_id=thread_id,
            kind=kind_value,
            status=RunStatus.RUNNING,
            goal_id=goal_id,
            started_at=datetime.now(UTC),
        )

    async def _record(self, run_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        if self._observability is None:
            return
        try:
            await self._observability.record(run_id, event_type, payload)
        except Exception:
            logger.warning(
                "Recording debug event %s failed; continuing turn",
                event_type,
                exc_info=True,
            )

    async def _finish_run(self, run_id: UUID, **fields: Any) -> None:
        if self._observability is None:
            return
        try:
            await self._observability.finish_run(run_id, **fields)
        except Exception:
            logger.warning("Finishing run %s failed; continuing", run_id, exc_info=True)

    async def _run_sessionless_turn(
        self,
        turn_id: str,
        *,
        thread_id: UUID,
        user_message: str,
        run: Run,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,
    ) -> None:
        """Drain the loop into the turn buffer and finish the Run (fail-open)."""
        sink = _RunDebugSink(self._observability, run.id)
        run_context = RunContext(
            conversation_id=run.conversation_id,
            thread_id=thread_id,
            run_id=run.id,
        )
        stop_reason = "responded"
        usage: dict[str, int] | None = None
        latency_ms: int | None = None
        started = time.monotonic()
        finished = False
        try:
            async for event in self.stream_chat(
                thread_id,
                user_message,
                max_iterations=max_iterations,
                stream=stream,
                trace_enabled=trace_enabled,
                run_context=run_context,
                debug_sink=sink,
            ):
                if isinstance(event, AskUserEvent):
                    stop_reason = "ask_user"
                    self._ask_user_waits[run.conversation_id] = thread_id
                elif isinstance(event, ConsentRequestedEvent):
                    stop_reason = "consent_requested"
                encoded = encode_frame(event)
                if encoded is None:
                    logger.warning(
                        "Unhandled loop event: %s", type(event).__name__
                    )
                    continue
                event_name, data = encoded
                if isinstance(event, ResponseDoneEvent):
                    if on_done is not None:
                        await on_done(event)
                    if event.usage is not None:
                        usage = {
                            "prompt_tokens": event.usage.prompt_tokens,
                            "completion_tokens": event.usage.completion_tokens,
                            "total_tokens": event.usage.total_tokens,
                        }
                    if event.latency_ms is not None:
                        latency_ms = int(round(event.latency_ms))
                    await sink.flush()
                    await self._finish_run(
                        run.id,
                        status="completed",
                        stop_reason=stop_reason,
                        usage=usage,
                        latency_ms=latency_ms,
                    )
                    finished = True
                    self._turn_buffer.append(turn_id, event_name, data)
                    self._turn_buffer.complete(turn_id)
                    return
                if isinstance(event, ErrorEvent):
                    elapsed = int(round((time.monotonic() - started) * 1000))
                    await sink.flush()
                    if not sink.has_recorded("error"):
                        await self._record(
                            run.id,
                            "error",
                            {
                                "error": event.error,
                                "code": event.code,
                                "source": "loop",
                            },
                        )
                    await self._finish_run(
                        run.id,
                        status="failed",
                        stop_reason="error",
                        usage=usage,
                        latency_ms=latency_ms if latency_ms is not None else elapsed,
                        error=event.error,
                    )
                    finished = True
                    self._turn_buffer.append(turn_id, event_name, data)
                    self._turn_buffer.complete(turn_id)
                    return
                self._turn_buffer.append(turn_id, event_name, data)
        except Exception as exc:
            logger.exception("Unexpected error streaming chat events")
            elapsed = int(round((time.monotonic() - started) * 1000))
            await sink.flush()
            if not finished:
                if not sink.has_recorded("error"):
                    await self._record(
                        run.id,
                        "error",
                        {
                            "error": str(exc),
                            "code": (
                                "max_iterations"
                                if isinstance(exc, MaxIterationsError)
                                else None
                            ),
                            "type": type(exc).__name__,
                        },
                    )
                await self._finish_run(
                    run.id,
                    status="failed",
                    stop_reason="error",
                    usage=usage,
                    latency_ms=latency_ms if latency_ms is not None else elapsed,
                    error=str(exc),
                )
                finished = True
            if not self._turn_buffer.is_complete(turn_id):
                self._turn_buffer.append(
                    turn_id, "error", {"error": str(exc), "code": None}
                )
        finally:
            if not finished:
                elapsed = int(round((time.monotonic() - started) * 1000))
                await sink.flush()
                if not sink.has_recorded("error"):
                    await self._record(
                        run.id,
                        "error",
                        {
                            "error": "turn ended without a terminal response",
                            "code": None,
                            "source": "execution",
                        },
                    )
                await self._finish_run(
                    run.id,
                    status="failed",
                    stop_reason="error",
                    usage=usage,
                    latency_ms=latency_ms if latency_ms is not None else elapsed,
                    error="turn ended without a terminal response",
                )
            self._turn_buffer.complete(turn_id)

    async def _run_turn(
        self,
        turn_id: str,
        *,
        session_id: UUID,
        user_message: str,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,
    ) -> None:
        """Drain the loop into the turn buffer; every failure becomes a frame."""
        try:
            async for event in self.stream_chat(
                session_id,
                user_message,
                max_iterations=max_iterations,
                stream=stream,
                trace_enabled=trace_enabled,
            ):
                encoded = encode_frame(event)
                if encoded is None:
                    logger.warning("Unhandled loop event: %s", type(event).__name__)
                    continue
                event_name, data = encoded
                if isinstance(event, ResponseDoneEvent):
                    # Attribution before the client sees the done frame.
                    if on_done is not None:
                        await on_done(event)
                    self._turn_buffer.append(turn_id, event_name, data)
                    self._turn_buffer.complete(turn_id)
                    return
                self._turn_buffer.append(turn_id, event_name, data)
                if isinstance(event, ErrorEvent):
                    self._turn_buffer.complete(turn_id)
                    return
        except Exception as exc:
            # Unexpected loop failures become an error frame (never silent and
            # never re-raised out of a detached task).
            logger.exception("Unexpected error streaming chat events")
            if not self._turn_buffer.is_complete(turn_id):
                self._turn_buffer.append(
                    turn_id, "error", {"error": str(exc), "code": None}
                )
        finally:
            self._turn_buffer.complete(turn_id)

    async def _extract_user_facts(self, user_message: str, session_id: UUID) -> None:
        """Extract and store facts from the user's message, best-effort.

        Conversation extraction is a side channel: no extractor configured
        means a no-op, and any failure is logged without breaking the chat.
        """
        if self._conversation_extractor is None:
            return
        try:
            await self._conversation_extractor.extract_and_store(
                user_message, session_id=session_id
            )
        except Exception:
            logger.warning(
                "Conversation fact extraction failed; continuing chat", exc_info=True
            )

    async def create_goal(
        self,
        description: str,
        priority: str = "normal",
        deadline: Any | None = None,
    ) -> Goal:
        """
        Create a goal and start execution.

        Args:
            description: Goal description
            priority: Goal priority
            deadline: Optional deadline

        Returns:
            The created Goal
        """
        goal = Goal(
            id=uuid4(),
            description=description,
            priority=priority,
            deadline=deadline,
            status=GoalStatus.PENDING,
            created_at=time.time(),
        )
        await self._goal_repository.create(goal)

        # The goal owns a hidden thread and a run from its first step (#287).
        await self._open_goal_execution(goal)

        # Start the goal in the background. No "goal.created" event is
        # emitted here: this module subscribes to it, so emitting would
        # start the goal twice (once synchronously via handle_event while
        # the POST is still in flight, once via the task below).
        self._spawn_goal_task(goal)

        return goal

    async def _open_goal_execution(self, goal: Goal) -> tuple[Thread, Run] | None:
        """The hidden goal thread and its linked run (#287).

        A goal's thread is reused across resumptions; an already running run
        is reused so ``create_goal`` and the spawned task open one run, not two.
        Returns None only when no thread repository is wired (legacy tests).
        """
        if self._thread_repository is None:
            return None
        thread = self._goal_threads.get(goal.id)
        if thread is None:
            conversation_id = await self._resolve_conversation_id()
            thread = await ensure_goal_thread(self._thread_repository, conversation_id, goal)
            self._goal_threads[goal.id] = thread
        run = self._goal_runs.get(goal.id)
        if (
            run is not None
            and str(run.status) == RunStatus.RUNNING.value
            and run.thread_id == thread.id
        ):
            return thread, run
        conversation_id = (
            getattr(thread, "conversation_id", None) or await self._resolve_conversation_id()
        )
        run = await self._start_run(conversation_id, thread.id, "goal", goal_id=goal.id)
        self._goal_runs[goal.id] = run
        await self._record(
            run.id,
            "thread_routed",
            {
                "conversation_id": str(conversation_id),
                "source_thread_id": None,
                "target_thread_id": str(thread.id),
                "from_thread_id": None,
                "to_thread_id": str(thread.id),
                "reason": "goal_thread",
                "created_thread": False,
                "degraded": False,
                "goal_id": str(goal.id),
            },
        )
        return thread, run

    async def get_goal(self, goal_id: UUID) -> Goal | None:
        """Get a goal by ID."""
        return await self._goal_repository.get(goal_id)

    async def get_goal_result(self, goal_id: UUID) -> GoalResult | None:
        """Get the terminal result of a finished goal, if any."""
        return self._goal_results.get(goal_id)

    async def list_active_goals(self) -> list[Goal]:
        """List active goals (pending, running, or paused)."""
        return await self._goal_repository.list_active()

    async def resume_in_flight(self) -> None:
        """
        Resume goals left running at shutdown.

        Goals with status RUNNING are marked PENDING (started_at reset),
        persisted, and re-scheduled for execution. Direct startup call —
        not routed through the event bus.
        """
        goals = await self._goal_repository.get_in_flight()
        for goal in goals:
            goal.status = GoalStatus.PENDING
            goal.started_at = None
            await self._goal_repository.update(goal)
            self._spawn_goal_task(goal)

    async def run_goal(
        self,
        goal_id: UUID,
        description: str,
        *,
        max_iterations: int | None = None,
    ) -> GoalResult:
        """
        Run a specific goal.

        If the goal isn't already tracked (e.g. the call arrived via an external
        `goal.created` event), a Goal entry is created on the fly so its state
        is queryable afterwards.

        Args:
            goal_id: Goal identifier
            description: Goal description
            max_iterations: Optional iteration limit

        Returns:
            GoalResult
        """
        goal = await self._goal_repository.get(goal_id)
        if goal is None:
            goal = Goal(
                id=goal_id,
                description=description,
                status=GoalStatus.PENDING,
                created_at=time.time(),
            )
            await self._goal_repository.create(goal)

        # Guard against concurrent starts (e.g. an external goal.created
        # event racing the background task): a goal already running is
        # never started twice.
        if goal.status == GoalStatus.RUNNING:
            return GoalResult(
                goal_id=goal_id,
                success=False,
                message="Goal already running",
                error="AlreadyRunning",
            )

        goal.status = GoalStatus.RUNNING
        goal.started_at = time.time()
        await self._goal_repository.update(goal)

        # The goal executes in its own hidden goal thread (#287), never in an
        # anonymous session when a thread repository is wired.
        execution = await self._open_goal_execution(goal)
        thread = execution[0] if execution is not None else None
        run = execution[1] if execution is not None else None
        sink = _RunDebugSink(self._observability, run.id) if run is not None else None
        run_context = (
            RunContext(
                conversation_id=run.conversation_id,
                thread_id=thread.id,
                run_id=run.id,
            )
            if execution is not None and thread is not None and run is not None
            else None
        )
        started = time.monotonic()

        await self._emit_goal_event(goal_id, "started", {
            "description": description,
            "timestamp": goal.started_at,
        })

        try:
            result = await self._invoke_loop_run_goal(
                goal_id,
                description,
                max_iterations=max_iterations,
                session_id=thread.id if thread is not None else None,
                run_context=run_context,
                debug_sink=sink,
            )

            goal.status = GoalStatus.COMPLETED
            goal.completed_at = time.time()
            await self._goal_repository.update(goal)

            await self._emit_goal_event(goal_id, "completed", {
                "description": goal.description,
                "message": result.message,
                "iterations": result.iterations,
                "timestamp": goal.completed_at,
            })

            # Keep the terminal result so GET /goals/{id} can report the
            # actual message/iterations, not just the goal metadata.
            self._goal_results[goal_id] = result

            elapsed = int(round((time.monotonic() - started) * 1000))
            await self._finish_execution_run(
                execution,
                sink=sink,
                status="completed" if result.success else "failed",
                stop_reason="responded" if result.success else "error",
                latency_ms=elapsed,
                error=result.error,
            )
            await self._append_report_turn(
                execution,
                kind="goal",
                title=(
                    f"Goal completed: {goal.description}"
                    if result.success
                    else f"Goal failed: {goal.description}"
                ),
                body=result.message or result.error or "",
                goal=goal,
            )
            self._goal_runs.pop(goal_id, None)

            return result

        except MaxIterationsError:
            goal.status = GoalStatus.FAILED
            goal.error = "Max iterations exceeded"
            goal.completed_at = time.time()
            await self._goal_repository.update(goal)

            await self._emit_goal_event(goal_id, "failed", {
                "description": goal.description,
                "error": goal.error,
                "timestamp": goal.completed_at,
            })

            result = GoalResult(
                goal_id=goal_id,
                success=False,
                message="Goal exceeded maximum iterations",
                error="MaxIterationsError",
            )
            self._goal_results[goal_id] = result

            elapsed = int(round((time.monotonic() - started) * 1000))
            await self._finish_execution_run(
                execution,
                sink=sink,
                status="failed",
                stop_reason="max_iterations",
                latency_ms=elapsed,
                error="Max iterations exceeded",
            )
            await self._append_report_turn(
                execution,
                kind="goal",
                title=f"Goal failed: {goal.description}",
                body=result.message,
                goal=goal,
            )
            self._goal_runs.pop(goal_id, None)

            return result

        except Exception as e:
            goal.status = GoalStatus.FAILED
            goal.error = str(e)
            goal.completed_at = time.time()
            await self._goal_repository.update(goal)

            await self._emit_goal_event(goal_id, "failed", {
                "description": goal.description,
                "error": goal.error,
                "timestamp": goal.completed_at,
            })

            result = GoalResult(
                goal_id=goal_id,
                success=False,
                message="Goal failed",
                error=str(e),
            )
            self._goal_results[goal_id] = result

            elapsed = int(round((time.monotonic() - started) * 1000))
            await self._finish_execution_run(
                execution,
                sink=sink,
                status="failed",
                stop_reason="error",
                latency_ms=elapsed,
                error=str(e),
            )
            await self._append_report_turn(
                execution,
                kind="goal",
                title=f"Goal failed: {goal.description}",
                body=str(e),
                goal=goal,
            )
            self._goal_runs.pop(goal_id, None)

            return result

    async def _invoke_loop_run_goal(
        self,
        goal_id: UUID,
        description: str,
        *,
        max_iterations: int | None = None,
        session_id: UUID | None = None,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> GoalResult:
        """Call ``agent_loop.run_goal`` passing only the kwargs it accepts."""
        function = self._agent_loop.run_goal
        kwargs: dict[str, Any] = {
            "goal_id": goal_id,
            "description": description,
            "max_iterations": max_iterations,
        }
        extras = {
            "session_id": session_id,
            "run_context": run_context,
            "debug_sink": debug_sink,
        }
        active = {key: value for key, value in extras.items() if value is not None}
        if active:
            parameters: Mapping[str, inspect.Parameter]
            try:
                parameters = inspect.signature(function).parameters
            except (TypeError, ValueError):
                parameters = {}
            accepts_kwargs = not parameters or any(
                parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
            )
            for key, value in active.items():
                if accepts_kwargs or key in parameters:
                    kwargs[key] = value
        return await function(**kwargs)

    async def start_background_run(
        self,
        description: str = "",
        *,
        user_message: str | None = None,
        max_iterations: int | None = None,
        wait: bool = False,
    ) -> Run:
        """Start a background run in a hidden ``background`` thread (#287).

        The run is linked to the conversation through its thread; its internal
        transcript stays in the hidden thread and a terminal report turn is
        appended to the ``main`` thread. Returns the started Run; with
        ``wait=True`` the coroutine only returns after the run terminates.
        """
        if self._thread_repository is None:
            raise RuntimeError("background runs require a thread repository")
        text = (description or user_message or "").strip() or "Background task"
        conversation_id = await self._resolve_conversation_id()
        thread = await ensure_background_thread(self._thread_repository, conversation_id, text)
        run = await self._start_run(conversation_id, thread.id, "background")
        await self._record(
            run.id,
            "thread_routed",
            {
                "conversation_id": str(conversation_id),
                "source_thread_id": None,
                "target_thread_id": str(thread.id),
                "from_thread_id": None,
                "to_thread_id": str(thread.id),
                "reason": "background_thread",
                "created_thread": True,
                "degraded": False,
            },
        )
        task = asyncio.create_task(
            self._run_background_task(
                thread,
                run,
                text,
                max_iterations=max_iterations,
            )
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        if wait:
            await task
        return run

    async def run_background(
        self,
        description: str = "",
        *,
        user_message: str | None = None,
        max_iterations: int | None = None,
    ) -> Run:
        """Start a background run and await its terminal outcome (#287 seam)."""
        return await self.start_background_run(
            description,
            user_message=user_message,
            max_iterations=max_iterations,
            wait=True,
        )

    async def _run_background_task(
        self,
        thread: Thread,
        run: Run,
        description: str,
        *,
        max_iterations: int | None = None,
    ) -> None:
        """Run the background work in its hidden thread, then report to main."""
        sink = _RunDebugSink(self._observability, run.id)
        run_context = RunContext(
            conversation_id=run.conversation_id,
            thread_id=thread.id,
            run_id=run.id,
        )
        status = "completed"
        stop_reason = "responded"
        error: str | None = None
        reply = ""
        usage: dict[str, int] | None = None
        latency_ms: int | None = None
        started = time.monotonic()
        try:
            async for event in self.stream_chat(
                thread.id,
                description,
                max_iterations=max_iterations,
                stream=False,
                trace_enabled=False,
                run_context=run_context,
                debug_sink=sink,
            ):
                if isinstance(event, AskUserEvent):
                    stop_reason = "ask_user"
                elif isinstance(event, ConsentRequestedEvent):
                    stop_reason = "consent_requested"
                elif isinstance(event, ErrorEvent):
                    status = "failed"
                    stop_reason = "error"
                    error = event.error
                    reply = reply or event.error or ""
                elif isinstance(event, ResponseDoneEvent):
                    if event.message:
                        reply = event.message
                    if event.usage is not None:
                        usage = {
                            "prompt_tokens": event.usage.prompt_tokens,
                            "completion_tokens": event.usage.completion_tokens,
                            "total_tokens": event.usage.total_tokens,
                        }
                    if event.latency_ms is not None:
                        latency_ms = int(round(event.latency_ms))
        except Exception as exc:
            logger.exception("Background run %s failed", run.id)
            status = "failed"
            stop_reason = "error"
            error = error or str(exc)
            reply = reply or error
        elapsed = int(round((time.monotonic() - started) * 1000))
        await sink.flush()
        if error and not sink.has_recorded("error"):
            await self._record(
                run.id,
                "error",
                {"error": error, "code": None, "source": "background"},
            )
        await self._finish_run(
            run.id,
            status=status,
            stop_reason=stop_reason,
            usage=usage,
            latency_ms=latency_ms if latency_ms is not None else elapsed,
            error=error,
        )
        if status in ("completed", "failed"):
            title = (
                f"Background task completed: {description}"
                if status == "completed"
                else f"Background task failed: {description}"
            )
            await self._append_report_turn(
                (thread, run),
                kind="background",
                title=title,
                body=reply or error or "",
            )

    async def _finish_execution_run(
        self,
        execution: tuple[Thread, Run] | None,
        *,
        sink: _RunDebugSink | None = None,
        status: str,
        stop_reason: str | None = None,
        usage: dict[str, int] | None = None,
        latency_ms: int | None = None,
        error: str | None = None,
    ) -> None:
        if execution is None:
            return
        _thread, run = execution
        if sink is not None:
            await sink.flush()
        if error and (sink is None or not sink.has_recorded("error")):
            await self._record(
                run.id,
                "error",
                {"error": error, "code": stop_reason, "source": "goal"},
            )
        await self._finish_run(
            run.id,
            status=status,
            stop_reason=stop_reason,
            usage=usage,
            latency_ms=latency_ms,
            error=error,
        )

    def _report_message_store(self) -> Any | None:
        if self._session_repository is not None:
            return self._session_repository
        if self._thread_repository is not None and callable(
            getattr(self._thread_repository, "add_message", None)
        ):
            return self._thread_repository
        loop_repository = getattr(self._agent_loop, "session_repository", None)
        if loop_repository is None:
            loop_repository = getattr(self._agent_loop, "_session_repository", None)
        return loop_repository

    async def _append_report_turn(
        self,
        execution: tuple[Thread, Run] | None,
        *,
        kind: str,
        title: str,
        body: str,
        goal: Goal | None = None,
    ) -> None:
        """Append one assistant report turn to the main thread (#287).

        The report carries the goal/thread/run ids for traceability and never
        re-runs the loop or duplicates the original user message. Fail-open:
        a missing store or persistence failure logs and never breaks the goal.
        """
        if execution is None or self._thread_repository is None:
            return
        thread, run = execution
        conversation_id = (
            getattr(thread, "conversation_id", None) or await self._resolve_conversation_id()
        )
        try:
            main = await ensure_main_thread(self._thread_repository, conversation_id)
        except Exception:
            logger.warning(
                "Resolving the main thread for the %s report failed",
                kind,
                exc_info=True,
            )
            return
        store = self._report_message_store()
        if store is None:
            logger.warning("No message store is wired; skipping the %s report turn", kind)
            return
        content = self._format_report_turn(
            title=title, body=body, thread=thread, run=run, goal=goal
        )
        try:
            await store.add_message(
                main.id,
                MessageRole.ASSISTANT,
                content,
                run_id=run.id,
            )
        except TypeError as exc:
            if "run_id" not in str(exc):
                logger.warning("Appending the %s report turn failed", kind, exc_info=True)
                return
            try:
                await store.add_message(main.id, MessageRole.ASSISTANT, content)
            except Exception:
                logger.warning(
                    "Appending the %s report turn failed",
                    kind,
                    exc_info=True,
                )
        except Exception:
            logger.warning("Appending the %s report turn failed", kind, exc_info=True)

    @staticmethod
    def _format_report_turn(
        *,
        title: str,
        body: str,
        thread: Thread,
        run: Run,
        goal: Goal | None = None,
    ) -> str:
        references: list[str] = []
        if goal is not None:
            references.append(f"goal_id={goal.id}")
        references.append(f"thread_id={thread.id}")
        references.append(f"run_id={run.id}")
        lines = [title.strip() or "Report"]
        body_text = (body or "").strip()
        if body_text:
            lines.extend(["", body_text])
        lines.extend(["", "[" + " ".join(references) + "]"])
        return "\n".join(lines)

    async def handle_event(self, event: Any) -> None:
        """
        Handle subscribed events.

        Events:
        - goal.created: Start goal execution
        - recommendation.executed: Log recommendation execution
        """
        event_type = getattr(event, 'type', None) or getattr(event, 'event_type', None)
        payload = getattr(event, 'payload', {})

        if event_type == "goal.created":
            goal_id = payload.get("goal_id")
            description = payload.get("description", "")

            if goal_id:
                try:
                    await self.run_goal(UUID(goal_id), description)
                except Exception as e:
                    logger.error(f"Failed to run goal {goal_id}: {e}")

        elif event_type == "recommendation.executed":
            # Log recommendation execution
            logger.info(f"Recommendation executed: {payload}")

    def _spawn_goal_task(self, goal: Goal) -> asyncio.Task[None]:
        """Start a goal's background task, keeping a strong reference to it.

        Without the reference the task could be garbage-collected before it
        runs, leaving the goal stuck PENDING forever. The done-callback
        discards the reference once the task finishes.
        """
        task = asyncio.create_task(self._run_goal_async(goal))
        self._goal_tasks.add(task)
        task.add_done_callback(self._goal_tasks.discard)
        return task

    async def _run_goal_async(self, goal: Goal) -> None:
        """Background task to run a goal."""
        try:
            await self.run_goal(goal.id, goal.description)
        except Exception as e:
            logger.error(f"Background goal {goal.id} failed: {e}")

    async def _emit_goal_event(
        self, goal_id: UUID, status: str, data: dict[str, Any]
    ) -> None:
        """Emit a goal status event."""
        await self._emitter.emit(
            f"goal.{status}",
            {"goal_id": str(goal_id), **data},
        )

    async def subscribe(self) -> None:
        """Subscribe to events."""
        if self._event_bus:
            await self._event_bus.subscribe("goal.created", self.handle_event)
            await self._event_bus.subscribe("recommendation.executed", self.handle_event)
