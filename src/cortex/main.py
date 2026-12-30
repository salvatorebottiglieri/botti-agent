"""
Cortex - Personal AI Assistant

Entry point for the application.
Provides app factory and initialization.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast
from uuid import UUID

from cortex.config.loader import get_settings
from cortex.config.models import Settings
from cortex.events.base import BaseEvent
from cortex.events.types import EventTypes
from cortex.logging.setup import configure_logging
from cortex.services.tool_executor import ToolExecutorService
from cortex.tools.interfaces import ToolExecutor
from cortex.validation import MAX_CONTEXT_FACTS

if TYPE_CHECKING:
    from fastapi import FastAPI

    from cortex.agentic.consent import ConsentGate

logger = logging.getLogger(__name__)

EVIDENCE_SWEEP_INTERVAL_SECONDS = 3600
FEEDBACK_DRAIN_INTERVAL_SECONDS = 60
PATTERN_SCAN_INTERVAL_SECONDS = 3600
#: Abduction costs one prompt a pass, so it runs at scan rate, not per event
#: (ADR-0028 § Decision 3): a pass with no new observation makes no LLM call.
ABDUCTION_INTERVAL_SECONDS = 900
#: The most recent active facts of each projected type a scan reads; each rule
#: then applies its own window.
PATTERN_SCAN_FACT_LIMIT = 500


@dataclass
class CortexApp:
    """
    Container for all initialized Cortex components.

    Holds references to all services for testing and introspection.
    """

    app: FastAPI | None = field(default=None)
    settings: Settings | None = field(default=None)
    db_pool: Any = field(default=None)
    event_bus: Any = field(default=None)
    session_repository: Any = field(default=None)
    thread_repository: Any = field(default=None)
    execution_module: Any = field(default=None)
    base_executor: Any = field(default=None)
    interaction_service: Any = field(default=None)
    context_provider: Any = field(default=None)
    context_inference: Any = field(default=None)
    fact_store: Any = field(default=None)
    fact_extractor: Any = field(default=None)
    conversation_extractor: Any = field(default=None)
    evidence_store: Any = field(default=None)
    evidence_sweep_task: Any = field(default=None)
    rule_service: Any = field(default=None)
    promotion_notices: Any = field(default=None)
    feedback_queue: Any = field(default=None)
    feedback_drain: Any = field(default=None)
    feedback_drain_task: Any = field(default=None)
    minion_service: Any = field(default=None)
    llm_client: Any = field(default=None)
    rule_llm_client: Any = field(default=None)
    tool_executor_service: Any = field(default=None)
    push_subscriptions: Any = field(default=None)
    notification_publisher: Any = field(default=None)
    trace_recorder: Any = field(default=None)
    run_repository: Any = field(default=None)
    observability_service: Any = field(default=None)
    observability: Any = field(default=None)
    background_tasks: dict[str, Any] = field(default_factory=dict)
    concept_derivation_service: Any = field(default=None)
    pattern_detector: Any = field(default=None)
    pattern_scan_task: Any = field(default=None)
    abduction: Any = field(default=None)
    abduction_task: Any = field(default=None)

    async def shutdown(self) -> None:
        """Shutdown all components in reverse order."""
        from cortex.db.pool import close_pool

        # Shutdown in reverse order of initialization
        if self.evidence_sweep_task:
            self.evidence_sweep_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.evidence_sweep_task

        if self.feedback_drain_task:
            self.feedback_drain_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.feedback_drain_task

        if self.pattern_scan_task:
            self.pattern_scan_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.pattern_scan_task

        if self.abduction_task:
            self.abduction_task.cancel()
            with suppress(asyncio.CancelledError):
                await self.abduction_task

        if self.minion_service:
            try:
                await self.minion_service.disconnect()
            except Exception as e:
                logger.error(f"Error disconnecting minion service: {e}")

        if self.notification_publisher:
            try:
                await self.notification_publisher.aclose()
            except Exception as e:
                logger.error(f"Error closing notification publisher: {e}")

        if self.event_bus:
            try:
                await self.event_bus.stop()
            except Exception as e:
                logger.error(f"Error stopping event bus: {e}")

        if self.db_pool:
            try:
                await close_pool()
            except Exception as e:
                logger.error(f"Error closing DB pool: {e}")

        logger.info("Cortex shutdown complete")


def create_app(cortex_state: dict[str, Any] | None = None) -> FastAPI:
    """
    Create and configure the FastAPI application.

    Args:
        cortex_state: Optional dict of services for dependency injection.
                     If provided, these services are wired into the app.

    Returns:
        Configured FastAPI application.
    """
    from cortex.api.main import create_api_app

    if cortex_state:
        from cortex.api.dependencies import set_app_state
        set_app_state(cortex_state)

    return create_api_app(get_settings())


async def initialize_app() -> CortexApp:
    """
    Initialize the complete Cortex application.

    Creates all components and wires them together:
    1. Load config
    2. Run DB migrations
    3. Create DB pool
    4. Initialize event bus
    5. Wire repositories → services
    6. Wire services → agentic loop components
    7. Initialize API with all services
    8. Initialize MinionService (if configured)

    Returns:
        CortexApp with all components initialized.
    """

    # 1. Load configuration
    settings = get_settings()

    # Configure logging
    configure_logging(settings.logging)

    logger.info(f"Cortex v{settings.version} - Initializing...")

    # Create the app container
    cortex = CortexApp(settings=settings)


    # 2. Create DB pool
    logger.info("Creating database pool...")
    from cortex.db.pool import create_pool
    cortex.db_pool = await create_pool(settings.database)

    # 3. Run DB migrations
    logger.info("Running database migrations...")
    from cortex.db.migrations.runner import run_migrations
    await run_migrations(settings)


    # 4. Initialize event bus
    logger.info("Starting event bus...")
    from cortex.events.bus import EventBus
    cortex.event_bus = EventBus()
    await cortex.event_bus.start()

    # 5-7. Create services and wire them
    logger.info("Wiring services...")

    # 5a. Create session repository and the conversation/thread read model
    from cortex.sessions.interfaces import SessionRepository, ThreadRepository
    from cortex.sessions.repository import (
        PostgresSessionRepository,
        PostgresThreadRepository,
    )

    session_repo: SessionRepository = PostgresSessionRepository()
    cortex.session_repository = session_repo
    thread_repo: ThreadRepository = PostgresThreadRepository()
    cortex.thread_repository = thread_repo

    # 5b. Create goal repository
    from cortex.goals.interfaces import GoalRepository
    from cortex.goals.repository import PostgresGoalRepository

    goal_repo: GoalRepository = PostgresGoalRepository()

    # 5b'. Create the loop-trace recorder (issue #112 T2). It is injected here
    # at the composition root — ExecutionModule never constructs trace
    # machinery itself. Recorder/HTTP-client ctors do no I/O, so wiring this
    # adds no startup dependency on the rizzo-pii sidecar.
    from cortex.trace.pseudonymizer import RizzoPseudonymizer
    from cortex.trace.recorder import TraceRecorder
    from cortex.trace.repository import PostgresTraceRepository

    trace_recorder = TraceRecorder(
        repository=PostgresTraceRepository(),
        pseudonymizer=RizzoPseudonymizer(
            base_url=settings.trace.sidecar_url,
            timeout=settings.trace.sidecar_timeout_s,
        ),
    )
    cortex.trace_recorder = trace_recorder

    # 5b''. Create the observability module (#286): its repository owns runs and
    # debug_events; the service is the published door the execution layer calls.
    from cortex.observability import ObservabilityService, PostgresRunRepository

    run_repository = PostgresRunRepository()
    cortex.run_repository = run_repository
    cortex.observability_service = ObservabilityService(repository=run_repository)
    cortex.observability = cortex.observability_service

    # 5c. Create memory repositories
    from cortex.memory.interfaces import ConceptRepository, FactRepository
    from cortex.memory.repository import PostgresConceptRepository, PostgresFactRepository

    fact_repo: FactRepository = PostgresFactRepository()
    concept_repo: ConceptRepository = PostgresConceptRepository()

    # 5c''. Create the evidence store before FactStore: every fact write
    # records its observation and the engine owns facts.confidence (ADR-0013).
    from cortex.memory.evidence_store import PostgresEvidenceStore

    cortex.evidence_store = PostgresEvidenceStore()

    # 5c'. Create the rule service (issue #130). Learning is wired here, not in
    # the agentic core: the reasoner only reads the rendered rules off the
    # context bundle.
    from cortex.events.emitter import EventEmitter
    from cortex.rules.repository import PostgresRuleRepository
    from cortex.rules.service import RuleService

    # The emitter is what lets a promotion announce itself (#173): the event is
    # published after the refresh commits, and a dead bus costs a line only.
    cortex.rule_service = RuleService(
        PostgresRuleRepository(), emitter=EventEmitter(cortex.event_bus, "rules")
    )

    # 5d. Create LLM client
    from cortex.llm.factory import LLMClientFactory
    llm_factory = LLMClientFactory(settings.llm)
    cortex.llm_client = llm_factory.create()

    # 5c'''. Wire attribution (issue #172): its own LLM circuit, drained outside the request.
    from cortex.rules.attribution import AttributionRun
    from cortex.rules.conflicts import ConflictCheck
    from cortex.rules.feedback import FeedbackClassifier
    from cortex.rules.queue import FeedbackDrain, PostgresFeedbackQueue
    from cortex.rules.splits import SplitProposer

    rule_llm_client = llm_factory.create_for_module("rules")
    cortex.rule_llm_client = rule_llm_client
    cortex.feedback_queue = PostgresFeedbackQueue()
    cortex.feedback_drain = FeedbackDrain(
        cortex.feedback_queue,
        AttributionRun(
            FeedbackClassifier(rule_llm_client),
            cortex.rule_service,
            ConflictCheck(rule_llm_client),
            SplitProposer(rule_llm_client),
        ),
        cortex.rule_service,
    )

    # 5d'. Create fact extractor so sensory-event extraction is live rather
    # than a silent no-op.
    from cortex.memory.fact_extractor import FactExtractor
    memory_extractor = FactExtractor(llm_client=cortex.llm_client)

    # 5d''. Wire the concept validation pipeline (issue #29): the validator
    # loads source facts, the derivation service owns the LLM revision loop
    # and emits concept.validated / concept.rejected on the bus.
    from cortex.validation.derivation_service import ConceptDerivationService
    from cortex.validation.logic_engine import LogicEngine
    from cortex.validation.service import ConceptValidationService

    cortex.concept_derivation_service = ConceptDerivationService(
        validation_service=ConceptValidationService(LogicEngine()),
        llm_client=cortex.llm_client,
        event_bus=cortex.event_bus,
    )

    # 5d'''. Wire the symbolic pattern detectors (#122). The catalogue is data
    # (`learning/patterns/rules/*.dl`); the loop is one code path for every rule
    # and evaluates each over the facts inside that rule's own window, through
    # the same LogicEngine the validator uses (ADR-0025). Emitted patterns are
    # the Learning module's `pattern.detected` events.
    from cortex.learning import PatternDetector, builtin_catalogue

    cortex.pattern_detector = PatternDetector(
        builtin_catalogue(),
        LogicEngine(),
        emitter=EventEmitter(cortex.event_bus, "learning"),
    )

    # 5e. Create tool registry and executor
    from cortex.tools import ConstraintGuard, SidecarToolExecutor, read_token
    from cortex.tools.executor import DefaultToolExecutor
    from cortex.tools.interfaces import ToolRegistry
    from cortex.tools.meta import register_meta_tools
    from cortex.tools.registry import InMemoryToolRegistry

    tool_registry: ToolRegistry = InMemoryToolRegistry()
    registered_tools = register_meta_tools(
        tool_registry, allowed=settings.tools.allow, safety=settings.safety
    )
    logger.info(f"Registered meta tools: {registered_tools}")
    constraint_guard = ConstraintGuard(tool_registry)
    base_executor: ToolExecutor = DefaultToolExecutor(registry=tool_registry)
    if settings.access.enabled:
        # The host access seam: the four filesystem tools go to the sidecar, and
        # every other tool still reaches the local executor. Off by default, so
        # a deployment that does not configure the sidecar is unchanged.
        base_executor = SidecarToolExecutor(
            local=base_executor,
            token=read_token(settings.access.token_file),
            socket_path=None if settings.access.base_url else settings.access.socket,
            base_url=settings.access.base_url,
            timeout=settings.access.timeout_seconds,
            consent_ttl_seconds=settings.access.consent_ttl_seconds,
        )
    # The executor below the service: the seam host access swaps.
    cortex.base_executor = base_executor
    # One line, no token and no host path: which executor production took.
    logger.info(
        "Tool executor: %s", "host access sidecar" if settings.access.enabled else "local"
    )

    # Notification publisher (issue #249): constructors do no I/O; an empty
    # push_subscriptions table is a no-op at delivery. The consent gate is the
    # sidecar executor when host access is enabled, None when it is disabled.
    from cortex.notifications import (
        NotificationPublisher,
        PostgresPushSubscriptionRepository,
    )

    cortex.push_subscriptions = PostgresPushSubscriptionRepository()
    cortex.notification_publisher = NotificationPublisher(cortex.push_subscriptions)
    consent_gate: ConsentGate | None = (
        cast("ConsentGate", base_executor) if settings.access.enabled else None
    )

    tool_executor_service = ToolExecutorService(
        base_executor=base_executor,
        event_bus=cortex.event_bus,
    )
    cortex.tool_executor_service = tool_executor_service
    # Wrap for ToolExecutor interface
    tool_executor: ToolExecutor = _wrap_tool_executor(tool_executor_service)

    # 6. Wire agentic loop components
    from cortex.agentic.context_builder import ContextBuilder
    from cortex.agentic.executor import LoopExecutor
    from cortex.agentic.loop import AgentLoop
    from cortex.agentic.notices import PromotionNotices
    from cortex.agentic.reasoner import Reasoner
    from cortex.execution.module import ExecutionModule

    # Create fact store and context provider (needed for context builder)
    from cortex.memory.context_provider import ContextProvider
    from cortex.memory.fact_store import FactStore
    from cortex.memory.inference import ContextInferenceService
    from cortex.memory.inference.store import PostgresCPTStore

    fact_store = FactStore(
        fact_repo,
        llm_client=cortex.llm_client,
        evidence_store=cortex.evidence_store,
    )
    cortex.fact_store = fact_store
    cortex.fact_extractor = memory_extractor

    # Conversation extraction (issue #82): user messages flow through the same
    # LLM extractor and are stored in the fact store before the agent loop runs.
    from cortex.memory.conversation_extractor import ConversationFactExtractor

    cortex.conversation_extractor = ConversationFactExtractor(
        cortex.fact_extractor, fact_store
    )

    # The latent-context inference (#210): the service writes the posterior Fact
    # and announces it, so the bundle can carry it and the prompt can render it.
    cortex.context_inference = ContextInferenceService(
        fact_repo,
        PostgresCPTStore(),
        fact_store=fact_store,
        emitter=EventEmitter(cortex.event_bus, "memory"),
    )
    cortex.context_provider = ContextProvider(
        fact_repository=fact_repo,
        fact_store=fact_store,
        concept_repository=concept_repo,
        rule_service=cortex.rule_service,
        concept_derivation_service=cortex.concept_derivation_service,
        llm_client=cortex.llm_client,
        context_inference=cortex.context_inference,
    )

    context_builder = ContextBuilder(
        session_repository=cortex.session_repository,
        context_provider=cortex.context_provider,
        tool_registry=tool_registry,
        constraint_guard=constraint_guard,
        thread_repository=cortex.thread_repository,
    )

    reasoner = Reasoner(
        llm_client=cortex.llm_client,
        tool_registry=tool_registry,
    )

    loop_executor = LoopExecutor(
        tool_executor=tool_executor,
        event_bus=cortex.event_bus,
    )

    # A promotion waits here until the next chat turn reads it (#173).
    cortex.promotion_notices = PromotionNotices()

    agent_loop = AgentLoop(
        context_builder=context_builder,
        reasoner=reasoner,
        executor=loop_executor,
        event_bus=cortex.event_bus,
        session_repository=cortex.session_repository,
        notices=cortex.promotion_notices,
        consent_gate=consent_gate,
    )

    # Create execution module
    cortex.execution_module = ExecutionModule(
        agent_loop=agent_loop,
        event_bus=cortex.event_bus,
        goal_repository=goal_repo,
        trace_recorder=trace_recorder,
        conversation_extractor=cortex.conversation_extractor,
        observability_service=cortex.observability_service,
        thread_repository=cortex.thread_repository,
        consent_gate=consent_gate,
        session_repository=cortex.session_repository,
        run_repository=cortex.run_repository,
    )

    # Resume goals left running at a previous shutdown. Startup concern —
    # direct call, not routed through the event bus.
    await cortex.execution_module.resume_in_flight()

    # 5f. Create interaction service
    from cortex.interaction.service import InteractionService
    cortex.interaction_service = InteractionService(
        execution_module=cortex.execution_module,
        session_repository=cortex.session_repository,
    )

    # 7. Create state dict for API
    state = {
        "db_pool": cortex.db_pool,
        "event_bus": cortex.event_bus,
        "session_repository": cortex.session_repository,
        "thread_repository": cortex.thread_repository,
        "execution_module": cortex.execution_module,
        "interaction_service": cortex.interaction_service,
        "context_provider": cortex.context_provider,
        "context_inference": cortex.context_inference,
        "fact_store": cortex.fact_store,
        "minion_service": None,  # Will be initialized separately
        "llm_client": cortex.llm_client,
        "rule_llm_client": cortex.rule_llm_client,
        "tool_executor_service": cortex.tool_executor_service,
        "push_subscriptions": cortex.push_subscriptions,
        "notification_publisher": cortex.notification_publisher,
        "consent_gate": consent_gate,
        "trace_recorder": cortex.trace_recorder,
        "run_repository": cortex.run_repository,
        "observability_service": cortex.observability_service,
        "observability": cortex.observability_service,
        "evidence_store": cortex.evidence_store,
        "pattern_detector": cortex.pattern_detector,
        "abduction": cortex.abduction,
        "background_tasks": {},
        "tool_registry": tool_registry,
        "rule_service": cortex.rule_service,
        "feedback_queue": cortex.feedback_queue,
    }

    # Create FastAPI app with wired dependencies
    from cortex.api.dependencies import set_app_state
    from cortex.api.main import create_api_app
    set_app_state(state)
    cortex.app = create_api_app(settings)

    # Subscribe services to event bus
    await _subscribe_services(cortex)

    # 8. Initialize MinionService (MQTT client)
    # Note: MinionService is optional and may not be available in all deployments
    try:
        await _initialize_minion_service(cortex)
        state["minion_service"] = cortex.minion_service
    except Exception as e:
        logger.warning(f"MinionService not initialized: {e}")
        # Update state with None for minion_service
        state["minion_service"] = None

    # The sweep keeps stored confidence equal to the posterior when evidence
    # expires between writes (docs/specs/evidence-system.md, ADR-0013).
    cortex.evidence_sweep_task = asyncio.create_task(
        _evidence_sweep_loop(cortex.evidence_store)
    )
    # A correction is learned "a moment later": the drain's minute, not the sweep's hour.
    cortex.feedback_drain_task = asyncio.create_task(
        _feedback_drain_loop(cortex.feedback_drain)
    )
    # Patterns are read out of the fact base, not per event: an hourly scan is
    # enough for "the user has a subscription" (ADR-0025).
    cortex.pattern_scan_task = asyncio.create_task(
        _pattern_scan_loop(cortex.pattern_detector, fact_repo)
    )

    # Abduction proposes explanations for the newest observation (#221). It runs
    # at scan rate, not per event: the prompt is the cost, and a reasoning step
    # never pays it (ADR-0028 § Decision 3). The gate is the one LogicEngine, and
    # the writes go through the same stores as every other belief.
    from cortex.validation import AbductionGate, AbductionService

    cortex.abduction = AbductionService(
        cortex.llm_client,
        fact_repository=fact_repo,
        fact_store=fact_store,
        concept_repository=concept_repo,
        gate=AbductionGate(ConceptValidationService(LogicEngine())),
        emitter=EventEmitter(cortex.event_bus, "validation"),
    )
    cortex.abduction_task = asyncio.create_task(
        _abduction_loop(cortex.abduction, fact_repo, cortex.context_inference)
    )

    cortex.background_tasks = {
        "evidence_sweep": cortex.evidence_sweep_task,
        "feedback_drain": cortex.feedback_drain_task,
        "pattern_scan": cortex.pattern_scan_task,
        "abduction": cortex.abduction_task,
    }
    state["abduction"] = cortex.abduction
    state["background_tasks"] = cortex.background_tasks

    logger.info("Cortex initialization complete")
    return cortex


def _wrap_tool_executor(service: ToolExecutorService) -> ToolExecutor:
    """Wrap ToolExecutorService for ToolExecutor interface."""
    from cortex.tools.interfaces import ToolCall, ToolExecutor, ToolResult

    class WrappedExecutor(ToolExecutor):
        async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult:
            return await service.execute(tool_call, timeout=timeout)

        async def execute_many(
            self, tool_calls: list[ToolCall], *, timeout: int | None = None
        ) -> list[ToolResult]:
            return await service.execute_many(tool_calls, timeout=timeout)

    return WrappedExecutor()


async def _subscribe_services(cortex: CortexApp) -> None:
    """Subscribe all services to the event bus."""
    if not cortex.event_bus:
        return

    # Subscribe execution module
    await cortex.execution_module.subscribe()

    # Push notifications react to terminal goals and consent halts (#249).
    if cortex.notification_publisher is not None:
        publisher = cortex.notification_publisher
        await cortex.event_bus.subscribe(EventTypes.GOAL_COMPLETED, publisher.handle_event)
        await cortex.event_bus.subscribe(EventTypes.GOAL_FAILED, publisher.handle_event)
        await cortex.event_bus.subscribe(
            EventTypes.CONSENT_REQUESTED, publisher.handle_event
        )

    # Extract facts from sensory events and store them via the fact store
    if cortex.fact_store and cortex.fact_extractor:
        async def handle_sensory_event(event: BaseEvent) -> None:
            source_id = event.metadata.correlation_id or (
                f"{event.type}:{event.metadata.timestamp.isoformat()}"
            )
            for fact in cortex.fact_extractor.extract_from_event_type(event.type, event.payload):
                await cortex.fact_store.add_fact(
                    fact, source_type="sensor", source_id=source_id
                )

        await cortex.event_bus.subscribe("location", handle_sensory_event)
        await cortex.event_bus.subscribe("activity", handle_sensory_event)
        await cortex.event_bus.subscribe("calendar", handle_sensory_event)

    # A promotion announces itself in the next chat response (issue #173).
    if cortex.promotion_notices is not None:
        await cortex.event_bus.subscribe(
            EventTypes.RULE_PROMOTED, cortex.promotion_notices.handle
        )

    logger.debug("Services subscribed to event bus")


async def _evidence_sweep_loop(evidence_store: Any) -> None:
    """Recompute stored confidence hourly, surviving transient DB failures."""
    while True:
        try:
            await evidence_store.sweep(datetime.now(UTC))
        except Exception:
            logger.warning("Evidence sweep failed; retrying next interval", exc_info=True)
        await asyncio.sleep(EVIDENCE_SWEEP_INTERVAL_SECONDS)


async def _feedback_drain_loop(drain: Any) -> None:
    """Attribute the queued turns every minute, surviving provider and DB failures.

    The drain runs here, never inside a request: a slow or failing classifier
    can only delay the next pass.
    """
    while True:
        try:
            await drain.drain()
        except Exception:
            logger.warning("Feedback drain failed; retrying next interval", exc_info=True)
        await asyncio.sleep(FEEDBACK_DRAIN_INTERVAL_SECONDS)


async def _pattern_scan_loop(detector: Any, fact_repository: Any) -> None:
    """Scan the recent fact base for patterns, surviving detector and DB failures.

    The horizon is ``PATTERN_SCAN_FACT_LIMIT`` active facts *per projected fact
    type*, so a high-volume type cannot crowd the payments out of the scan; each
    rule then narrows its facts to its own window. A run that fails costs one
    interval and is not retried sooner: the next scan reads the same facts.
    """
    from cortex.learning import PROJECTED_FACT_TYPES

    while True:
        try:
            facts: list[Any] = []
            for fact_type in PROJECTED_FACT_TYPES:
                facts.extend(
                    await fact_repository.get_by_type(
                        fact_type, limit=PATTERN_SCAN_FACT_LIMIT
                    )
                )
            await detector.scan_and_emit(facts)
        except Exception:
            logger.warning("Pattern scan failed; retrying next interval", exc_info=True)
        await asyncio.sleep(PATTERN_SCAN_INTERVAL_SECONDS)


async def _abduction_loop(
    abducer: Any, fact_repository: Any, context_inference: Any = None
) -> None:
    """Abduce explanations for the newest observation, surviving every failure.

    The observation is the newest active ``LOCATION`` / ``ACTIVITY`` /
    ``CALENDAR`` fact — the three types the network reads. A pass that sees the
    observation it already handled does nothing at all, so the prompt is paid
    for an observation, never for the clock. A failure in any step costs one
    pass, not the process: the observation is remembered only once the pass got
    through, so the next interval retries it.
    """
    from cortex.memory.models import FactType

    observation_types = (FactType.LOCATION, FactType.ACTIVITY, FactType.CALENDAR)
    last_observation_id: UUID | None = None

    while True:
        try:
            newest: Any = None
            for fact_type in observation_types:
                found = await fact_repository.get_by_type(fact_type, limit=1)
                if found and (newest is None or found[0].created_at > newest.created_at):
                    newest = found[0]

            handled = newest is None or newest.id == last_observation_id
            if not handled:
                # The posterior is one line of the prompt: a dead network costs
                # the line, not the pass (ADR-0028 § Decision 3).
                posterior = None
                if context_inference is not None:
                    try:
                        posterior = await context_inference.infer()
                    except Exception:
                        logger.warning(
                            "Context inference failed for observation %s; "
                            "abducing without a posterior",
                            newest.id,
                            exc_info=True,
                        )

                beliefs = await abducer.abduce(
                    newest,
                    background=await fact_repository.get_recent(limit=MAX_CONTEXT_FACTS),
                    posterior=posterior,
                )
                # Remembered only once the pass got through: a store or gate
                # failure is retried next interval instead of losing the observation.
                last_observation_id = newest.id
                logger.info(
                    "Abduced %d candidate beliefs from observation %s",
                    len(beliefs),
                    newest.id,
                )
        except Exception:
            logger.warning("Abduction pass failed; retrying next interval", exc_info=True)
        await asyncio.sleep(ABDUCTION_INTERVAL_SECONDS)


async def _initialize_minion_service(cortex: CortexApp) -> None:
    """Initialize MinionService for MQTT-based minion communication."""
    from cortex.memory.fact_extractor import FactExtractor
    from cortex.minions.models import MinionConfig
    from cortex.minions.mqtt_client import MinionMQTTClient
    from cortex.minions.registry import InMemoryMinionRegistry
    from cortex.services.minion_service import MinionService

    logger.info("Initializing MinionService...")

    # Create minion config from settings
    # Note: In production, this would come from config or database
    settings = cortex.settings
    assert settings is not None, "Settings must be initialized before MinionService"
    minion_config = MinionConfig(
        minion_id=f"cortex-{settings.version}",
        minion_name="Cortex Server",
        device_type="server",
        broker_url=settings.mqtt.broker_url,
        username=settings.mqtt.username,
        password=settings.mqtt.password.get_secret_value() if settings.mqtt.password else None,
        topics=["minions/+/events"],  # Subscribe to all minion events
        qos=1,
        keepalive=settings.mqtt.keepalive,
    )

    # Create gateway and registry
    gateway = MinionMQTTClient(config=minion_config)
    registry = InMemoryMinionRegistry()

    # Create and configure service
    fact_extractor = FactExtractor(llm_client=cortex.llm_client)
    cortex.minion_service = MinionService(
        config=minion_config,
        gateway=gateway,
        registry=registry,
        event_bus=cortex.event_bus,
        fact_store=cortex.fact_store,
        fact_extractor=fact_extractor,
    )

    # Connect gateway
    await cortex.minion_service.connect()

    logger.info("MinionService initialized")


async def main() -> None:
    """Main entry point."""
    try:
        cortex = await initialize_app()

        # Keep running
        await asyncio.Event().wait()

    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        if 'cortex' in locals():
            await cortex.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
