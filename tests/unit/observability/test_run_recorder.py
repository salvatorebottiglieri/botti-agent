"""Observability module: run lifecycle, ordered debug events and fail-open (#286).

The seam is the published ``cortex.observability`` door: ``ObservabilityService``
over an in-memory ``RunRepository``/``DebugEventRepository`` pair. The tests pin
the run lifecycle, per-run event sequence, ids on every stored event, and the
fail-open recorder contract (a storage failure logs and never escapes).
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from cortex.observability import (
    DebugEventRepository,
    DebugEventType,
    ObservabilityService,
    PostgresRunRepository,
    Run,
    RunKind,
    RunRepository,
    RunStatus,
)
from tests.unit.observability.fakes import FailingRepository, InMemoryRunRepository

ROOT = Path(__file__).resolve().parents[3]


def test_observability_door_publishes_the_run_vocabulary_and_service():
    import cortex.observability as door

    expected = {
        "DebugEvent",
        "DebugEventRepository",
        "DebugEventType",
        "ObservabilityService",
        "PostgresRunRepository",
        "Run",
        "RunKind",
        "RunRepository",
        "RunStatus",
    }
    assert expected <= set(door.__all__)
    assert expected <= set(vars(door))
    assert issubclass(PostgresRunRepository, RunRepository)
    assert issubclass(PostgresRunRepository, DebugEventRepository)


def test_run_and_debug_event_vocabulary_matches_the_spec():
    assert [kind.value for kind in RunKind] == ["chat", "goal", "background"]
    assert [status.value for status in RunStatus] == [
        "pending",
        "running",
        "completed",
        "failed",
        "cancelled",
    ]
    assert {
        "run_started",
        "thread_routed",
        "context_assembled",
        "prompt",
        "model_response",
        "tool_start",
        "tool_done",
        "consent_requested",
        "consent_resolved",
        "thread_summary_updated",
        "error",
        "run_finished",
    } <= {kind.value for kind in DebugEventType}


@pytest.mark.asyncio
async def test_run_lifecycle_and_event_seq():
    """I9: start -> running -> completed with usage/latency; seq is 1, +1, unique."""
    repository = InMemoryRunRepository()
    service = ObservabilityService(repository=repository)
    conversation_id, thread_id = __import__("uuid").uuid4(), __import__("uuid").uuid4()

    run = await service.start_run(conversation_id, thread_id, "chat")

    assert isinstance(run, Run)
    assert run.conversation_id == conversation_id
    assert run.thread_id == thread_id
    assert run.kind == RunKind.CHAT
    assert run.status == RunStatus.RUNNING
    assert run.started_at is not None
    assert repository.runs[run.id].status == RunStatus.RUNNING

    await service.record(run.id, "thread_routed", {"reason": "deterministic_main"})
    await service.record(run.id, "context_assembled", {"blocks": []})
    await service.record(run.id, "run_finished", {"status": "completed"})

    events = await repository.list_debug_events(run.id)
    assert [event.seq for event in events] == [1, 2, 3]
    assert [event.event_type for event in events] == [
        "thread_routed",
        "context_assembled",
        "run_finished",
    ]
    assert [event.payload for event in events] == [
        {"reason": "deterministic_main"},
        {"blocks": []},
        {"status": "completed"},
    ]
    assert all(
        (event.run_id, event.conversation_id, event.thread_id)
        == (run.id, conversation_id, thread_id)
        for event in events
    )

    finished = await service.finish_run(
        run.id,
        status="completed",
        stop_reason="responded",
        usage={
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
        },
        latency_ms=42,
    )

    assert finished is not None
    assert finished.status == RunStatus.COMPLETED
    assert finished.stop_reason == "responded"
    assert finished.prompt_tokens == 11
    assert finished.completion_tokens == 7
    assert finished.total_tokens == 18
    assert finished.latency_ms == 42
    assert finished.ended_at is not None
    stored = await repository.get_run(run.id)
    assert stored is not None and stored.status == RunStatus.COMPLETED
    finished_events = await repository.list_debug_events(run.id)
    assert [event.event_type for event in finished_events] == [
        "thread_routed",
        "context_assembled",
        "run_finished",
    ]
    assert [event.seq for event in finished_events] == [1, 2, 3]

    # A second run starts its own seq at 1 and a fresh lifecycle.
    second = await service.start_run(conversation_id, thread_id, "goal", goal_id=thread_id)
    assert second.kind == RunKind.GOAL
    assert second.goal_id == thread_id
    await service.record(second.id, "run_started", {})
    second_events = await repository.list_debug_events(second.id)
    assert [event.seq for event in second_events] == [1]

    # Unknown runs do not invent rows.
    assert await service.finish_run(thread_id, status="completed") is None


@pytest.mark.asyncio
async def test_finish_run_failed_carries_error_and_stop_reason():
    repository = InMemoryRunRepository()
    service = ObservabilityService(repository)
    run = await service.start_run(
        __import__("uuid").uuid4(), __import__("uuid").uuid4(), "chat"
    )

    finished = await service.finish_run(
        run.id, status="failed", stop_reason="error", error="boom", latency_ms=3.9
    )

    assert finished is not None
    assert finished.status == RunStatus.FAILED
    assert finished.error == "boom"
    assert finished.latency_ms == 4  # rounded to whole milliseconds


@pytest.mark.asyncio
async def test_storage_failures_are_logged_and_never_escape(caplog):
    """Fail-open debug seam: a storage failure never alters the turn."""
    repository = FailingRepository()
    service = ObservabilityService(repository)
    conversation_id = __import__("uuid").uuid4()
    thread_id = __import__("uuid").uuid4()

    with caplog.at_level(logging.WARNING, logger="cortex.observability.service"):
        run = await service.start_run(conversation_id, thread_id, "chat")
        await service.record(run.id, "context_assembled", {"blocks": []})
        finished = await service.finish_run(run.id, status="completed")

    assert isinstance(run, Run)
    assert run.conversation_id == conversation_id
    assert run.thread_id == thread_id
    assert run.id is not None
    assert finished is None
    warnings = [record.message for record in caplog.records]
    assert any("observability" in message.lower() for message in warnings), warnings


@pytest.mark.asyncio
async def test_record_never_raises_when_event_insert_fails(caplog):
    repository = InMemoryRunRepository()
    repository.fail_insert_event = RuntimeError("debug storage down")
    service = ObservabilityService(repository)
    run = await service.start_run(
        __import__("uuid").uuid4(), __import__("uuid").uuid4(), "chat"
    )

    with caplog.at_level(logging.WARNING, logger="cortex.observability.service"):
        result = await service.record(run.id, "thread_routed", {"reason": "x"})

    assert result is None
    assert repository.events == []
    assert any("observability" in record.message.lower() for record in caplog.records)


def test_observability_never_touches_loop_events_or_trace():
    """I11: debug storage is separate from the pseudonymized loop_events trace."""
    package = ROOT / "src" / "cortex" / "observability"
    source = "\n".join(path.read_text(encoding="utf-8") for path in package.glob("*.py"))
    assert "INTO loop_events" not in source
    assert "FROM loop_events" not in source
    assert "from cortex.trace" not in source
    assert "import cortex.trace" not in source
    assert "TraceRecorder" not in source


@pytest.mark.asyncio
async def test_observability_package_imports_boundary_is_clean():
    """The published module never imports agentic, sessions or execution."""
    package = ROOT / "src" / "cortex" / "observability"
    source = "\n".join(path.read_text(encoding="utf-8") for path in package.glob("*.py"))
    for forbidden in ("cortex.agentic", "cortex.sessions", "cortex.execution"):
        assert forbidden not in source


@pytest.mark.asyncio
async def test_failed_event_insert_leaves_no_seq_gap():
    """I9: a dropped debug event does not consume a sequence number."""
    repository = InMemoryRunRepository()
    service = ObservabilityService(repository=repository)
    run = await service.start_run(
        __import__("uuid").uuid4(), __import__("uuid").uuid4(), "chat"
    )
    await service.record(run.id, "run_started", {})

    repository.fail_insert_event = RuntimeError("debug storage down")
    await service.record(run.id, "prompt", {"messages": []})
    repository.fail_insert_event = None
    await service.record(run.id, "model_response", {"decision": "respond"})

    events = await repository.list_debug_events(run.id)
    assert [event.event_type for event in events] == ["run_started", "model_response"]
    assert [event.seq for event in events] == [1, 2]


@pytest.mark.asyncio
async def test_finish_run_is_terminal_only_and_records_one_run_finished():
    repository = InMemoryRunRepository()
    service = ObservabilityService(repository=repository)
    run = await service.start_run(
        __import__("uuid").uuid4(), __import__("uuid").uuid4(), "chat"
    )

    assert await service.finish_run(run.id, status="running") is None
    assert await service.finish_run(run.id, status="pending") is None

    first = await service.finish_run(run.id, status="completed")
    second = await service.finish_run(run.id, status="completed")
    assert first is not None and second is not None
    events = await repository.list_debug_events(run.id)
    assert [event.event_type for event in events].count("run_finished") == 1
