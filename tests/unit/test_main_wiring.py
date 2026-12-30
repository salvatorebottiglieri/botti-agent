"""The composition root builds the attribution path (#172).

``initialize_app`` is exercised against fakes for everything that talks to the
outside world (pool, migrations, event bus, minion MQTT, the loop resume), so
the test pins the wiring, not the infrastructure.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from cortex.config.models import Settings

SETTINGS = Settings(llm={"api_key": "test-key"})

# Stands in for the real MinionService: the wiring under test is "whatever the
# init puts on the container reaches the state dict the API reads".
class FakeMinionService:
    async def disconnect(self) -> None:
        pass


MINION_SERVICE = FakeMinionService()


@asynccontextmanager
async def _wired(monkeypatch, settings: Settings):
    """``initialize_app`` with the drain loop held open, so it can be observed."""
    bus = MagicMock()
    bus.start = AsyncMock()
    bus.stop = AsyncMock()
    bus.subscribe = AsyncMock()
    bus.publish = AsyncMock()

    started = asyncio.Event()
    seen: list[object] = []

    async def hold_open(drain) -> None:
        seen.append(drain)
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("cortex.main._feedback_drain_loop", hold_open)

    patterns_started = asyncio.Event()
    patterns_seen: list[object] = []

    async def hold_patterns(detector, fact_repository) -> None:
        patterns_seen.append((detector, fact_repository))
        patterns_started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("cortex.main._pattern_scan_loop", hold_patterns)

    abductions_seen: list[tuple[object, ...]] = []

    async def hold_abductions(abducer, fact_repository, context_inference=None) -> None:
        abductions_seen.append((abducer, fact_repository, context_inference))
        await asyncio.Event().wait()

    monkeypatch.setattr("cortex.main._abduction_loop", hold_abductions)

    async def fake_minion_init(cortex) -> None:
        cortex.minion_service = MINION_SERVICE

    monkeypatch.setattr("cortex.main._initialize_minion_service", fake_minion_init)

    with (
        patch("cortex.main.get_settings", return_value=settings),
        patch("cortex.db.pool.create_pool", AsyncMock(return_value=MagicMock())),
        patch("cortex.db.migrations.runner.run_migrations", AsyncMock()),
        patch("cortex.events.bus.EventBus", return_value=bus),
        patch("cortex.execution.module.ExecutionModule.resume_in_flight", AsyncMock()),
    ):
        from cortex.main import initialize_app

        cortex = await initialize_app()

    try:
        yield cortex, started, seen, patterns_seen, abductions_seen
    finally:
        await cortex.shutdown()


@pytest.fixture
async def wired_app(monkeypatch):
    async with _wired(monkeypatch, SETTINGS) as wired:
        yield wired


@pytest.fixture
async def access_wired_app(monkeypatch, tmp_path):
    """The same composition root with ``ACCESS_ENABLED=true`` and a token file."""
    token_file = tmp_path / "install-token"
    token_file.write_text("a" * 64, encoding="utf-8")
    settings = Settings(
        llm={"api_key": "test-key"},
        access={"enabled": True, "token_file": str(token_file)},
    )
    async with _wired(monkeypatch, settings) as wired:
        yield wired



async def test_the_root_builds_the_run_the_queue_and_the_drain(wired_app):
    from cortex.llm.wrapper import CircuitBreakerLLMClient
    from cortex.rules.attribution import AttributionRun
    from cortex.rules.conflicts import ConflictCheck
    from cortex.rules.feedback import FeedbackClassifier
    from cortex.rules.queue import FeedbackDrain, PostgresFeedbackQueue
    from cortex.rules.splits import SplitProposer

    cortex, *_ = wired_app

    drain = cortex.feedback_drain
    assert isinstance(drain, FeedbackDrain)
    assert isinstance(drain._queue, PostgresFeedbackQueue)
    run = drain._run
    assert isinstance(run, AttributionRun)
    assert run._service is cortex.rule_service
    assert isinstance(run._classifier, FeedbackClassifier)
    assert isinstance(run._conflicts, ConflictCheck)
    assert isinstance(run._splits, SplitProposer)
    # The classifier rides its own per-module circuit, so a classifier outage
    # leaves the rest of Cortex alone.
    client = run._classifier._llm_client
    assert isinstance(client, CircuitBreakerLLMClient)
    assert client._module == "rules"


async def test_the_state_dict_exposes_the_two_new_dependencies(wired_app):
    from cortex.api.dependencies import get_app_state

    cortex, *_ = wired_app

    state = get_app_state()
    assert state["rule_service"] is cortex.rule_service
    assert state["feedback_queue"] is cortex.feedback_drain._queue


async def test_the_state_dict_exposes_the_thread_repository(wired_app):
    """#285: the conversation read route resolves its repository from app state."""
    from cortex.api.dependencies import get_app_state
    from cortex.sessions import PostgresThreadRepository

    cortex, *_ = wired_app

    state = get_app_state()
    assert isinstance(cortex.thread_repository, PostgresThreadRepository)
    assert state["thread_repository"] is cortex.thread_repository


async def test_the_state_dict_exposes_the_admin_status_subsystems(wired_app):
    """#245: the status collectors read these objects from the API state dict."""
    from cortex.api.dependencies import get_app_state

    cortex, *_ = wired_app
    state = get_app_state()

    assert state["tool_executor_service"] is cortex.tool_executor_service
    assert state["rule_llm_client"] is cortex.rule_llm_client
    assert state["trace_recorder"] is cortex.trace_recorder
    assert state["evidence_store"] is cortex.evidence_store
    assert state["pattern_detector"] is cortex.pattern_detector
    assert state["abduction"] is cortex.abduction
    assert state["context_inference"] is cortex.context_inference
    assert state["background_tasks"] == {
        "evidence_sweep": cortex.evidence_sweep_task,
        "feedback_drain": cortex.feedback_drain_task,
        "pattern_scan": cortex.pattern_scan_task,
        "abduction": cortex.abduction_task,
    }
    assert all(task is not None for task in state["background_tasks"].values())


async def test_the_state_carries_the_minion_service_the_root_initialized(wired_app):
    """The init runs after the state dict exists: the service must still reach it."""
    from cortex.api.dependencies import get_app_state

    cortex, *_ = wired_app

    assert cortex.minion_service is MINION_SERVICE
    assert get_app_state()["minion_service"] is MINION_SERVICE


async def test_the_drain_loop_is_started_with_the_drain(wired_app):
    cortex, started, seen, *_ = wired_app

    await asyncio.wait_for(started.wait(), timeout=1)

    assert seen == [cortex.feedback_drain]
    assert cortex.feedback_drain_task is not None
    assert not cortex.feedback_drain_task.done()


async def test_the_drain_loop_logs_and_survives_a_failed_drain(caplog):
    from cortex.main import _feedback_drain_loop

    drain = MagicMock()
    drain.drain = AsyncMock(side_effect=RuntimeError("provider down"))

    with patch("cortex.main.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)):
        with caplog.at_level("WARNING", logger="cortex.main"):
            with pytest.raises(asyncio.CancelledError):
                await _feedback_drain_loop(drain)

    drain.drain.assert_awaited_once()
    assert any("Feedback drain failed" in record.message for record in caplog.records)


async def test_the_root_builds_the_pattern_detector_and_starts_its_scan(wired_app):
    """#122: the catalogue reaches production through the root, with the bus."""
    from cortex.events.emitter import EventEmitter
    from cortex.learning.patterns import PatternDetector, builtin_catalogue

    cortex, *_, patterns_seen, _ = wired_app

    detector = cortex.pattern_detector
    assert isinstance(detector, PatternDetector)
    rules = detector._rules
    assert [rule.name for rule in rules] == [rule.name for rule in builtin_catalogue()]
    emitter = detector._emitter
    assert isinstance(emitter, EventEmitter)
    assert emitter._bus is cortex.event_bus
    assert emitter._source_module == "learning"
    assert [seen[0] for seen in patterns_seen] == [detector]
    assert cortex.pattern_scan_task is not None
    assert not cortex.pattern_scan_task.done()


async def test_the_pattern_scan_reads_each_projected_fact_type():
    """Per type, so a high-volume fact type cannot crowd the payments out."""
    from cortex.learning import PROJECTED_FACT_TYPES
    from cortex.main import _pattern_scan_loop

    repository = MagicMock()
    repository.get_by_type = AsyncMock(return_value=[])
    repository.get_recent = AsyncMock(return_value=[])
    detector = MagicMock()
    detector.scan_and_emit = AsyncMock(return_value=[])

    with patch("cortex.main.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)):
        with pytest.raises(asyncio.CancelledError):
            await _pattern_scan_loop(detector, repository)

    assert [call.args[0] for call in repository.get_by_type.await_args_list] == list(
        PROJECTED_FACT_TYPES
    )
    detector.scan_and_emit.assert_awaited_once_with([])


async def test_the_root_builds_the_abducer_and_starts_its_loop(wired_app):
    """#221: the stage runs — the service reaches the container and the loop."""
    from cortex.events.emitter import EventEmitter
    from cortex.validation import AbductionGate, AbductionService

    cortex, *_, abductions_seen = wired_app

    abducer = cortex.abduction
    assert isinstance(abducer, AbductionService)
    assert isinstance(abducer._gate, AbductionGate)
    assert abducer._fact_store is cortex.fact_store
    emitter = abducer._emitter
    assert isinstance(emitter, EventEmitter)
    assert emitter._bus is cortex.event_bus
    assert emitter._source_module == "validation"
    (seen,) = abductions_seen
    assert seen == (abducer, abducer._fact_repository, cortex.context_inference)
    assert cortex.abduction_task is not None
    assert not cortex.abduction_task.done()


class FakeAbductionRepository:
    """A fact base with one observation per evidence type; the reads are recorded."""

    def __init__(self, *facts) -> None:
        self.facts = list(facts)
        self.types_read: list[object] = []
        self.recent_limits: list[int] = []

    async def get_by_type(self, fact_type, *, limit=50, active_only=True):
        self.types_read.append(fact_type)
        return [fact for fact in self.facts if fact.type == fact_type][:limit]

    async def get_recent(self, *, limit=20):
        self.recent_limits.append(limit)
        return list(self.facts)[:limit]


def _evidence_times() -> tuple[object, object, object]:
    """The three observations, oldest first, so ``newest`` is unambiguous."""
    from datetime import UTC, datetime, timedelta

    from cortex.memory.models import Fact, FactType

    now = datetime.now(UTC)
    return (
        Fact(
            type=FactType.ACTIVITY,
            symbolic_repr="activity.working",
            natural_lang_repr="The user is working",
            created_at=now - timedelta(minutes=20),
        ),
        Fact(
            type=FactType.LOCATION,
            symbolic_repr="location.home",
            natural_lang_repr="The user is at home",
            created_at=now - timedelta(minutes=10),
        ),
        Fact(
            type=FactType.CALENDAR,
            symbolic_repr="calendar.standup",
            natural_lang_repr="The user has a standup",
            created_at=now,
        ),
    )


async def test_the_abduction_loop_reads_the_three_evidence_types():
    """The observation is the newest of LOCATION, ACTIVITY and CALENDAR."""
    from cortex.main import _abduction_loop
    from cortex.memory.models import FactType
    from cortex.validation import MAX_CONTEXT_FACTS

    oldest, middle, newest = _evidence_times()
    repository = FakeAbductionRepository(oldest, middle, newest)
    abducer = MagicMock()
    abducer.abduce = AsyncMock(return_value=[])
    inference = MagicMock()
    inference.infer = AsyncMock(return_value=None)

    with patch("cortex.main.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)):
        with pytest.raises(asyncio.CancelledError):
            await _abduction_loop(abducer, repository, inference)

    assert repository.types_read == [FactType.LOCATION, FactType.ACTIVITY, FactType.CALENDAR]
    abducer.abduce.assert_awaited_once()
    assert abducer.abduce.await_args.args[0] is newest
    assert abducer.abduce.await_args.kwargs["background"] == [oldest, middle, newest]
    assert repository.recent_limits == [MAX_CONTEXT_FACTS]


async def test_two_passes_over_one_observation_abduce_once():
    """A pass with no new observation makes no LLM call: the second pass skips."""
    from cortex.main import _abduction_loop

    oldest, middle, newest = _evidence_times()
    repository = FakeAbductionRepository(oldest, middle, newest)
    abducer = MagicMock()
    abducer.abduce = AsyncMock(return_value=[])
    inference = MagicMock()
    inference.infer = AsyncMock(return_value=None)

    sleeps = AsyncMock(side_effect=[None, asyncio.CancelledError])
    with patch("cortex.main.asyncio.sleep", sleeps):
        with pytest.raises(asyncio.CancelledError):
            await _abduction_loop(abducer, repository, inference)

    # Six reads is two passes; the second one saw the observation it had handled.
    assert len(repository.types_read) == 6
    abducer.abduce.assert_awaited_once()
    assert abducer.abduce.await_args.args[0] is newest


async def test_a_posterior_failure_still_abduces_without_one(caplog):
    """A dead network costs the prompt line, not the pass."""
    from cortex.main import _abduction_loop

    oldest, middle, newest = _evidence_times()
    repository = FakeAbductionRepository(oldest, middle, newest)
    abducer = MagicMock()
    abducer.abduce = AsyncMock(return_value=[])
    inference = MagicMock()
    inference.infer = AsyncMock(side_effect=RuntimeError("cpt store down"))

    with patch("cortex.main.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)):
        with caplog.at_level("WARNING", logger="cortex.main"):
            with pytest.raises(asyncio.CancelledError):
                await _abduction_loop(abducer, repository, inference)

    abducer.abduce.assert_awaited_once()
    assert abducer.abduce.await_args.args[0] is newest
    assert abducer.abduce.await_args.kwargs["posterior"] is None
    assert any("posterior" in record.message for record in caplog.records)


async def test_the_abduction_loop_logs_and_survives_a_failed_pass(caplog):
    """A failed pass is one pass; the next interval retries the same observation."""
    from cortex.main import _abduction_loop

    oldest, middle, newest = _evidence_times()
    repository = FakeAbductionRepository(oldest, middle, newest)
    abducer = MagicMock()
    abducer.abduce = AsyncMock(side_effect=RuntimeError("provider down"))

    sleeps = AsyncMock(side_effect=[None, asyncio.CancelledError])
    with patch("cortex.main.asyncio.sleep", sleeps):
        with caplog.at_level("WARNING", logger="cortex.main"):
            with pytest.raises(asyncio.CancelledError):
                await _abduction_loop(abducer, repository)

    # Attempted again on the next interval: the observation was not "handled".
    assert abducer.abduce.await_count == 2
    assert len(repository.types_read) == 6
    assert any("Abduction pass failed" in record.message for record in caplog.records)


async def test_the_pattern_scan_logs_and_survives_a_failed_read(caplog):
    from cortex.main import _pattern_scan_loop

    repository = MagicMock()
    repository.get_by_type = AsyncMock(side_effect=RuntimeError("db down"))
    detector = MagicMock()
    detector.scan_and_emit = AsyncMock()

    with patch("cortex.main.asyncio.sleep", AsyncMock(side_effect=asyncio.CancelledError)):
        with caplog.at_level("WARNING", logger="cortex.main"):
            with pytest.raises(asyncio.CancelledError):
                await _pattern_scan_loop(detector, repository)

    detector.scan_and_emit.assert_not_awaited()
    assert any("Pattern scan failed" in record.message for record in caplog.records)


async def test_the_rule_service_publishes_through_the_bus(wired_app):
    """#173: the promotion edge exists only if the service can publish at all."""
    from cortex.events.emitter import EventEmitter

    cortex, *_ = wired_app

    emitter = cortex.rule_service._emitter
    assert isinstance(emitter, EventEmitter)
    assert emitter._bus is cortex.event_bus
    assert emitter._source_module == "rules"


async def test_the_loop_reads_the_notices_the_root_built(wired_app):
    """One buffer: the object the loop drains is the object the bus feeds."""
    from cortex.agentic.notices import PromotionNotices

    cortex, *_ = wired_app

    assert isinstance(cortex.promotion_notices, PromotionNotices)
    assert cortex.execution_module._agent_loop._notices is cortex.promotion_notices


async def test_the_notices_handler_is_subscribed_to_rule_promoted(wired_app):
    from cortex.events.types import EventTypes

    cortex, *_ = wired_app

    subscriptions = {
        call.args[0]: call.args[1] for call in cortex.event_bus.subscribe.await_args_list
    }
    handler = subscriptions[EventTypes.RULE_PROMOTED]
    assert handler.__self__ is cortex.promotion_notices


async def test_the_root_guards_tools_before_the_reasoner_sees_them(wired_app):
    """#123: building the guard is not enough — the loop's builder must own it."""
    from cortex.tools import ConstraintGuard

    cortex, *_ = wired_app

    loop = cortex.execution_module._agent_loop
    assert isinstance(loop._context_builder._constraint_guard, ConstraintGuard)


class FakeServer:
    """Stands in for uvicorn's server: ``serve`` returns without binding a socket."""

    def __init__(self, config) -> None:
        pass

    async def serve(self) -> None:
        pass


@pytest.fixture
def entry_point(monkeypatch):
    """``cortex.__main__`` with the app and uvicorn's server replaced by fakes."""
    from cortex import __main__ as entrypoint
    from cortex.main import CortexApp

    cortex = CortexApp(app=MagicMock(), settings=SETTINGS)
    shutdown = AsyncMock()
    monkeypatch.setattr(cortex, "shutdown", shutdown)

    async def fake_initialize_app() -> CortexApp:
        return cortex

    # ``__main__`` binds the name at import time, so patch it there, not on
    # ``cortex.main``.
    monkeypatch.setattr(entrypoint, "initialize_app", fake_initialize_app)

    return entrypoint, shutdown


async def test_the_entry_point_shuts_the_app_down_when_serve_returns(entry_point, monkeypatch):
    """#188: ``python -m cortex`` must release what ``initialize_app`` acquired."""
    module, shutdown = entry_point
    monkeypatch.setattr("uvicorn.Server", FakeServer)

    await module.run()

    shutdown.assert_awaited_once()


async def test_the_entry_point_shuts_the_app_down_when_serve_fails(entry_point, monkeypatch):
    """A serve failure must still release the pool, the bus and the minion link."""
    module, shutdown = entry_point

    class FailingServer(FakeServer):
        async def serve(self) -> None:
            raise RuntimeError("address already in use")

    exit_code = MagicMock()

    monkeypatch.setattr("uvicorn.Server", FailingServer)
    # ``run`` exits the process on failure; the test only observes the code.
    monkeypatch.setattr("sys.exit", exit_code)

    await module.run()

    shutdown.assert_awaited_once()
    exit_code.assert_called_once_with(1)


FIVE_TOOLS = ("file_read", "file_write", "grep", "shell", "ask_user")


async def test_agent_loop_gets_the_consent_gate_when_access_is_enabled(access_wired_app):
    """N-12: the sidecar executor is the loop's consent gate in production."""
    from cortex.tools import SidecarToolExecutor

    cortex, *_ = access_wired_app
    loop = cortex.execution_module._agent_loop

    assert isinstance(cortex.base_executor, SidecarToolExecutor)
    assert loop._consent_gate is cortex.base_executor


async def test_access_off_wires_no_consent_gate(wired_app):
    cortex, *_ = wired_app
    loop = cortex.execution_module._agent_loop

    assert loop._consent_gate is None


async def test_the_state_dict_exposes_the_notification_publisher(access_wired_app):
    from cortex.api.dependencies import get_app_state
    from cortex.notifications import (
        NotificationPublisher,
        PostgresPushSubscriptionRepository,
    )

    cortex, *_ = access_wired_app
    state = get_app_state()

    assert isinstance(cortex.push_subscriptions, PostgresPushSubscriptionRepository)
    assert isinstance(cortex.notification_publisher, NotificationPublisher)
    assert state["push_subscriptions"] is cortex.push_subscriptions
    assert state["notification_publisher"] is cortex.notification_publisher
    assert state["consent_gate"] is cortex.base_executor


async def test_subscribe_services_registers_the_notification_publisher(access_wired_app):
    cortex, *_ = access_wired_app
    subscriptions = {
        str(call.args[0]): call.args[1]
        for call in cortex.event_bus.subscribe.await_args_list
    }

    assert "consent.requested" in subscriptions, sorted(subscriptions)
    for event_type in ("goal.completed", "goal.failed", "consent.requested"):
        assert subscriptions[event_type].__self__ is cortex.notification_publisher


async def test_shutdown_closes_the_notification_publisher():
    from cortex.main import CortexApp

    class FakePublisher:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    publisher = FakePublisher()
    cortex = CortexApp(notification_publisher=publisher)

    await cortex.shutdown()

    assert publisher.closed is True


async def test_access_off_keeps_todays_local_executor(wired_app):
    """``ACCESS_ENABLED=false`` (the default) leaves the composition root as it was."""
    from cortex.tools import DefaultToolExecutor

    cortex, *_ = wired_app

    assert isinstance(cortex.base_executor, DefaultToolExecutor)


async def test_access_on_wires_the_sidecar_over_the_local_executor(access_wired_app):
    """``ACCESS_ENABLED=true`` swaps the executor and keeps everything else."""
    from cortex.tools import DefaultToolExecutor, SidecarToolExecutor

    cortex, *_ = access_wired_app
    executor = cortex.base_executor

    assert isinstance(executor, SidecarToolExecutor)
    # It wraps the executor that ran before, so `ask_user` still reaches it.
    assert isinstance(executor.local_executor, DefaultToolExecutor)


@pytest.mark.parametrize("access_enabled", [False, True], ids=["local", "sidecar"])
async def test_host_access_keeps_the_five_tool_definitions(
    monkeypatch, tmp_path, access_enabled
):
    """L8: the swap lives below the executor seam, so the reasoner sees the same five."""
    from cortex.tools import get_meta_tools

    token_file = tmp_path / "install-token"
    token_file.write_text("b" * 64, encoding="utf-8")
    settings = Settings(
        llm={"api_key": "test-key"},
        tools={"allow": list(FIVE_TOOLS)},
        access={"enabled": access_enabled, "token_file": str(token_file)},
    )

    async with _wired(monkeypatch, settings) as (cortex, *_):
        definitions = (
            cortex.execution_module._agent_loop._context_builder._satisfiable_tools(uuid4())
        )

    assert {definition.name for definition in definitions} == set(FIVE_TOOLS)
    assert {definition.name: definition.input_schema for definition in definitions} == {
        tool.name: tool.input_schema for tool in get_meta_tools(settings.safety)
    }


async def test_the_state_dict_exposes_observability_and_wires_sessionless_seams(wired_app):
    """#286: observability, thread routing and bounded context reach the modules."""
    from cortex.api.dependencies import get_app_state
    from cortex.observability import ObservabilityService, PostgresRunRepository

    cortex, *_ = wired_app
    state = get_app_state()

    assert isinstance(cortex.observability_service, ObservabilityService)
    assert isinstance(cortex.run_repository, PostgresRunRepository)
    assert state["observability_service"] is cortex.observability_service
    assert state["observability"] is cortex.observability_service
    assert state["run_repository"] is cortex.run_repository

    execution = cortex.execution_module
    assert execution._observability is cortex.observability_service
    assert execution._thread_repository is cortex.thread_repository
    assert execution._thread_router is not None

    agent_loop = execution._agent_loop
    context_builder = agent_loop._context_builder
    assert context_builder._thread_repository is cortex.thread_repository
