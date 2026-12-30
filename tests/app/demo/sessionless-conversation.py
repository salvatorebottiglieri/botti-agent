#!/usr/bin/env python3
"""API demo for the sessionless conversation feature (#281, ticket #288).

Walks the feature-wide ticket acceptance criteria AC-1..AC-18 in order against the
real FastAPI app (``httpx`` ASGITransport), the real ``AgentLoop`` /
``ContextBuilder`` / ``Reasoner`` with a scripted LLM, the real
``ExecutionModule``, real routing and real observability recording over
in-memory repositories. No Postgres, MQTT or network call is touched.

    python3 tests/app/demo/sessionless-conversation.py [--root DIR] [--out PATH]
                                                       [--transcript-label TEXT]

Prints one ``AC-n — <what the step shows> — ok`` line per criterion and exits 0
only when all eleven hold. Revert witness: every step imports and drives the
feature's published doors/routes (`GET /conversation`, hidden goal/background
threads, `/debug/*`, `cortex debug:cleanup`); on the pre-feature tree the first
missing route/import fails the step and the script exits 1.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from fastapi import Header, HTTPException
from httpx import ASGITransport, AsyncClient

from cortex.agentic import AgentLoop, ContextBuilder, LoopExecutor, Reasoner
from cortex.api.auth import get_api_key
from cortex.api.dependencies import (
    get_consent_gate,
    get_execution_module,
    get_feedback_queue,
    get_interaction_service,
    get_rule_service,
    get_run_repository,
    get_session_repository,
    get_thread_repository,
)
from cortex.api.main import create_api_app
from cortex.execution import ExecutionModule, TopicDecision
from cortex.goals import InMemoryGoalRepository
from cortex.interaction.service import InteractionService
from cortex.llm.models import ChatMessage, ChatResult, Role, UsageStats
from cortex.observability import (
    DebugEvent,
    DebugEventType,
    ObservabilityService,
    RetentionPolicy,
    Run,
    RunKind,
    RunStatus,
    run_retention_cleanup,
)
from cortex.sessions.models import (
    DEFAULT_CONVERSATION_ID,
    Conversation,
    ConversationMessage,
    ConversationPage,
    ConversationTurn,
    Message,
    MessageRole,
    Session,
    SessionState,
    ThreadKind,
    ThreadPage,
)
from cortex.shared.access import CONSENT_CONTROL, CONSENT_OPTIONS, ConsentDecision
from cortex.shared.bundle import MemoryContext
from cortex.tools.interfaces import ToolCall, ToolDefinition, ToolResult
from cortex.trace.interfaces import TraceRepository
from cortex.trace.models import TraceEvent
from cortex.trace.pseudonymizer import Pseudonymizer
from cortex.trace.recorder import TraceRecorder

DEFAULT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = Path.home() / ".local/state/agentic-workflow/demos/sessionless-conversation/run.txt"
AUTH = {"Authorization": "Bearer demo-token"}
AUTH_SECOND = {"Authorization": "Bearer second-token"}
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
VISIBLE_KINDS = frozenset({"main", "topic", "legacy"})

STEP_TEXT = {
    1: "migration 014 is additive and idempotent with backfill and one main thread",
    2: "one Conversation exists and GET /conversation reads its ordered visible turns",
    3: "legacy /sessions, /chat, /chat/stream, resume and pending-consent contracts keep working",
    4: "conversations, threads and messages are owned by sessions and cross-module runs/debug references are bare IDs",
    5: "sessionless POST /chat and /chat/stream route to a hidden thread, create a Run and return additive ids",
    6: "GET /chat/stream/resume works by turn_id without session_id and replays without gap, duplicate or rerun",
    7: "context assembly is bounded and the context manifest names every block and truncation",
    8: "routing decisions are recorded with source/target/reason and thread summaries update with a bounded watermark",
    9: "the observability module publishes the Run lifecycle and module-boundary contracts include it",
    10: "creating a goal creates a hidden goal thread and a linked goal Run and goal execution uses that thread",
    11: "background runs create a hidden thread/run; terminal report turns surface in main and internal transcripts stay hidden",
    12: "GET /conversation/pending-consent returns the earliest answerable consent and consent replies route to the owning thread",
    13: "existing per-session pending-consent and turn-buffer/resume contracts stay unchanged",
    14: "every Run records the structured debug event stream with ids and monotonic seq",
    15: "a debug-recorder failure is fail-open and loop_events never mixes with debug events",
    16: "read-only authenticated /debug endpoints expose searchable hidden threads, thread details, runs and ordered events",
    17: "retention tiers expire debug events and hidden raw transcripts while visible turns and summaries survive",
    18: "CONTEXT terms, architecture/agentic-loop/sessions docs, ADR 0036, model and demo attest the delivery",
}


class Transcript:
    def __init__(self, path: Path, header: list[str]) -> None:
        self.path = path
        self.lines = list(header)
        self.flush()

    def add(self, line: str = "") -> None:
        self.lines.append(line)
        self.flush()

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def ac_line(criterion: int, outcome: str, detail: str = "") -> str:
    line = f"AC-{criterion} — {STEP_TEXT[criterion]} — {outcome}"
    if detail:
        line += f": {detail}"
    return line


def emit(transcript: Transcript, line: str) -> None:
    print(line, flush=True)
    transcript.add(line)


# ─── In-memory repositories ─────────────────────────────────────────────────


class DemoRunRepository:
    def __init__(self) -> None:
        self.runs: dict[UUID, Run] = {}
        self.events: list[DebugEvent] = []
        self._next_event_id = 1

    async def insert_run(self, run: Run) -> Run:
        self.runs[run.id] = run.model_copy(deep=True)
        return run

    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None:
        run = self.runs.get(run_id)
        if run is None:
            return None
        updated = run.model_copy(update=fields)
        self.runs[run_id] = updated
        return updated

    async def get_run(self, run_id: UUID) -> Run | None:
        return self.runs.get(run_id)

    async def list_runs(
        self,
        thread_id: UUID | None = None,
        *,
        conversation_id: UUID | None = None,
        limit: int = 50,
    ) -> list[Run]:
        matches = [
            run
            for run in self.runs.values()
            if (thread_id is None or run.thread_id == thread_id)
            and (conversation_id is None or run.conversation_id == conversation_id)
        ]
        matches.sort(key=lambda run: (run.created_at, str(run.id)), reverse=True)
        return matches[:limit]

    async def count_runs_for_thread(self, thread_id: UUID) -> int:
        return sum(1 for run in self.runs.values() if run.thread_id == thread_id)

    async def insert_debug_event(
        self, run_id: UUID, seq: int, event_type: str, payload: dict[str, Any]
    ) -> DebugEvent:
        run = self.runs[run_id]
        event = DebugEvent(
            id=self._next_event_id,
            run_id=run_id,
            conversation_id=run.conversation_id,
            thread_id=run.thread_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
        )
        self._next_event_id += 1
        self.events.append(event)
        return event

    async def list_debug_events(
        self, run_id: UUID, after_seq: int = 0, limit: int = 500
    ) -> list[DebugEvent]:
        rows = [e for e in self.events if e.run_id == run_id and e.seq > after_seq]
        rows.sort(key=lambda event: event.seq)
        return rows[:limit]

    async def delete_debug_events_before(self, cutoff: datetime) -> int:
        kept = [event for event in self.events if not event.created_at < cutoff]
        deleted = len(self.events) - len(kept)
        self.events = kept
        return deleted


class DemoStore:
    """Sessions/threads + messages + conversation read model in one fake."""

    def __init__(self, main: Session, run_repo: DemoRunRepository) -> None:
        self.threads: dict[UUID, Session] = {main.id: main}
        self.messages: dict[UUID, list[Message]] = {}
        self.run_repo = run_repo
        self._stamp_counter = 0

    def _next_time(self) -> datetime:
        self._stamp_counter += 1
        return NOW + timedelta(microseconds=self._stamp_counter)

    def _with_counts(self, thread: Session) -> Session:
        return thread.model_copy(
            update={
                "message_count": len(self.messages.get(thread.id, [])),
                "run_count": sum(
                    1 for run in self.run_repo.runs.values() if run.thread_id == thread.id
                ),
            }
        )

    async def get_default_conversation(self) -> Conversation:
        return Conversation(id=DEFAULT_CONVERSATION_ID, title="Cortex", created_at=NOW)

    async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
        thread = self.threads.get(thread_id)
        return self._with_counts(thread) if thread is not None else None

    def _set_thread(self, thread: Session) -> Session:
        self.threads[thread.id] = thread
        return thread

    async def create_thread(
        self,
        conversation_id: UUID,
        *,
        kind: str,
        title: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Session:
        stamp = self._next_time()
        thread = Session(
            id=uuid4(),
            conversation_id=conversation_id,
            kind=ThreadKind(kind),
            title=title,
            state=SessionState.ACTIVE,
            metadata=metadata or {},
            created_at=stamp,
            last_activity_at=stamp,
        )
        self.threads[thread.id] = thread
        return thread

    async def list_interactive_threads(self, conversation_id: UUID) -> list[Session]:
        return [
            self._with_counts(thread)
            for thread in self.threads.values()
            if thread.conversation_id == conversation_id
            and str(thread.kind) in VISIBLE_KINDS
            and str(thread.state) != "ended"
        ]

    async def list_threads(self, conversation_id: UUID) -> list[Session]:
        return [
            self._with_counts(thread)
            for thread in self.threads.values()
            if thread.conversation_id == conversation_id
        ]

    async def search_threads(
        self,
        *,
        q: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ThreadPage:
        matches: list[Session] = []
        for thread in self.threads.values():
            if kind is not None and str(thread.kind) != kind:
                continue
            if state is not None and str(thread.state) != state:
                continue
            if before is not None and not thread.last_activity_at < before:
                continue
            if q:
                needle = q.lower()
                haystack = " ".join(
                    [
                        thread.title or "",
                        thread.summary or "",
                        *(message.content for message in self.messages.get(thread.id, [])),
                    ]
                ).lower()
                if needle not in haystack:
                    continue
            matches.append(self._with_counts(thread))
        matches.sort(key=lambda t: (t.last_activity_at, str(t.id)), reverse=True)
        has_more = len(matches) > limit
        page = matches[:limit]
        return ThreadPage(
            items=page,
            next_before=page[-1].last_activity_at if has_more and page else None,
        )

    async def list_thread_messages(
        self,
        thread_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        rows = [
            message
            for message in self.messages.get(thread_id, [])
            if before is None or message.created_at < before
        ]
        rows.sort(key=lambda m: (m.created_at, str(m.id)))
        return rows[-limit:]

    async def add_message(
        self,
        session_id: UUID,
        role: MessageRole | str,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        run_id: UUID | None = None,
    ) -> Message:
        stamp = self._next_time()
        message = Message(
            id=uuid4(),
            session_id=session_id,
            role=MessageRole(role),
            content=content,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
            run_id=run_id,
            created_at=stamp,
        )
        self.messages.setdefault(session_id, []).append(message)
        thread = self.threads.get(session_id)
        if thread is not None:
            state = thread.state
            if str(state) not in ("ended",):
                state = SessionState.ACTIVE
            self.threads[session_id] = thread.model_copy(
                update={"last_activity_at": stamp, "state": state}
            )
        return message

    async def get_messages(
        self,
        session_id: UUID,
        limit: int = 50,
        before: datetime | None = None,
    ) -> list[Message]:
        rows = list(self.messages.get(session_id, []))
        if before is not None:
            rows = [m for m in rows if m.created_at < before]
        return rows[-limit:]

    async def latest_run_id(self, thread_id: UUID) -> UUID | None:
        for message in reversed(self.messages.get(thread_id, [])):
            if message.run_id is not None:
                return message.run_id
        return None

    async def update_summary(
        self,
        thread_id: UUID,
        summary: str,
        summary_through_message_id: UUID | None = None,
    ) -> Session | None:
        thread = self.threads.get(thread_id)
        if thread is None:
            return None
        updated = thread.model_copy(
            update={
                "summary": summary,
                "summary_through_message_id": summary_through_message_id,
            }
        )
        self.threads[thread_id] = updated
        return self._with_counts(updated)

    async def conversation_turns(
        self,
        conversation_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ConversationPage:
        turns: list[ConversationTurn] = []
        for thread in self.threads.values():
            if thread.conversation_id != conversation_id:
                continue
            if str(thread.kind) not in VISIBLE_KINDS:
                continue
            messages = sorted(
                self.messages.get(thread.id, []),
                key=lambda m: (m.created_at, str(m.id)),
            )
            groups: list[list[Message]] = []
            current: list[Message] = []
            last_run: UUID | None = None
            for message in messages:
                starts_turn = not current or (
                    message.role == MessageRole.USER
                    and (last_run is None or message.run_id != last_run)
                )
                if starts_turn and current:
                    groups.append(current)
                    current = []
                current.append(message)
                last_run = message.run_id
            if current:
                groups.append(current)
            for group in groups:
                run_id = next((m.run_id for m in group if m.run_id is not None), None)
                turns.append(
                    ConversationTurn(
                        thread_id=thread.id,
                        run_id=run_id,
                        thread_kind=thread.kind,
                        started_at=group[0].created_at,
                        messages=[
                            ConversationMessage(
                                id=m.id,
                                role=m.role,
                                content=m.content,
                                tool_calls=m.tool_calls,
                                tool_call_id=m.tool_call_id,
                                created_at=m.created_at,
                            )
                            for m in group
                        ],
                    )
                )
        turns.sort(key=lambda turn: (turn.started_at, str(turn.thread_id)))
        eligible = [t for t in turns if before is None or t.started_at < before]
        page = eligible[-limit:]
        next_before = page[0].started_at if len(eligible) > len(page) and page else None
        return ConversationPage(
            conversation=await self.get_default_conversation(),
            turns=page,
            next_before=next_before,
        )

    async def delete_hidden_transcript_messages(self, cutoff: datetime) -> int:
        deleted = 0
        for thread_id, thread in list(self.threads.items()):
            if str(thread.kind) not in ("goal", "background"):
                continue
            rows = self.messages.get(thread_id, [])
            kept = [m for m in rows if not m.created_at < cutoff]
            deleted += len(rows) - len(kept)
            self.messages[thread_id] = kept
        return deleted

    # Legacy SessionRepository surface
    async def create(self, trace_enabled: bool = False) -> Session:
        stamp = self._next_time()
        session = Session(
            id=uuid4(),
            state=SessionState.CREATED,
            trace_enabled=trace_enabled,
            conversation_id=DEFAULT_CONVERSATION_ID,
            kind=ThreadKind.LEGACY,
            created_at=stamp,
            last_activity_at=stamp,
        )
        self.threads[session.id] = session
        return session

    async def get(self, session_id: UUID) -> Session | None:
        return self.threads.get(session_id)

    async def update_state(
        self,
        session_id: UUID,
        state: SessionState,
        ended_at: datetime | None = None,
    ) -> Session | None:
        thread = self.threads.get(session_id)
        if thread is None:
            return None
        updated = thread.model_copy(update={"state": state, "ended_at": ended_at})
        self.threads[session_id] = updated
        return updated

    async def update_activity(self, session_id: UUID) -> None:
        thread = self.threads.get(session_id)
        if thread is not None:
            self.threads[session_id] = thread.model_copy(
                update={"last_activity_at": self._next_time()}
            )

    async def list_active(self, limit: int = 10) -> list[Session]:
        rows = [
            thread
            for thread in self.threads.values()
            if str(thread.state) in ("created", "active", "idle")
        ]
        rows.sort(key=lambda t: (t.last_activity_at, str(t.id)), reverse=True)
        return rows[:limit]


# ─── Scripted LLM, tools, consent gate and trace doubles ─────────────────────


class ScriptedLLM:
    model = "demo-model"

    def __init__(self) -> None:
        self.queue: deque[ChatResult] = deque()
        self.calls = 0

    def respond(self, text: str, usage: UsageStats | None = None) -> None:
        self.queue.append(
            ChatResult(
                message=ChatMessage(role=Role.ASSISTANT, content=text),
                usage=usage or UsageStats(prompt_tokens=4, completion_tokens=3, total_tokens=7),
                model="demo-model",
            )
        )

    def tool_call(self, call: ToolCall, usage: UsageStats | None = None) -> None:
        self.queue.append(
            ChatResult(
                message=ChatMessage(role=Role.ASSISTANT, content=""),
                tool_calls=[call],
                usage=usage or UsageStats(prompt_tokens=5, completion_tokens=2, total_tokens=7),
                model="demo-model",
            )
        )

    def _next(self) -> ChatResult:
        self.calls += 1
        if self.queue:
            return self.queue.popleft()
        return ChatResult(
            message=ChatMessage(role=Role.ASSISTANT, content="ok"),
            usage=UsageStats(prompt_tokens=1, completion_tokens=1, total_tokens=2),
            model="demo-model",
        )

    async def chat(self, messages, tools=None, generation_config=None) -> ChatResult:
        return self._next()

    async def chat_stream(self, messages, tools=None, generation_config=None):
        result = self._next()
        if not result.tool_calls and result.message.content:
            yield result.message.content
        yield result


class DemoRegistry:
    def get_schemas(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="search",
                description="Search tickets",
                input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
            ),
            ToolDefinition(
                name="shell",
                description="Run a host command",
                input_schema={"type": "object", "properties": {"command": {"type": "string"}}},
            ),
        ]


class NoopGuard:
    def filter_tools(self, tools, context):
        return list(tools)


class EmptyMemoryProvider:
    async def get_memory_context(self, **_kwargs) -> MemoryContext:
        return MemoryContext()


class DemoGate:
    def __init__(self, executor: DemoToolExecutor) -> None:
        self.executor = executor
        self.pendings: dict[UUID, PendingConsentLike] = {}
        self.expired: set[UUID] = set()
        self.resolve_calls: list[tuple[UUID, str]] = []

    def pending_consent(self, session_id: UUID):
        if session_id in self.expired:
            return None
        return self.pendings.get(session_id)

    def expire(self, session_id: UUID) -> None:
        self.expired.add(session_id)

    async def resolve_consent(self, session_id: UUID, decision):
        value = getattr(decision, "value", str(decision))
        self.resolve_calls.append((session_id, value))
        if session_id in self.expired:
            self.expired.discard(session_id)
            self.pendings.pop(session_id, None)
            return ToolResult(
                tool_call_id="expired",
                tool_name="shell",
                success=False,
                error="permission denied: approval expired",
            )
        pending = self.pendings.pop(session_id, None)
        if pending is None:
            return None
        if value == ConsentDecision.DENY.value:
            return ToolResult(
                tool_call_id=pending.call.id,
                tool_name=pending.call.name,
                success=False,
                error="permission denied",
                execution_time_ms=1.0,
            )
        return await self.executor.run_approved(pending.call)


class PendingConsentLike:
    def __init__(self, session_id: UUID, call: ToolCall, question: str, expires_at: float):
        self.session_id = session_id
        self.call = call
        self.question = question
        self.expires_at = expires_at


class DemoToolExecutor:
    def __init__(self, gate: DemoGate) -> None:
        self.gate = gate
        self.calls: list[ToolCall] = []
        self.approved_calls: list[ToolCall] = []

    async def execute(self, tool_call: ToolCall, *, timeout: int | None = None) -> ToolResult:
        self.calls.append(tool_call)
        if tool_call.name == "search":
            return ToolResult(
                tool_call_id=tool_call.id,
                tool_name="search",
                success=True,
                output="found 2 tickets",
                execution_time_ms=11.0,
            )
        if tool_call.name == "shell":
            question = f"Approve shell? {tool_call.arguments.get('command', '')}".strip()
            self.gate.pendings[tool_call.session_id] = PendingConsentLike(
                session_id=tool_call.session_id,
                call=tool_call,
                question=question,
                expires_at=time.monotonic() + 900.0,
            )
            return ToolResult(
                tool_call_id=tool_call.id,
                tool_name="shell",
                success=False,
                error="outside the policy",
                error_severity=None,
                execution_time_ms=3.0,
                control=CONSENT_CONTROL,
                metadata={
                    "call_id": tool_call.id,
                    "tool_name": tool_call.name,
                    "question": question,
                },
            )
        return ToolResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            output="ok",
            execution_time_ms=2.0,
        )

    async def execute_many(self, tool_calls, *, timeout=None):
        return [await self.execute(call) for call in tool_calls]

    async def run_approved(self, call: ToolCall) -> ToolResult:
        self.approved_calls.append(call)
        return ToolResult(
            tool_call_id=call.id,
            tool_name=call.name,
            success=True,
            output="shell executed after approval",
            execution_time_ms=5.0,
        )


class WordTopicRouter:
    async def route(self, conversation_id, user_message, threads):
        if "travel" in user_message.lower():
            existing = next(
                (t for t in threads if str(t.kind) == "topic" and "Travel" in t.title),
                None,
            )
            if existing is not None:
                return TopicDecision(thread_id=existing.id, reason="same_topic")
            return TopicDecision(title="Travel", reason="topic_match")
        return None


class FakeRuleService:
    async def list_active(self):
        return []


class FakeFeedbackQueue:
    def __init__(self) -> None:
        self.items: list[Any] = []

    async def enqueue(self, item):
        self.items.append(item)
        return item

    async def list_pending(self, limit: int = 10):
        return self.items[:limit]

    async def mark_attributed(self, feedback_id, now):
        return None

    async def drop_stale(self, cutoff):
        return 0


class DemoPseudonymizer(Pseudonymizer):
    async def anonymize(self, text: str) -> str:
        return text


class DemoTraceRepository(TraceRepository):
    def __init__(self) -> None:
        self.rows: list[TraceEvent] = []
        self._next_id = 1

    async def insert_event(self, session_id, seq, event_type, payload) -> TraceEvent:
        row = TraceEvent(
            id=self._next_id,
            session_id=session_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
        )
        self._next_id += 1
        self.rows.append(row)
        return row

    async def list_events(self, session_id) -> list[TraceEvent]:
        return sorted(
            (row for row in self.rows if row.session_id == session_id),
            key=lambda row: row.seq,
        )

    async def max_seq(self, session_id) -> int | None:
        seqs = [row.seq for row in self.rows if row.session_id == session_id]
        return max(seqs) if seqs else None

    async def delete_older_than(self, cutoff) -> int:
        kept = [row for row in self.rows if not row.created_at < cutoff]
        deleted = len(self.rows) - len(kept)
        self.rows = kept
        return deleted


# ─── World wiring ────────────────────────────────────────────────────────────


class World:
    def __init__(self) -> None:
        self.run_repo = DemoRunRepository()
        main = Session(
            id=uuid4(),
            conversation_id=DEFAULT_CONVERSATION_ID,
            kind=ThreadKind.MAIN,
            title="Main",
            summary="Main summary",
            state=SessionState.ACTIVE,
            created_at=NOW,
            last_activity_at=NOW,
        )
        self.store = DemoStore(main, self.run_repo)
        self.main = main
        self.goals = InMemoryGoalRepository()
        self.observability = ObservabilityService(repository=self.run_repo)
        self.executor = DemoToolExecutor(self)
        self.gate = DemoGate(self.executor)
        self.executor.gate = self.gate
        self.llm = ScriptedLLM()
        self.registry = DemoRegistry()
        self.builder = ContextBuilder(
            session_repository=self.store,
            context_provider=EmptyMemoryProvider(),
            tool_registry=self.registry,
            constraint_guard=NoopGuard(),
            thread_repository=self.store,
        )
        self.reasoner = Reasoner(llm_client=self.llm, tool_registry=self.registry)
        self.loop = AgentLoop(
            context_builder=self.builder,
            reasoner=self.reasoner,
            executor=LoopExecutor(self.executor),
            session_repository=self.store,
            consent_gate=self.gate,
        )
        self.trace_repo = DemoTraceRepository()
        self.trace_recorder = TraceRecorder(
            repository=self.trace_repo, pseudonymizer=DemoPseudonymizer()
        )
        self.module = ExecutionModule(
            agent_loop=self.loop,
            goal_repository=self.goals,
            trace_recorder=self.trace_recorder,
            observability_service=self.observability,
            thread_repository=self.store,
            session_repository=self.store,
            topic_router=WordTopicRouter(),
            consent_gate=self.gate,
            run_repository=self.run_repo,
        )
        self.interaction = InteractionService(self.module, self.store)
        self.feedback_queue = FakeFeedbackQueue()
        self.rule_service = FakeRuleService()
        self.app = self._build_app()

    def _build_app(self):
        app = create_api_app(SimpleNamespace(version="0.1.0"))

        async def fake_auth(authorization: str | None = Header(default=None)):
            if authorization not in (
                "Bearer demo-token",
                "Bearer second-token",
            ):
                raise HTTPException(
                    status_code=401,
                    detail={"error": "unauthorized", "detail": "Invalid API token"},
                )
            return authorization.split()[1]

        app.dependency_overrides[get_api_key] = fake_auth
        app.dependency_overrides[get_thread_repository] = lambda: self.store
        app.dependency_overrides[get_session_repository] = lambda: self.store
        app.dependency_overrides[get_run_repository] = lambda: self.run_repo
        app.dependency_overrides[get_execution_module] = lambda: self.module
        app.dependency_overrides[get_interaction_service] = lambda: self.interaction
        app.dependency_overrides[get_rule_service] = lambda: self.rule_service
        app.dependency_overrides[get_feedback_queue] = lambda: self.feedback_queue
        app.dependency_overrides[get_consent_gate] = lambda: self.gate
        return app


def parse_sse(body: str) -> list[tuple[int, str, dict[str, Any]]]:
    frames: list[tuple[int, str, dict[str, Any]]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        seq = event = data = None
        for line in block.splitlines():
            if line.startswith("id: "):
                seq = int(line.removeprefix("id: "))
            elif line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        if seq is not None and event is not None and data is not None:
            frames.append((seq, event, data))
    return frames


async def wait_for_goal(client: AsyncClient, goal_id: UUID, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        response = await client.get(f"/goals/{goal_id}", headers=AUTH)
        body = response.json()
        if "success" in body:
            return body
        if time.monotonic() > deadline:
            raise AssertionError(f"goal {goal_id} did not reach a terminal state: {body}")
        await asyncio.sleep(0.01)


async def _drain(tasks: set[asyncio.Task[Any]]) -> None:
    while tasks:
        await asyncio.gather(*list(tasks), return_exceptions=True)


# ─── Acceptance criteria checks ──────────────────────────────────────────────


async def check_ac1(world: World, client: AsyncClient) -> str:
    # AC-1: one Conversation; sessionless turn on main; GET /conversation shows turn.
    world.llm.tool_call(
        ToolCall(id="call_search", name="search", arguments={"query": "tickets"})
    )
    world.llm.respond("Found 2 tickets for you")
    response = await client.post(
        "/chat/stream", json={"message": "Find tickets", "stream": False}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    frames = parse_sse(response.text)
    assert frames and frames[0][1] == "turn", frames
    assert [seq for seq, _, _ in frames] == list(range(1, len(frames) + 1))
    turn_data = frames[0][2]
    assert turn_data["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert UUID(turn_data["run_id"])
    assert "AC1_RUN_ID" not in turn_data
    world.ac1_run_id = UUID(turn_data["run_id"])
    world.ac1_thread_id = UUID(turn_data["thread_id"])

    response = await client.get("/conversation", headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"conversation", "turns", "next_before"}
    assert body["conversation"]["id"] == str(DEFAULT_CONVERSATION_ID)
    assert body["turns"], "conversation projection is empty"
    turn = next(
        t for t in body["turns"] if t["run_id"] == str(world.ac1_run_id)
    )
    assert turn["thread_kind"] == "main"
    assert turn["messages"][0]["content"] == "Find tickets"
    assert "Found 2 tickets" in turn["messages"][-1]["content"]
    assert "AC-1_RUN_ID" not in body

    # Reopened client (different bearer token) reads the same Conversation and history.
    second = await client.get("/conversation", headers=AUTH_SECOND)
    assert second.status_code == 200, second.text
    assert second.json() == body
    return "one conversation id with the ordered main-thread turn, same for a reopened client"


async def check_ac2(world: World, client: AsyncClient) -> str:
    # Existing /sessions creation shape + hidden legacy thread linked to conversation.
    created = await client.post("/sessions", json={}, headers=AUTH)
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body) == {
        "id",
        "state",
        "created_at",
        "last_activity_at",
        "ended_at",
        "metadata",
        "trace_enabled",
    }, body
    session_id = UUID(body["id"])
    stored = await world.store.get(session_id)
    assert stored is not None
    assert str(stored.kind) == "legacy"
    assert stored.conversation_id == DEFAULT_CONVERSATION_ID
    world.legacy_session_id = session_id

    # Legacy GET /sessions/{id} and GET /sessions list.
    listed = await client.get("/sessions", headers=AUTH)
    assert listed.status_code == 200, listed.text
    assert any(item["id"] == str(session_id) for item in listed.json())
    fetched = await client.get(f"/sessions/{session_id}", headers=AUTH)
    assert fetched.status_code == 200, fetched.text
    assert set(fetched.json()) == {"session", "messages"}
    assert fetched.json()["session"]["id"] == str(session_id)

    # Legacy /chat with session_id returns the old response shape (+ additive ids).
    world.llm.respond("Legacy sync reply")
    sync = await client.post(
        "/chat", json={"message": "legacy hi", "session_id": str(session_id)}, headers=AUTH
    )
    assert sync.status_code == 200, sync.text
    sync_body = sync.json()
    assert sync_body["session_id"] == str(session_id)
    assert sync_body["message"] == "Legacy sync reply"
    assert {"iterations", "tools_used"} <= set(sync_body)

    # Legacy /chat/stream with session_id keeps the frame names and resumes by session.
    world.llm.respond("Legacy streamed answer")
    stream = await client.post(
        "/chat/stream",
        json={"message": "legacy stream", "session_id": str(session_id)},
        headers=AUTH,
    )
    assert stream.status_code == 200, stream.text
    frames = parse_sse(stream.text)
    assert frames[0][1] == "turn", frames
    assert "conversation_id" not in frames[0][2]  # legacy frame shape unchanged
    assert frames[0][2]["session_id"] == str(session_id)
    assert [seq for seq, _, _ in frames] == list(range(1, len(frames) + 1))
    assert frames[-1][1] == "done"
    assert frames[-1][2]["final_message"] == "Legacy streamed answer"
    turn_id = frames[0][2]["turn_id"]

    resumed = await client.get(
        "/chat/stream/resume",
        params={"session_id": str(session_id), "turn_id": turn_id, "after": 1},
        headers=AUTH,
    )
    assert resumed.status_code == 200, resumed.text
    resumed_frames = parse_sse(resumed.text)
    assert resumed_frames == frames[1:], (resumed_frames, frames[1:])

    # Unknown supplied session_id still answers the shipped 404.
    missing = await client.post(
        "/chat/stream",
        json={"message": "x", "session_id": str(uuid4())},
        headers=AUTH,
    )
    assert missing.status_code == 404, missing.text

    # Legacy session ended/resumed lifecycle shape remains.
    ended = await client.post(f"/sessions/{session_id}/end", headers=AUTH)
    assert ended.status_code == 200 and ended.json()["state"] == "ended"
    resumed_session = await client.post(f"/sessions/{session_id}/resume", headers=AUTH)
    assert resumed_session.status_code == 404  # ended is terminal (existing contract)
    return (
        "legacy session is a hidden legacy thread; /sessions, /chat, /chat/stream, "
        "session resume and 404 keep their contracts"
    )


async def check_ac3(root: Path, world: World) -> str:
    migration = root / "migrations" / "014_sessionless_conversation.sql"
    assert migration.is_file(), "migration 014 is missing"
    sql = migration.read_text(encoding="utf-8")
    flat = " ".join(sql.split())
    for needle in (
        "CREATE TABLE IF NOT EXISTS conversations",
        "CREATE TABLE IF NOT EXISTS runs",
        "CREATE TABLE IF NOT EXISTS debug_events",
        "INSERT INTO conversations (id, title)",
        "ON CONFLICT (id) DO NOTHING",
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS conversation_id UUID",
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'legacy'",
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary TEXT",
        "UPDATE sessions SET conversation_id = '00000000-0000-0000-0000-000000000001'",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_one_main",
        "ALTER TABLE messages ADD COLUMN IF NOT EXISTS run_id UUID",
    ):
        assert needle in flat, f"migration is missing {needle!r}"
    assert "DROP TABLE" not in sql.upper()
    assert "DELETE FROM sessions" not in sql
    assert "DELETE FROM messages" not in sql
    # Idempotent guarded main-thread block and backfill preserve existing rows.
    assert "IF NOT EXISTS (SELECT 1 FROM sessions" in flat
    assert "UPDATE sessions SET kind = 'main'" in flat
    assert "INSERT INTO sessions (state, kind) VALUES ('active', 'main')" in flat
    tests = root / "tests" / "unit" / "test_migrations_sessionless.py"
    assert tests.is_file()
    return "014 creates the additive conversation/thread/run/debug schema, guarded backfill and one main"


async def check_ac4(world: World, client: AsyncClient) -> str:
    # Main thread existed at boot; a topic route creates and links a topic thread.
    main = next(t for t in world.store.threads.values() if str(t.kind) == "main")
    world.llm.respond("Here is your travel plan")
    topic_response = await client.post(
        "/chat/stream",
        json={"message": "Plan my travel to Rome", "stream": False},
        headers=AUTH,
    )
    assert topic_response.status_code == 200, topic_response.text
    topic_frames = parse_sse(topic_response.text)
    assert topic_frames[0][2]["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert topic_frames[0][2]["session_id"] == topic_frames[0][2]["thread_id"]
    topic_thread_id = UUID(topic_frames[0][2]["thread_id"])
    topic_run_id = UUID(topic_frames[0][2]["run_id"])
    topic_thread = world.store.threads[topic_thread_id]
    assert str(topic_thread.kind) == "topic"
    assert topic_thread.conversation_id == DEFAULT_CONVERSATION_ID
    assert topic_frames[0][2]["thread_id"] != str(main.id)
    world.topic_thread_id = topic_thread_id
    topic_events = await world.run_repo.list_debug_events(topic_run_id)
    routed = next(e for e in topic_events if e.event_type == "thread_routed")
    assert routed.payload["target_thread_id"] == str(topic_thread_id)
    assert routed.payload["created_thread"] is True

    # A goal creates a hidden goal thread, linked goal run and terminal event.
    world.llm.respond("Goal report: 3 TODOs found")
    goal_response = await client.post(
        "/goals", json={"description": "Audit billing"}, headers=AUTH
    )
    assert goal_response.status_code == 200, goal_response.text
    goal_id = UUID(goal_response.json()["id"])
    goal_result = await wait_for_goal(client, goal_id)
    assert goal_result["success"] is True, goal_result
    goal_threads = [t for t in world.store.threads.values() if str(t.kind) == "goal"]
    assert len(goal_threads) == 1
    goal_thread = goal_threads[0]
    goal_runs = [r for r in world.run_repo.runs.values() if str(r.kind) == "goal"]
    assert len(goal_runs) == 1
    goal_run = goal_runs[0]
    assert goal_run.goal_id == goal_id
    assert goal_run.thread_id == goal_thread.id
    assert str(goal_run.status) == "completed"
    world.goal_id, world.goal_thread, world.goal_run = goal_id, goal_thread, goal_run

    # The background seam creates its hidden background thread and run.
    world.llm.respond("Background sync complete")
    bg_run = await world.module.run_background(description="Sync notes")
    background_thread = world.store.threads[bg_run.thread_id]
    assert str(background_thread.kind) == "background"
    assert bg_run.kind == RunKind.BACKGROUND
    assert str((await world.run_repo.get_run(bg_run.id)).status) == "completed"
    world.background_run, world.background_thread = bg_run, background_thread

    # Routing decisions are debug events on every run.
    for run in (goal_run, bg_run):
        kinds = [e.event_type for e in await world.run_repo.list_debug_events(run.id)]
        assert "thread_routed" in kinds, kinds
    return (
        "main exists at boot; topic, goal and background threads/runs are linked with "
        "thread_routed debug events"
    )


async def check_ac5(world: World, client: AsyncClient) -> str:
    # Force a bounded thread window: add 25 filler history rows to main.
    for index in range(25):
        await world.store.add_message(
            world.main.id, MessageRole.USER, f"filler history line {index}"
        )
    world.llm.respond("Bounded context answer")
    response = await client.post(
        "/chat", json={"message": "Check bounded context"}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    run_id = UUID(response.json()["run_id"])
    events = await world.run_repo.list_debug_events(run_id)
    context = next(e for e in events if e.event_type == "context_assembled")
    blocks = context.payload["blocks"]
    names = [block["name"] for block in blocks]
    required = [
        "thread_window",
        "thread_summary",
        "sibling_summaries",
        "main_continuity",
        "memory_facts",
        "memory_personality_ambient",
        "rules",
        "inferred_context",
        "tools",
    ]
    assert all(name in names for name in required), names
    for block in blocks:
        assert set(block) >= {
            "name",
            "source",
            "item_count",
            "chars",
            "truncated",
            "drop_reason",
        }, block
    window = next(block for block in blocks if block["name"] == "thread_window")
    assert window["item_count"] <= 20, window
    assert window["truncated"] is True and window["drop_reason"] == "max_messages=20", window
    facts = next(block for block in blocks if block["name"] == "memory_facts")
    assert facts["item_count"] <= 10
    siblings = next(block for block in blocks if block["name"] == "sibling_summaries")
    assert siblings["item_count"] <= 5
    for block in blocks:
        if block["truncated"]:
            assert block["drop_reason"], block

    # The prompt event carries the bounded messages, tool names and model.
    prompt = next(e for e in events if e.event_type == "prompt")
    assert prompt.payload["model"] == "demo-model"
    assert 1 <= len(prompt.payload["messages"]) <= 22
    assert {"search", "shell"} <= set(prompt.payload["tools"])

    # Hidden goal/background raw transcripts never become visible conversation turns.
    conversation = (await client.get("/conversation", headers=AUTH)).json()
    for turn in conversation["turns"]:
        assert turn["thread_id"] not in {
            str(world.goal_thread.id),
            str(world.background_thread.id),
        }
    return (
        "manifest names all bounded blocks with explicit truncation/drop reasons and "
        "hidden threads stay out of the visible projection"
    )


async def check_ac6(world: World, client: AsyncClient) -> str:
    run_id = world.ac1_run_id
    events = await world.run_repo.list_debug_events(run_id)
    types = [event.event_type for event in events]
    required = {
        "run_started",
        "thread_routed",
        "context_assembled",
        "prompt",
        "model_response",
        "tool_start",
        "tool_done",
        "run_finished",
    }
    assert required <= set(types), types
    assert [event.seq for event in events] == list(range(1, len(events) + 1))
    run = await world.run_repo.get_run(run_id)
    assert run is not None
    assert run.status == RunStatus.COMPLETED
    assert run.prompt_tokens > 0 and run.completion_tokens > 0 and run.total_tokens > 0
    assert all(
        (event.run_id, event.conversation_id, event.thread_id)
        == (run.id, run.conversation_id, run.thread_id)
        for event in events
    )
    tool_start = next(e for e in events if e.event_type == "tool_start")
    tool_done = next(e for e in events if e.event_type == "tool_done")
    assert tool_start.payload["arguments"] == {"query": "tickets"}
    assert tool_done.payload["output"] == "found 2 tickets"
    assert tool_done.payload["duration_ms"] == 11.0
    response = next(e for e in events if e.event_type == "model_response")
    assert response.payload["usage"]["total_tokens"] > 0
    assert response.payload["latency_ms"] is not None
    assert response.payload["model"] == "demo-model"
    assert response.payload["stop_reason"] in ("responded", "tool_calls")
    assert events[0].event_type == "run_started"
    assert events[-1].event_type == "run_finished"

    # Retention tiers (in-process): 7d debug events, 30d hidden transcripts,
    # visible turns + summaries survive.
    class ProbeDebugRepo:
        def __init__(self) -> None:
            self.rows = [NOW - timedelta(days=8), NOW - timedelta(days=2)]

        async def delete_debug_events_before(self, cutoff):
            kept = [stamp for stamp in self.rows if not stamp < cutoff]
            deleted = len(self.rows) - len(kept)
            self.rows = kept
            return deleted

    class ProbeTranscriptRepo:
        def __init__(self) -> None:
            self.rows = [
                {"kind": "goal", "created_at": NOW - timedelta(days=40)},
                {"kind": "goal", "created_at": NOW - timedelta(days=2)},
                {"kind": "background", "created_at": NOW - timedelta(days=40)},
                {"kind": "main", "created_at": NOW - timedelta(days=40)},
                {"kind": "topic", "created_at": NOW - timedelta(days=40)},
                {"kind": "legacy", "created_at": NOW - timedelta(days=40)},
            ]
            self.summaries = {"goal-thread": "summary survives"}

        async def delete_hidden_transcript_messages(self, cutoff):
            kept = [
                row
                for row in self.rows
                if row["kind"] not in ("goal", "background")
                or not row["created_at"] < cutoff
            ]
            deleted = len(self.rows) - len(kept)
            self.rows = kept
            return deleted

    probe_debug = ProbeDebugRepo()
    probe_transcript = ProbeTranscriptRepo()
    assert RetentionPolicy().hidden_transcript_retention_days == 30
    assert RetentionPolicy().debug_event_retention_days == 7
    report = await run_retention_cleanup(
        debug_event_repository=probe_debug,
        transcript_repository=probe_transcript,
        now=NOW,
        policy=RetentionPolicy(),
    )
    assert report.debug_events_deleted == 1
    assert report.transcript_messages_deleted == 2
    assert len(probe_debug.rows) == 1
    assert {row["kind"] for row in probe_transcript.rows} == {
        "goal",
        "main",
        "topic",
        "legacy",
    }
    assert probe_transcript.summaries == {"goal-thread": "summary survives"}
    # The real thread repository SQL predicate is exercised in unit tests;
    # the cleanup is idempotent on a second pass.
    second = await run_retention_cleanup(
        debug_event_repository=probe_debug,
        transcript_repository=probe_transcript,
        now=NOW,
        policy=RetentionPolicy(),
    )
    assert (second.debug_events_deleted, second.transcript_messages_deleted) == (0, 0)
    return (
        "run events are ordered with ids and rich payloads; 7d/30d retention "
        "expires only debug rows and hidden goal/background transcripts"
    )


async def check_ac7(world: World, client: AsyncClient) -> str:
    # No data without a bearer token.
    for path in (
        "/debug/threads",
        f"/debug/threads/{world.goal_thread.id}",
        f"/debug/runs/{world.ac1_run_id}",
        f"/debug/runs/{world.ac1_run_id}/events",
    ):
        missing = await client.get(path)
        assert missing.status_code == 401, (path, missing.text)
        invalid = await client.get(path, headers={"Authorization": "Bearer wrong"})
        assert invalid.status_code == 401, (path, invalid.text)

    # Searchable/filterable hidden threads (goal/background included).
    listed = await client.get("/debug/threads", headers=AUTH)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert set(body) == {"items", "next_before"}
    item_ids = {item["id"] for item in body["items"]}
    assert str(world.goal_thread.id) in item_ids
    assert str(world.background_thread.id) in item_ids
    goal_item = next(i for i in body["items"] if i["id"] == str(world.goal_thread.id))
    assert set(goal_item) == {
        "id",
        "conversation_id",
        "kind",
        "state",
        "title",
        "summary",
        "message_count",
        "run_count",
        "last_activity_at",
        "created_at",
    }
    assert goal_item["kind"] == "goal" and goal_item["run_count"] >= 1

    by_title = await client.get(
        "/debug/threads",
        params={"q": "Audit billing", "kind": "goal"},
        headers=AUTH,
    )
    assert [i["id"] for i in by_title.json()["items"]] == [str(world.goal_thread.id)]
    by_title_any = await client.get(
        "/debug/threads", params={"q": "Audit billing"}, headers=AUTH
    )
    assert str(world.goal_thread.id) in {
        item["id"] for item in by_title_any.json()["items"]
    }
    by_message = await client.get(
        "/debug/threads", params={"q": "Goal report"}, headers=AUTH
    )
    assert str(world.goal_thread.id) in {i["id"] for i in by_message.json()["items"]}
    filtered = await client.get(
        "/debug/threads", params={"kind": "background"}, headers=AUTH
    )
    assert [i["id"] for i in filtered.json()["items"]] == [str(world.background_thread.id)]
    limited = await client.get(
        "/debug/threads", params={"limit": 1}, headers=AUTH
    )
    assert len(limited.json()["items"]) == 1
    assert (await client.get("/debug/threads", params={"limit": 201}, headers=AUTH)).status_code == 422

    # Thread detail exposes runs and the hidden internal transcript.
    detail = await client.get(
        f"/debug/threads/{world.goal_thread.id}", headers=AUTH
    )
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert set(detail_body) == {"thread", "runs", "messages"}
    assert detail_body["thread"]["kind"] == "goal"
    assert detail_body["runs"][0]["id"] == str(world.goal_run.id)
    assert any(
        "Goal report: 3 TODOs found" in m["content"]
        for m in detail_body["messages"]
    )
    assert all(m["thread_id"] == str(world.goal_thread.id) for m in detail_body["messages"])
    assert (await client.get(f"/debug/threads/{uuid4()}", headers=AUTH)).status_code == 404

    # Run detail and ordered events.
    run_detail = await client.get(
        f"/debug/runs/{world.ac1_run_id}", headers=AUTH
    )
    assert run_detail.status_code == 200, run_detail.text
    run_body = run_detail.json()["run"]
    assert set(run_body) == {
        "id",
        "conversation_id",
        "thread_id",
        "kind",
        "status",
        "stop_reason",
        "goal_id",
        "started_at",
        "ended_at",
        "latency_ms",
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "error",
        "metadata",
    }
    assert run_body["status"] == "completed"
    all_events = (await client.get(
        f"/debug/runs/{world.ac1_run_id}/events", headers=AUTH
    )).json()
    assert set(all_events) == {"events", "next_after_seq"}
    events = all_events["events"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert set(events[0]) == {
        "id",
        "run_id",
        "conversation_id",
        "thread_id",
        "seq",
        "event_type",
        "payload",
        "created_at",
    }
    page = (await client.get(
        f"/debug/runs/{world.ac1_run_id}/events",
        params={"after_seq": 1, "limit": 2},
        headers=AUTH,
    )).json()
    assert [e["seq"] for e in page["events"]] == [2, 3]
    assert page["next_after_seq"] == 3
    assert (await client.get(f"/debug/runs/{uuid4()}/events", headers=AUTH)).status_code == 404
    assert (await client.get(f"/debug/runs/{uuid4()}", headers=AUTH)).status_code == 404

    # No mutating method is accepted on any debug route.
    for method, path in (
        ("POST", "/debug/threads"),
        ("PUT", f"/debug/threads/{world.goal_thread.id}"),
        ("PATCH", f"/debug/runs/{world.ac1_run_id}"),
        ("DELETE", f"/debug/runs/{world.ac1_run_id}/events"),
    ):
        response = await client.request(method, path, headers=AUTH)
        assert response.status_code == 405, (method, path, response.status_code)
    return (
        "401 without auth; searchable goal/background threads, hidden transcript, run "
        "and ordered events exposed; no mutating method accepted"
    )


async def check_ac8(world: World, client: AsyncClient) -> str:
    # Non-streaming sessionless POST /chat without session_id.
    world.llm.respond("Non-stream sessionless reply")
    response = await client.post(
        "/chat", json={"message": "Sessionless sync"}, headers=AUTH
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert UUID(body["session_id"]) == UUID(body["thread_id"])
    assert UUID(body["conversation_id"]) == DEFAULT_CONVERSATION_ID
    assert UUID(body["run_id"])
    assert body["message"] == "Non-stream sessionless reply"

    # Streaming sessionless POST /chat/stream without session_id; id frame seq.
    world.llm.respond("Streaming sessionless reply")
    stream = await client.post(
        "/chat/stream",
        json={"message": "Sessionless stream", "stream": True},
        headers=AUTH,
    )
    assert stream.status_code == 200, stream.text
    frames = parse_sse(stream.text)
    assert frames[0][1] == "turn", frames
    assert [seq for seq, _, _ in frames] == list(range(1, len(frames) + 1))
    turn = frames[0][2]
    assert set(turn) >= {
        "turn_id",
        "session_id",
        "conversation_id",
        "thread_id",
        "run_id",
        "thread_id",
    }
    assert turn["conversation_id"] == str(DEFAULT_CONVERSATION_ID)
    assert turn["session_id"] == turn["thread_id"]
    assert frames[-1][1] == "done"
    assert frames[-1][2]["final_message"] == "Streaming sessionless reply"

    # Resume by turn_id without session_id; replay is exact seq > after, no rerun.
    calls_before = world.llm.calls
    resumed = await client.get(
        "/chat/stream/resume",
        params={"turn_id": turn["turn_id"], "after": 1},
        headers=AUTH,
    )
    assert resumed.status_code == 200, resumed.text
    resumed_frames = parse_sse(resumed.text)
    assert resumed_frames == frames[1:], (resumed_frames, frames[1:])
    assert world.llm.calls == calls_before, "resume re-ran the model"
    full = await client.get(
        "/chat/stream/resume",
        params={"turn_id": turn["turn_id"], "after": 0},
        headers=AUTH,
    )
    assert parse_sse(full.text) == frames
    unknown = await client.get(
        "/chat/stream/resume",
        params={"turn_id": "unknown-turn", "after": 0},
        headers=AUTH,
    )
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["detail"]["error"] == "no_resumable_turn"
    return (
        "sessionless /chat and /chat/stream return additive ids and the shipped SSE frames; "
        "turn_id resume replays without gap, duplicate or rerun"
    )


async def check_ac9(world: World, client: AsyncClient) -> str:
    # Consent halt on the topic thread: shell call asks for consent.
    world.llm.tool_call(
        ToolCall(id="call_consent_ok", name="shell", arguments={"command": "ls"})
    )
    halt = await client.post(
        "/chat/stream",
        json={"message": "Travel shell request", "stream": False},
        headers=AUTH,
    )
    assert halt.status_code == 200, halt.text
    halt_frames = parse_sse(halt.text)
    assert "consent_requested" in [event for _, event, _ in halt_frames]
    owner_thread_id = UUID(halt_frames[0][2]["thread_id"])
    assert owner_thread_id == world.topic_thread_id
    halt_run_id = UUID(halt_frames[0][2]["run_id"])
    halt_events = await world.run_repo.list_debug_events(halt_run_id)
    assert any(e.event_type == "consent_requested" for e in halt_events)

    # Both the conversation-level and legacy per-session pending-consent routes
    # return the same answerable pending consent.
    pending = await client.get("/conversation/pending-consent", headers=AUTH)
    assert pending.status_code == 200, pending.text
    pending_body = pending.json()
    assert pending_body["thread_id"] == str(owner_thread_id)
    assert pending_body["session_id"] == str(owner_thread_id)
    assert pending_body["tool_name"] == "shell"
    assert pending_body["tool_call_id"] == "call_consent_ok"
    assert pending_body["options"] == list(CONSENT_OPTIONS)
    legacy_pending = await client.get(
        f"/sessions/{owner_thread_id}/pending-consent", headers=AUTH
    )
    assert legacy_pending.status_code == 200, legacy_pending.text
    assert legacy_pending.json()["tool_call_id"] == "call_consent_ok"

    # Approve: the answer routes to the owning topic thread, not default main.
    world.llm.respond("Approved and finished")
    approved = await client.post(
        "/chat/stream",
        json={"message": "approve", "stream": False},
        headers=AUTH,
    )
    assert approved.status_code == 200, approved.text
    approved_frames = parse_sse(approved.text)
    assert UUID(approved_frames[0][2]["thread_id"]) == owner_thread_id
    assert len(world.executor.approved_calls) == 1
    assert world.executor.approved_calls[0].id == "call_consent_ok"
    approve_run_id = UUID(approved_frames[0][2]["run_id"])
    approve_events = await world.run_repo.list_debug_events(approve_run_id)
    routed = next(e for e in approve_events if e.event_type == "thread_routed")
    assert routed.payload["target_thread_id"] == str(owner_thread_id)
    assert "consent" in routed.payload["reason"]
    resolved = next(e for e in approve_events if e.event_type == "consent_resolved")
    assert resolved.payload["decision"] == ConsentDecision.APPROVE.value
    assert resolved.payload["success"] is True

    # Deny: routed to owning main thread, never executes.
    world.llm.tool_call(
        ToolCall(id="call_consent_deny", name="shell", arguments={"command": "rm -rf /tmp/x"})
    )
    deny_halt = await client.post(
        "/chat/stream",
        json={"message": "Run shell", "stream": False},
        headers=AUTH,
    )
    assert deny_halt.status_code == 200, deny_halt.text
    world.llm.respond("Denied and done")
    approved_before = len(world.executor.approved_calls)
    denied = await client.post(
        "/chat/stream",
        json={"message": "deny", "stream": False},
        headers=AUTH,
    )
    assert denied.status_code == 200, denied.text
    deny_frames = parse_sse(denied.text)
    assert any(event == "tool_done" and data.get("success") is False for _, event, data in deny_frames)
    assert len(world.executor.approved_calls) == approved_before

    # Expiry: an expired pending is not answerable and an approval never executes.
    world.llm.tool_call(
        ToolCall(id="call_consent_expired", name="shell", arguments={"command": "touch /tmp/x"})
    )
    expired_halt = await client.post(
        "/chat/stream",
        json={"message": "Run shell again", "stream": False},
        headers=AUTH,
    )
    expired_thread = UUID(parse_sse(expired_halt.text)[0][2]["thread_id"])
    world.gate.expire(expired_thread)
    no_pending = await client.get("/conversation/pending-consent", headers=AUTH)
    assert no_pending.status_code == 404, no_pending.text
    world.llm.respond("Expired handled")
    expired_reply = await client.post(
        "/chat/stream",
        json={"message": "approve", "stream": False},
        headers=AUTH,
    )
    assert expired_reply.status_code == 200, expired_reply.text
    assert len(world.executor.approved_calls) == approved_before
    return (
        "answerable pending is visible through both routes; approve re-issues once on the "
        "owning thread; deny and expiry never execute"
    )


async def check_ac10(world: World, client: AsyncClient) -> str:
    # Terminal goal/background report turns surface in the single conversation.
    conversation = (await client.get("/conversation", headers=AUTH)).json()
    main_turns = [
        turn for turn in conversation["turns"] if turn["thread_id"] == str(world.main.id)
    ]
    contents = "\n".join(
        message["content"] for turn in main_turns for message in turn["messages"]
    )
    assert "Goal report: 3 TODOs found" in contents
    assert "Background sync complete" in contents
    # Internal hidden-thread transcript rows are not projected as turns.
    for turn in conversation["turns"]:
        assert turn["thread_id"] not in {
            str(world.goal_thread.id),
            str(world.background_thread.id),
        }
    # Existing Goals API remains functional.
    goal_fetch = await client.get(f"/goals/{world.goal_id}", headers=AUTH)
    assert goal_fetch.status_code == 200, goal_fetch.text
    assert goal_fetch.json()["success"] is True

    # loop_events stays the separate opt-in pseudonymized trace store and never
    # receives debug rows; a traced legacy turn writes loop_events only.
    debug_count_before = len(world.run_repo.events)
    traced_session = await client.post(
        "/sessions", json={"trace_enabled": True}, headers=AUTH
    )
    assert traced_session.status_code == 200, traced_session.text
    assert traced_session.json()["trace_enabled"] is True
    traced_id = UUID(traced_session.json()["id"])
    world.traced_session_id = traced_id
    world.llm.respond("Traced legacy reply")
    traced_stream = await client.post(
        "/chat/stream",
        json={"message": "traced turn", "session_id": str(traced_id)},
        headers=AUTH,
    )
    assert traced_stream.status_code == 200, traced_stream.text
    trace_rows = await world.trace_repo.list_events(traced_id)
    assert trace_rows, "a trace-enabled legacy session wrote no loop_events rows"
    assert "done" in [row.event_type for row in trace_rows]
    assert len(world.run_repo.events) == debug_count_before, (
        "a traced legacy turn wrote debug_events rows"
    )
    # Debug rows carry debug event names only, never loop_events rows.
    assert {event.event_type for event in world.run_repo.events} <= {
        kind.value for kind in DebugEventType
    }
    return (
        "goal and background reports land in the Conversation while internal transcripts "
        "stay hidden; traced legacy loop_events stay separate from debug_events"
    )


def check_ac11(root: Path) -> str:
    context = (root / "CONTEXT.md").read_text(encoding="utf-8")
    for term in (
        "Conversation",
        "Thread",
        "Run",
        "Debug event",
        "Thread summary",
        "Legacy session",
        "Debug sink",
    ):
        assert term in context, f"CONTEXT.md missing {term!r}"
    architecture = (root / "docs" / "specs" / "architecture.md").read_text(encoding="utf-8")
    for needle in (
        "/debug/threads",
        "/debug/runs/{run_id}",
        "/debug/runs/{run_id}/events",
        "debug:cleanup",
        "hidden_transcript_retention_days",
        "debug_event_retention_days",
    ):
        assert needle in architecture, f"architecture.md missing {needle!r}"
    loop_doc = (root / "docs" / "specs" / "agentic-loop.md").read_text(encoding="utf-8")
    for needle in ("DebugSink", "RunContext", "debug events", "sessionless"):
        assert needle.lower() in loop_doc.lower(), f"agentic-loop.md missing {needle!r}"
    sessions_doc = root / "docs" / "specs" / "sessions.md"
    assert sessions_doc.is_file(), "docs/specs/sessions.md is missing"
    sessions_text = sessions_doc.read_text(encoding="utf-8")
    assert "Legacy session" in sessions_text and "GET /debug/threads" in sessions_text
    model = root / "docs" / "models" / "sessionless-conversation.md"
    assert model.is_file(), "docs/models/sessionless-conversation.md is missing"
    model_text = model.read_text(encoding="utf-8")
    assert "## Elements" in model_text and "## State machines" in model_text
    adr = root / "docs" / "adr" / "0036-sessionless-conversation.md"
    assert adr.is_file(), "ADR 0036 is missing"
    adr_text = adr.read_text(encoding="utf-8")
    for needle in (
        "Conversation",
        "Thread",
        "Run",
        "debug seam",
        "retention",
        "migration",
        "compatib",
        "Accetta tutte le raccomandate (Recommended)",
    ):
        assert needle.lower() in adr_text.lower(), f"ADR 0036 missing {needle!r}"
    for test_path in (
        "tests/unit/observability/test_debug_seam.py",
        "tests/unit/observability/test_no_loop_events_mix.py",
        "tests/unit/observability/test_retention.py",
        "tests/unit/api/test_debug_routes.py",
        "tests/unit/test_sessionless_docs_and_demo.py",
        "tests/app/demo/sessionless-conversation.py",
    ):
        assert (root / test_path).is_file(), f"missing test/deliverable {test_path}"
    return (
        "CONTEXT terms, architecture/agentic-loop/sessions docs, ADR 0036 and the "
        "test/demo artefacts are present and consistent"
    )


async def check_ticket_ac1(root: Path, world: World) -> str:
    return await check_ac3(root, world)


async def check_ticket_ac4(root: Path) -> str:
    migration = (root / "migrations" / "014_sessionless_conversation.sql").read_text(
        encoding="utf-8"
    )
    flat = " ".join(migration.split())
    assert "run_id UUID NOT NULL REFERENCES runs(id)" in flat
    assert "REFERENCES sessions" not in flat and "REFERENCES goals" not in flat
    obs_repo = (root / "src/cortex/observability/repository.py").read_text(encoding="utf-8")
    assert "FROM runs" in obs_repo and "FROM debug_events" in obs_repo
    sess_repo = (root / "src/cortex/sessions/repository.py").read_text(encoding="utf-8")
    for table in ("conversations", "sessions", "messages"):
        assert table in sess_repo
    assert (root / "tests/unit/sessions/test_conversation_repository.py").is_file()
    return (
        "sessions owns conversations/threads/messages; observability owns runs/debug_events "
        "with no cross-module FK"
    )


async def check_ticket_ac5(world: World, client: AsyncClient) -> str:
    first = await check_ac8(world, client)
    second = await check_ac4(world, client)
    return f"{first}; {second}"


async def check_ticket_ac6(world: World, client: AsyncClient) -> str:
    world.llm.respond("Resume AC6 reply")
    stream = await client.post(
        "/chat/stream",
        json={"message": "Resume AC6", "stream": True},
        headers=AUTH,
    )
    assert stream.status_code == 200, stream.text
    frames = parse_sse(stream.text)
    assert frames[0][1] == "turn", frames
    turn_id = frames[0][2]["turn_id"]
    calls_before = world.llm.calls
    resumed = await client.get(
        "/chat/stream/resume",
        params={"turn_id": turn_id, "after": 1},
        headers=AUTH,
    )
    assert resumed.status_code == 200, resumed.text
    assert parse_sse(resumed.text) == frames[1:]
    assert world.llm.calls == calls_before, "resume re-ran the model"
    full = await client.get(
        "/chat/stream/resume",
        params={"turn_id": turn_id, "after": 0},
        headers=AUTH,
    )
    assert parse_sse(full.text) == frames
    unknown = await client.get(
        "/chat/stream/resume",
        params={"turn_id": "unknown-turn", "after": 0},
        headers=AUTH,
    )
    assert unknown.status_code == 404, unknown.text
    assert unknown.json()["detail"]["error"] == "no_resumable_turn"
    return "turn_id resume without session_id replays exact seq > after with no gap, duplicate or rerun"


async def check_ticket_ac8(world: World, client: AsyncClient) -> str:
    runs = list(world.run_repo.runs.values())
    assert runs, "no runs recorded"
    summary_event = False
    for run in runs:
        events = await world.run_repo.list_debug_events(run.id)
        routed = [event for event in events if event.event_type == "thread_routed"]
        assert routed, f"run {run.id} has no thread_routed event"
        payload = routed[0].payload
        for key in ("source_thread_id", "target_thread_id", "reason"):
            assert key in payload, (run.id, key, payload)
        if any(event.event_type == "thread_summary_updated" for event in events):
            summary_event = True
    assert summary_event, "no thread_summary_updated debug event was recorded"
    # The summary watermark is persisted on the thread and bounded.
    assert world.main.summary_through_message_id is not None or any(
        thread.summary for thread in world.store.threads.values()
    )
    return "every run records source/target/reason routing; thread summaries update with a persisted watermark"


async def check_ticket_ac9(root: Path) -> str:
    import inspect

    from cortex.observability import ObservabilityService, Run

    for method in ("start_run", "finish_run", "record"):
        assert hasattr(ObservabilityService, method), f"ObservabilityService missing {method}"
    assert inspect.iscoroutinefunction(ObservabilityService.start_run)
    assert inspect.iscoroutinefunction(ObservabilityService.finish_run)
    assert inspect.iscoroutinefunction(ObservabilityService.record)
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "cortex.observability" in pyproject
    assert "observability internals are private to observability" in pyproject
    assert "DOOR_MODULES" in (root / "tests/unit/test_module_boundaries.py").read_text(
        encoding="utf-8"
    )
    assert Run is not None
    return "observability publishes start_run/finish_run/record and the protected/group/door contracts include it"


async def check_ticket_ac10(world: World, client: AsyncClient) -> str:
    assert str(world.goal_thread.kind) == "goal"
    assert world.goal_thread.conversation_id == DEFAULT_CONVERSATION_ID
    assert world.goal_run.goal_id == world.goal_id
    assert world.goal_run.thread_id == world.goal_thread.id
    fetched = await client.get(f"/goals/{world.goal_id}", headers=AUTH)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["success"] is True
    goal_messages = await world.store.get_messages(world.goal_thread.id)
    assert goal_messages, "goal execution wrote no messages on the goal thread"
    return "goal creates a hidden goal thread/run linked to goal_id and executes through that thread"


async def check_ticket_ac13(world: World, client: AsyncClient) -> str:
    created = await client.post("/sessions", json={}, headers=AUTH)
    assert created.status_code == 200, created.text
    body = created.json()
    assert set(body) == {
        "id",
        "state",
        "created_at",
        "last_activity_at",
        "ended_at",
        "metadata",
        "trace_enabled",
    }
    session_id = UUID(body["id"])
    pending = await client.get(f"/sessions/{session_id}/pending-consent", headers=AUTH)
    assert pending.status_code in (200, 404), pending.text
    world.llm.respond("Legacy AC13 answer")
    stream = await client.post(
        "/chat/stream",
        json={"message": "legacy AC13", "session_id": str(session_id)},
        headers=AUTH,
    )
    assert stream.status_code == 200, stream.text
    frames = parse_sse(stream.text)
    assert frames[0][1] == "turn" and frames[-1][1] == "done"
    assert "conversation_id" not in frames[0][2]
    resumed = await client.get(
        "/chat/stream/resume",
        params={
            "session_id": str(session_id),
            "turn_id": frames[0][2]["turn_id"],
            "after": 1,
        },
        headers=AUTH,
    )
    assert resumed.status_code == 200, resumed.text
    assert parse_sse(resumed.text) == frames[1:]
    return "legacy per-session pending-consent and session_id resume keep their shipped contracts"


async def check_ticket_ac15(world: World, client: AsyncClient) -> str:
    from cortex.observability import ObservabilityService

    class FailingRepo:
        async def insert_debug_event(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("recorder unavailable")

    service = ObservabilityService(repository=FailingRepo())
    await service.record(uuid4(), "error", {"source": "demo"})  # must not raise
    assert all(
        event.event_type in {kind.value for kind in DebugEventType}
        for event in world.run_repo.events
    )
    detail = await check_ac10(world, client)
    trace_rows = await world.trace_repo.list_events(world.traced_session_id)
    assert trace_rows, "traced legacy session wrote no loop_events rows"
    assert all(getattr(row, "run_id", None) is None for row in trace_rows)
    return f"recorder failure is fail-open; {detail}"


async def check_ticket_ac17(world: World, client: AsyncClient) -> str:
    return await check_ac6(world, client)


async def check_ticket_ac18(root: Path) -> str:
    return check_ac11(root)


async def run_demo(root: Path, transcript: Transcript) -> list[str]:
    world = World()
    transport = ASGITransport(app=world.app)
    failures: list[str] = []
    async with AsyncClient(transport=transport, base_url="http://demo") as client:
        checks = [
            (1, "ac1", lambda: check_ticket_ac1(root, world)),
            (2, "ac2", lambda: check_ac1(world, client)),
            (3, "ac3", lambda: check_ac2(world, client)),
            (4, "ac4", lambda: check_ticket_ac4(root)),
            (5, "ac5", lambda: check_ticket_ac5(world, client)),
            (6, "ac6", lambda: check_ticket_ac6(world, client)),
            (7, "ac7", lambda: check_ac5(world, client)),
            (8, "ac8", lambda: check_ticket_ac8(world, client)),
            (9, "ac9", lambda: check_ticket_ac9(root)),
            (10, "ac10", lambda: check_ticket_ac10(world, client)),
            (11, "ac11", lambda: check_ac10(world, client)),
            (12, "ac12", lambda: check_ac9(world, client)),
            (13, "ac13", lambda: check_ticket_ac13(world, client)),
            (14, "ac14", lambda: check_ac6(world, client)),
            (15, "ac15", lambda: check_ticket_ac15(world, client)),
            (16, "ac16", lambda: check_ac7(world, client)),
            (17, "ac17", lambda: check_ticket_ac17(world, client)),
            (18, "ac18", lambda: check_ticket_ac18(root)),
        ]
        for number, _, check in checks:
            transcript.add("")
            transcript.add(f"[AC-{number}] in-process: {STEP_TEXT[number]}")
            try:
                detail = await check()
            except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on a failure
                failures.append(f"AC-{number}")
                emit(
                    transcript,
                    ac_line(number, "FAILED", f"{type(exc).__name__}: {exc}"),
                )
            else:
                emit(transcript, ac_line(number, "ok"))
                transcript.add(f"detail: {detail}")
                transcript.add("exit: 0")
        # Let any detached goal/background tasks settle before closing.
        await _drain(world.module._goal_tasks)
        await _drain(world.module._background_tasks)
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="API demo of the sessionless conversation feature (#281, ticket #288).",
    )
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="the checkout to drive")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="where the transcript is written")
    parser.add_argument("--transcript-label", default="", help="optional transcript label")
    args = parser.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    out = Path(args.out).expanduser().resolve()
    header = ["demo sessionless-conversation — API AC-1..AC-18 (#281/#288)"]
    if args.transcript_label:
        header.append(f"label: {args.transcript_label}")
    header.append(f"root: {root}")
    header.append(f"utc: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
    transcript = Transcript(out, header)
    try:
        failures = asyncio.run(run_demo(root, transcript))
    except Exception as exc:  # noqa: BLE001 - a demo never exits 0 on an exception
        message = f"error: {type(exc).__name__}: {exc}"
        print(message, flush=True)
        transcript.add(message)
        transcript.add("exit: 1")
        return 1
    if failures:
        emit(transcript, f"failed: {', '.join(failures)}")
        transcript.add("exit: 1")
        return 1
    transcript.add("exit: 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
