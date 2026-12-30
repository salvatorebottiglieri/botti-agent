"""Observability models: Run and DebugEvent (#286/#288).

The observability module owns the ``runs`` and ``debug_events`` tables. It sits
in its own group beside ``trace``: debug events are clear-text structured process
records, while ``loop_events`` remains the separate opt-in pseudonymized trace
store and is never mixed with these models.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class RunKind(StrEnum):
    """The kind of work a run executes."""

    CHAT = "chat"
    GOAL = "goal"
    BACKGROUND = "background"


class RunStatus(StrEnum):
    """The run lifecycle states."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DebugEventType(StrEnum):
    """The structured process-event vocabulary of the debug seam."""

    RUN_STARTED = "run_started"
    THREAD_ROUTED = "thread_routed"
    CONTEXT_ASSEMBLED = "context_assembled"
    PROMPT = "prompt"
    MODEL_RESPONSE = "model_response"
    TOOL_START = "tool_start"
    TOOL_DONE = "tool_done"
    CONSENT_REQUESTED = "consent_requested"
    CONSENT_RESOLVED = "consent_resolved"
    THREAD_SUMMARY_UPDATED = "thread_summary_updated"
    ERROR = "error"
    RUN_FINISHED = "run_finished"


class Run(BaseModel):
    """One execution of a thread: a chat turn, a goal run or a background task."""

    id: UUID = Field(default_factory=uuid4)
    conversation_id: UUID
    thread_id: UUID
    kind: RunKind = RunKind.CHAT
    status: RunStatus = RunStatus.PENDING
    stop_reason: str | None = None
    goal_id: UUID | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    latency_ms: int | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DebugEvent(BaseModel):
    """One append-only structured debug event scoped to a run."""

    id: int
    run_id: UUID
    conversation_id: UUID
    thread_id: UUID
    seq: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class RetentionPolicy:
    """Configurable retention windows for the two deletable debug tiers."""

    hidden_transcript_retention_days: int = 30
    debug_event_retention_days: int = 7


@dataclass(frozen=True)
class RetentionReport:
    """Counts and cutoffs from one idempotent retention cleanup pass."""

    debug_events_deleted: int
    transcript_messages_deleted: int
    debug_cutoff: datetime
    transcript_cutoff: datetime


def retention_cutoffs(now: datetime, policy: RetentionPolicy) -> tuple[datetime, datetime]:
    """The ``(debug_cutoff, transcript_cutoff)`` for ``now`` and ``policy``."""
    return (
        now - timedelta(days=policy.debug_event_retention_days),
        now - timedelta(days=policy.hidden_transcript_retention_days),
    )
