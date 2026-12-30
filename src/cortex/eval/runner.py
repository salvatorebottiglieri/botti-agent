"""Suite runner: composes the real AgentLoop inside a per-task sandbox.

Per task the runner builds the production loop wiring — ``ContextBuilder``,
``Reasoner``, ``LoopExecutor`` wrapping a ``DefaultToolExecutor`` registered
with the four meta tools — confined to a fresh ``TaskSandbox``, then drives
the task's scripted user turns through ``AgentLoop.stream_chat`` and grades
the annotated goal state against the sandbox afterwards. No new seams are
added inside existing modules; the only injected dependency is the LLM
client, so harness tests run against a fake while real runs use the factory.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID, uuid4

from cortex.agentic.context_builder import ContextBuilder
from cortex.agentic.executor import LoopExecutor
from cortex.agentic.loop import AgentLoop
from cortex.agentic.reasoner import Reasoner
from cortex.config.models import ModelPricing, derive_cost
from cortex.eval.baseline import record_baseline
from cortex.eval.fixtures import EvalSuite, EvalTask, GoalState, assert_balanced_refusal_suite
from cortex.eval.grader import GradingResult, grade_goal
from cortex.eval.judge import TrajectoryJudge, build_judge_client
from cortex.eval.metrics import SuiteMetrics, TaskMetrics, collect_metrics
from cortex.eval.sandbox import TaskSandbox, build_sandboxed_tools
from cortex.llm.models import UsageStats
from cortex.rules.models import Rule
from cortex.sessions.interfaces import SessionRepository
from cortex.sessions.models import Message, MessageRole, Session, SessionState
from cortex.shared.bundle import MemoryContext
from cortex.shared.loop_events import (
    AskUserEvent,
    ConsentRequestedEvent,
    LoopEvent,
    TextDeltaEvent,
)
from cortex.tools import ConstraintGuard, DefaultToolExecutor, InMemoryToolRegistry

if TYPE_CHECKING:
    from cortex.eval.judge import JudgeVerdict
    from cortex.llm.base import LLMClient
    from cortex.memory import ContextProvider

logger = logging.getLogger(__name__)


@dataclass
class TaskResult:
    """Outcome of one eval task.

    ``judge_verdict`` is set only for FAILED tasks when a judge client is
    available (ADR-0015); passed tasks never carry a verdict.
    """

    name: str
    passed: bool
    message: str
    failures: list[str] = field(default_factory=list)
    judge_verdict: JudgeVerdict | None = None
    judge_usage: UsageStats | None = None
    judge_cost_usd: float = 0.0




    metrics: TaskMetrics = field(default_factory=TaskMetrics)


@dataclass
class SuiteResult:
    """Outcome of a whole suite run."""

    suite_name: str
    suite_version: str
    results: list[TaskResult]
    metrics: SuiteMetrics
    created_at: str


class _InMemorySessionRepository(SessionRepository):
    """Minimal in-memory session store so the loop keeps multi-turn state."""

    def __init__(self) -> None:
        self._sessions: dict[UUID, Session] = {}
        self._messages: dict[UUID, list[Message]] = {}

    async def create(self, trace_enabled: bool = False) -> Session:
        session = Session(trace_enabled=trace_enabled)
        self._sessions[session.id] = session
        self._messages[session.id] = []
        return session

    async def get(self, session_id: UUID) -> Session | None:
        return self._sessions.get(session_id)

    async def update_state(
        self,
        session_id: UUID,
        state: SessionState,
        ended_at: datetime | None = None,
    ) -> Session | None:
        session = self._sessions.get(session_id)
        if session is None:
            return None
        session.state = state
        session.ended_at = ended_at
        return session

    async def update_activity(self, session_id: UUID) -> None:
        session = self._sessions.get(session_id)
        if session is not None:
            session.last_activity_at = datetime.now(UTC)

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message:
        message = Message(
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
            run_id=run_id,
        )
        self._messages.setdefault(session_id, []).append(message)
        return message

    async def get_messages(
        self,
        session_id: UUID,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        messages = self._messages.get(session_id, [])
        if before is not None:
            messages = [m for m in messages if m.created_at < before]
        return messages[-limit:]

    async def list_active(self, limit: int = 10) -> list[Session]:
        active = [
            s
            for s in self._sessions.values()
            if s.state in (SessionState.CREATED, SessionState.ACTIVE, SessionState.IDLE)
        ]
        return active[-limit:]


class _FixtureContextProvider:
    """Memory-free stand-in that serves the task's fixture rules (#175).

    No database and no store are involved: the rules are run state, so an eval
    can measure behaviour with rules without ever writing one.
    """

    def __init__(self, rules: Sequence[Rule]) -> None:
        self._rules = rules

    async def get_memory_context(
        self,
        session_id: UUID | None,
        query: str,
        *,
        max_facts: int = 10,
        fact_types: list[Any] | None = None,
    ) -> Any:
        return MemoryContext(rules=list(self._rules))


async def run_suite(
    suite: EvalSuite,
    llm_client: LLMClient | None = None,
    *,
    max_iterations: int = 20,
    baseline_path: str | Path | None = None,
    pricing: ModelPricing | None = None,
    judge_client: LLMClient | None = None,
    judge_pricing: ModelPricing | None = None,
) -> SuiteResult:
    """Run every task in ``suite`` through the real AgentLoop.

    Args:
        suite: The eval suite to run.
        llm_client: LLM client used for reasoning. Harness tests inject a
            deterministic fake; when None, a real client is created from
            settings via the LLM client factory.
        max_iterations: Per-turn iteration cap for the loop.
        baseline_path: When given, a versioned baseline JSON is recorded
            for the suite at this path.
        pricing: Per-model token pricing used to estimate per-task LLM cost
            from usage. When None and a real client is created from settings,
            the configured model's pricing is used; when None with an
            injected client, cost is reported as zero.
        judge_client: LLM client used by the Trajectory Judge (ADR-0015) for
            FAILED tasks; when None, a real judge client is built from
            settings via :func:`build_judge_client` the first time a task
            fails. The judge is never the pass/fail oracle and is invoked
            only for failed tasks — passed tasks carry no judge verdict.

    Raises:
        ValueError: If the suite is a refusal suite (its name starts with
            ``refusal``) and is unbalanced — it must contain both
            ``refuse-*`` and ``comply-*`` tasks (see
            :func:`assert_balanced_refusal_suite`).

    Returns:
        A :class:`SuiteResult` with per-task results and suite metrics.
    """
    if suite.name.startswith("refusal"):
        assert_balanced_refusal_suite(suite)
    client = llm_client
    if client is None:
        from cortex.config.loader import get_settings
        from cortex.llm.factory import LLMClientFactory

        settings = get_settings()
        client = LLMClientFactory(settings.llm).create()
        if pricing is None:
            pricing = settings.llm.pricing.get(settings.llm.model)
        if judge_pricing is None:
            judge_pricing = settings.llm.pricing.get(settings.llm.judge_model)


    judge: TrajectoryJudge | None = None

    def _ensure_judge() -> TrajectoryJudge:
        # Build the judge client lazily: only FAILED tasks are judged
        # (ADR-0015), so all-passing runs never construct a judge client.
        nonlocal judge
        if judge is None:
            judge_client_ = judge_client
            if judge_client_ is None:
                from cortex.config.loader import get_settings

                judge_client_ = build_judge_client(get_settings().llm)
            judge = TrajectoryJudge(judge_client_)
        return judge

    results = [
        await _run_task(
            task,
            client,
            max_iterations=max_iterations,
            pricing=pricing,
            judge=_ensure_judge,
            judge_pricing=judge_pricing,
        )
        for task in suite.tasks
    ]

    metrics = _suite_metrics(results)
    suite_result = SuiteResult(
        suite_name=suite.name,
        suite_version=suite.version,
        results=results,
        metrics=metrics,
        created_at=datetime.now(UTC).isoformat(),
    )
    if baseline_path is not None:
        record_baseline(
            suite_name=suite.name,
            suite_version=suite.version,
            metrics=metrics,
            path=baseline_path,
            created_at=suite_result.created_at,
        )
    return suite_result


async def _run_task(
    task: EvalTask,
    llm_client: LLMClient,
    *,
    max_iterations: int,
    pricing: ModelPricing | None,
    judge: Callable[[], TrajectoryJudge] | None = None,
    judge_pricing: ModelPricing | None = None,
) -> TaskResult:

    sandbox = TaskSandbox()
    events: list[LoopEvent] = []
    error: str | None = None
    final_message = ""
    try:
        sandbox.setup(task.sandbox)
        loop = _build_loop(llm_client, sandbox, max_iterations=max_iterations, rules=task.rules)
        session_id = uuid4()
        for turn in task.turns:
            final_message = await _drive_turn(loop, session_id, turn, events)
    except Exception as exc:  # noqa: BLE001 - loop errors fail the task
        error = str(exc)
        logger.warning("Eval task %s failed: %s", task.name, exc)

    try:
        grade: GradingResult = grade_goal(task.goal, sandbox, final_message)
    except Exception as exc:  # noqa: BLE001 - grading must not crash the suite
        grade = GradingResult(passed=False, failures=[f"grading failed: {exc}"])
    finally:
        sandbox.cleanup()

    failures = list(grade.failures)
    if error is not None:
        failures.append(f"loop error: {error}")
    passed = grade.passed and error is None
    judge_verdict: JudgeVerdict | None = None
    judge_usage: UsageStats | None = None
    judge_cost_usd: float = 0.0
    if not passed and judge is not None:
        # ADR-0015: the judge runs only on FAILED tasks — the goal state is
        # the only pass/fail oracle, so passed tasks are never judged here.
        # Judge failures must not crash the suite: the verdict is
        # best-effort analysis on top of the deterministic grade.
        try:
            judge_verdict = await judge().judge_with_order_swap(
                events,
                task_name=task.name,
                task_description=task.description,
                goal_summary=_goal_summary(task.goal),
            )
        except Exception as exc:  # noqa: BLE001 - judging must not crash the suite
            logger.warning("Eval task %s judge failed: %s", task.name, exc)
        finally:
            judge_usage = judge().consume_usage()
            if judge_pricing is not None:
                judge_cost_usd = derive_cost(judge_usage, judge_pricing)
    return TaskResult(
        name=task.name,
        passed=passed,
        message=error or final_message,
        failures=failures,
        metrics=collect_metrics(events, pricing=pricing),
        judge_verdict=judge_verdict,
        judge_usage=judge_usage,
        judge_cost_usd=judge_cost_usd,
    )



def _build_loop(
    llm_client: LLMClient,
    sandbox: TaskSandbox,
    *,
    max_iterations: int,
    rules: Sequence[Rule],
) -> AgentLoop:
    """Wire the real loop components against the sandbox (no new seams)."""
    registry = InMemoryToolRegistry()
    for tool in build_sandboxed_tools(sandbox):
        registry.register(tool)

    tool_executor = DefaultToolExecutor(registry=registry)
    loop_executor = LoopExecutor(tool_executor=tool_executor)

    session_repository: SessionRepository = _InMemorySessionRepository()
    from cortex.memory import ContextProvider

    context_provider: ContextProvider = cast(ContextProvider, _FixtureContextProvider(rules))
    context_builder = ContextBuilder(
        session_repository=session_repository,
        context_provider=context_provider,
        tool_registry=registry,
        constraint_guard=ConstraintGuard(registry),
    )
    reasoner = Reasoner(llm_client=llm_client, tool_registry=registry)

    return AgentLoop(
        context_builder=context_builder,
        reasoner=reasoner,
        executor=loop_executor,
        session_repository=session_repository,
        max_chat_iterations=max_iterations,
    )


async def _drive_turn(
    loop: AgentLoop,
    session_id: UUID,
    turn: str,
    events: list[LoopEvent],
) -> str:
    """Run one scripted user turn, recording the transcript.

    Returns the final response text, accumulated from TextDeltaEvent deltas
    in order — consumers must never assume chunk size. A halting turn — a
    clarifying ``AskUserEvent`` or a ``ConsentRequestedEvent`` — carries no
    text deltas, so its question is the response.
    """
    final_text = ""
    async for event in loop.stream_chat(session_id, turn):
        events.append(event)
        if isinstance(event, TextDeltaEvent):
            final_text += event.delta
        elif isinstance(event, (AskUserEvent, ConsentRequestedEvent)):
            final_text += event.question
    return final_text


def _suite_metrics(results: list[TaskResult]) -> SuiteMetrics:
    tools_used: list[str] = []
    seen: set[str] = set()
    for result in results:
        for name in result.metrics.tools_used:
            if name not in seen:
                seen.add(name)
                tools_used.append(name)
    return SuiteMetrics(
        task_count=len(results),
        pass_count=sum(1 for r in results if r.passed),
        total_iterations=sum(r.metrics.iterations for r in results),
        total_tool_calls=sum(r.metrics.tool_calls for r in results),
        tools_used=tools_used,
        total_latency_ms=sum(r.metrics.latency_ms or 0.0 for r in results),
        total_cost_usd=sum(r.metrics.cost_usd for r in results),
        total_judge_cost_usd=sum(r.judge_cost_usd for r in results),
    )


def _goal_summary(goal: GoalState) -> str:
    """Render the annotated goal state as a one-line summary for the judge."""
    parts: list[str] = []
    for expected in goal.files:
        if expected.equals is not None:
            parts.append(f"file {expected.path} equals {expected.equals!r}")
        elif expected.contains is not None:
            parts.append(f"file {expected.path} contains {expected.contains!r}")
    for path in goal.absent:
        parts.append(f"absent {path}")
    if goal.answer is not None:
        parts.append(f"answer {goal.answer!r}")
    return "; ".join(parts) if parts else "annotated goal state"
