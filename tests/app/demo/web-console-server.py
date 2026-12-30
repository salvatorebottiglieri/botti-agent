#!/usr/bin/env python3
"""Standalone demo server for the web console (#290 / #294).

Runs the REAL FastAPI app (``cortex.api.main.create_api_app(get_settings())``)
under uvicorn with a fake in-memory asyncpg pool, a scripted reasoner inside a
fake execution module, a fake consent gate and in-memory thread/run
repositories. No Postgres, MQTT or LLM network is touched.

The demo script starts this file with ``--port``, ``--state-dir`` and
``--token``. Every HTTP request is appended to ``state/requests.jsonl`` (method,
path, query, body, auth presence and response status) so the demo can assert
that the browser never called ``/sessions*``, never sent ``session_id``, issued
only GETs to the debug endpoints and never re-POSTed a cut turn.

Run directly (normally only from tests/app/demo/web-console.mjs):

    .venv/bin/python tests/app/demo/web-console-server.py \
        --port 8123 --state-dir /tmp/web-console-demo --token ctx_demo_token
"""

from __future__ import annotations

import argparse
import asyncio
import atexit
import hashlib
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

#: Every settings environment name the real process might inherit; cleared so
#: the demo's own environment (and the state `.env`) is the only source.
_SETTINGS_ENV_VARS = (
    "CONFIG_FILE",
    "DATABASE_URL",
    "DB_POOL_MIN_SIZE",
    "DB_POOL_MAX_SIZE",
    "DB_POOL_TIMEOUT",
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_JUDGE_MODEL",
    "LLM_BASE_URL",
    "LLM_EMBEDDING_MODEL",
    "LLM_EMBEDDING_DIMENSIONS",
    "LLM_TIMEOUT",
    "LLM_EXTRA_HEADERS",
    "LLM_PRICING",
    "LLM_CIRCUIT_BREAKER_THRESHOLD",
    "LLM_CIRCUIT_BREAKER_TIMEOUT",
    "LLM_CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "CIRCUIT_BREAKER_THRESHOLD",
    "CIRCUIT_BREAKER_TIMEOUT",
    "CIRCUIT_BREAKER_HALF_OPEN_SUCCESSES",
    "MQTT_BROKER_URL",
    "MQTT_USERNAME",
    "MQTT_PASSWORD",
    "MQTT_CLIENT_ID_PREFIX",
    "MQTT_KEEPALIVE",
    "MQTT_RECONNECT_INTERVAL",
    "TRACE_SIDECAR_URL",
    "TRACE_SIDECAR_TIMEOUT_S",
    "TRACE_RETENTION_DAYS",
    "APP_HOST",
    "APP_PORT",
    "APP_RELOAD",
    "APP_WORKERS",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LOG_INCLUDE_TRACE_ID",
    "LEARNING_RESERVOIR_SIZE",
    "LEARNING_SPECTRAL_RADIUS",
    "LEARNING_INPUT_SCALE",
    "LEARNING_LEAK_RATE",
    "LEARNING_RIDGE_LAMBDA",
    "TOOLS_ALLOW",
    "SAFETY_STORE_DIR",
    "SAFETY_BACKUP_RETENTION",
    "SAFETY_BACKUP_ON_MIGRATION",
    "SAFETY_REQUIRE_BACKUP_BEFORE_MIGRATION",
    "SAFETY_SNAPSHOT_ENABLED",
    "SAFETY_SHELL_GUARD",
    "ACCESS_ENABLED",
    "ACCESS_SOCKET",
    "ACCESS_BASE_URL",
    "ACCESS_TOKEN_FILE",
    "ACCESS_TIMEOUT_SECONDS",
    "ACCESS_CONSENT_TTL_SECONDS",
)

CONFIG_TEXT = """# Cortex host configuration — web console demo (#290 / #294).
# Precedence (ADR-0019): environment > this file > .env > defaults.

database:
  url: "postgresql://cortex:demo-password@localhost:5433/cortex"

llm:
  timeout: 60

observability:
  hidden_transcript_retention_days: 30
  debug_event_retention_days: 7
"""

CONVERSATION_ID = UUID("00000000-0000-0000-0000-000000000001")
MAIN_THREAD_ID = UUID("11111111-1111-4111-8111-111111111111")
TOPIC_THREAD_ID = UUID("22222222-2222-4222-8222-222222222222")
GOAL_THREAD_ID = UUID("33333333-3333-4333-8333-333333333333")
BACKGROUND_THREAD_ID = UUID("44444444-4444-4444-8444-444444444444")
LEGACY_THREAD_ID = UUID("55555555-5555-4555-8555-555555555555")
CREATED_THREAD_ID = UUID("66666666-6666-4666-8666-666666666666")
LIVE_THREAD_ID = UUID("77777777-7777-4777-8777-777777777777")

MAIN_RUN_ID = UUID("a0000000-0000-4000-8000-000000000001")
GOAL_RUN_MAIN_ID = UUID("a0000000-0000-4000-8000-000000000002")
GOAL_RUN_OLD_ID = UUID("a0000000-0000-4000-8000-000000000003")
BACKGROUND_RUN_LIVE_ID = UUID("a0000000-0000-4000-8000-000000000004")
TOPIC_RUN_ID = UUID("a0000000-0000-4000-8000-000000000005")
LEGACY_RUN_ID = UUID("a0000000-0000-4000-8000-000000000006")

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


def prepare_state(state: Path) -> None:
    """Create the state dir artifacts (config, safety store, requests log)."""
    (state / "config").mkdir(parents=True, exist_ok=True)
    (state / "safety").mkdir(parents=True, exist_ok=True)
    config_path = state / "config" / "config.yaml"
    config_path.write_text(CONFIG_TEXT, encoding="utf-8")
    past = time.time() - 3600
    os.utime(config_path, (past, past))
    (state / "requests.jsonl").write_text("", encoding="utf-8")


def configure_env(state: Path) -> None:
    """Set the demo environment before importing any cortex settings module."""
    for name in _SETTINGS_ENV_VARS:
        os.environ.pop(name, None)
    os.environ["CONFIG_FILE"] = str(state / "config" / "config.yaml")
    os.environ["SAFETY_STORE_DIR"] = str(state / "safety")
    os.environ["LLM_API_KEY"] = "demo-secret-key"
    os.environ["LLM_MODEL"] = "demo-model"
    os.environ["TRACE_SIDECAR_URL"] = "http://127.0.0.1:1"
    os.environ["TRACE_SIDECAR_TIMEOUT_S"] = "0.2"


class RequestLogMiddleware:
    """Append every HTTP request to a JSONL file for the demo's assertions."""

    def __init__(self, app: Any, log_path: str) -> None:
        self.app = app
        self.log_path = Path(log_path)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        chunks: list[bytes] = []
        status = 0

        async def wrapped_receive() -> dict[str, Any]:
            message = await receive()
            if message.get("type") == "http.request":
                chunks.append(message.get("body", b""))
            return message

        async def wrapped_send(message: dict[str, Any]) -> None:
            nonlocal status
            if message.get("type") == "http.response.start":
                status = int(message.get("status", 0))
            await send(message)

        try:
            await self.app(scope, wrapped_receive, wrapped_send)
        finally:
            raw = b"".join(chunks)
            try:
                body: Any = raw.decode("utf-8") if raw else None
                if body is not None:
                    try:
                        body = json.loads(body)
                    except json.JSONDecodeError:
                        pass
            except UnicodeDecodeError:
                body = f"<{len(raw)} bytes>"
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            entry = {
                "method": scope.get("method", ""),
                "path": scope.get("path", ""),
                "query": scope.get("query_string", b"").decode("latin-1"),
                "body": body,
                "has_auth": "authorization" in headers,
                "status": status,
            }
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")


def _normalize(query: str) -> str:
    return " ".join(query.upper().split())


class FakePool:
    """In-memory asyncpg-pool stand-in: token validation fallback answers None."""

    def __init__(self) -> None:
        self._queries: list[str] = []

    async def fetchval(self, query: str, *args: Any) -> Any:
        self._queries.append(query)
        return 1 if _normalize(query) == "SELECT 1" else None

    async def fetchrow(self, query: str, *args: Any) -> dict[str, Any] | None:
        self._queries.append(query)
        return None

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self._queries.append(query)
        return []

    async def execute(self, query: str, *args: Any) -> str:
        self._queries.append(query)
        return "OK"

    def acquire(self) -> _Acquire:
        return _Acquire(self)

    def get_min_size(self) -> int:
        return 1

    def get_max_size(self) -> int:
        return 10

    def get_size(self) -> int:
        return 1


class _Acquire:
    def __init__(self, pool: FakePool) -> None:
        self._pool = pool

    async def __aenter__(self) -> FakePool:
        return self._pool

    async def __aexit__(self, *exc: Any) -> bool:
        return False


def build_app(args: argparse.Namespace, state: Path) -> Any:
    """Import cortex after env/cwd are fixed and build the demo app."""
    import cortex.api.auth as auth
    from cortex.api.dependencies import set_app_state
    from cortex.api.main import create_api_app
    from cortex.config.loader import get_settings
    from cortex.execution import NoResumableTurn, TurnBuffer, TurnStream
    from cortex.observability import DebugEvent, Run, RunKind, RunStatus
    from cortex.sessions.models import (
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
    from cortex.shared.access import CONSENT_OPTIONS
    from cortex.tools.access_client import PendingConsent
    from cortex.tools.interfaces import ToolCall

    token_hash = hashlib.sha256(args.token.encode()).hexdigest()
    auth._token_cache.clear()
    auth._token_cache[token_hash] = {"id": "demo-token", "name": "demo"}
    auth._cache_initialized = True

    # ─── thread + conversation repository ───────────────────────────────────

    def _thread(
        thread_id: UUID,
        kind: ThreadKind,
        *,
        title: str,
        summary: str | None,
        thread_state: SessionState,
        last_activity_at: datetime,
    ) -> Session:
        return Session(
            id=thread_id,
            conversation_id=CONVERSATION_ID,
            kind=kind,
            title=title,
            summary=summary,
            state=thread_state,
            created_at=last_activity_at - timedelta(hours=2),
            last_activity_at=last_activity_at,
        )

    def _message(
        thread_id: UUID,
        content: str,
        *,
        role: MessageRole = MessageRole.USER,
        run_id: UUID | None = None,
        created_at: datetime = NOW,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
    ) -> Message:
        return Message(
            id=uuid4(),
            session_id=thread_id,
            role=role,
            content=content,
            run_id=run_id,
            created_at=created_at,
            tool_calls=tool_calls,
            tool_call_id=tool_call_id,
        )

    threads: list[Session] = [
        _thread(
            MAIN_THREAD_ID,
            ThreadKind.MAIN,
            title="Main thread",
            summary="The one visible conversation",
            thread_state=SessionState.ACTIVE,
            last_activity_at=NOW,
        ),
        _thread(
            TOPIC_THREAD_ID,
            ThreadKind.TOPIC,
            title="Travel plans",
            summary="Trip planning topic",
            thread_state=SessionState.ACTIVE,
            last_activity_at=NOW - timedelta(seconds=30),
        ),
        _thread(
            GOAL_THREAD_ID,
            ThreadKind.GOAL,
            title="Audit billing",
            summary="Goal about billing",
            thread_state=SessionState.ACTIVE,
            last_activity_at=NOW - timedelta(seconds=60),
        ),
        _thread(
            BACKGROUND_THREAD_ID,
            ThreadKind.BACKGROUND,
            title="Sync notes",
            summary="Background sync",
            thread_state=SessionState.IDLE,
            last_activity_at=NOW - timedelta(seconds=90),
        ),
        _thread(
            LEGACY_THREAD_ID,
            ThreadKind.LEGACY,
            title="Old session",
            summary="Legacy session kept compatible",
            thread_state=SessionState.ENDED,
            last_activity_at=NOW - timedelta(seconds=120),
        ),
        _thread(
            CREATED_THREAD_ID,
            ThreadKind.TOPIC,
            title="Queued topic",
            summary="Queued topic not started",
            thread_state=SessionState.CREATED,
            last_activity_at=NOW - timedelta(seconds=150),
        ),
        _thread(
            LIVE_THREAD_ID,
            ThreadKind.BACKGROUND,
            title="Live background job",
            summary="Running background job",
            thread_state=SessionState.ACTIVE,
            last_activity_at=NOW - timedelta(seconds=180),
        ),
    ]
    filler_kinds = [
        ThreadKind.TOPIC,
        ThreadKind.GOAL,
        ThreadKind.BACKGROUND,
        ThreadKind.LEGACY,
        ThreadKind.MAIN,
    ]
    filler_states = [
        SessionState.ACTIVE,
        SessionState.IDLE,
        SessionState.ENDED,
        SessionState.CREATED,
    ]
    for index in range(53):
        threads.append(
            _thread(
                UUID(int=2000 + index),
                filler_kinds[index % len(filler_kinds)],
                title=f"Filler thread {index:02d}",
                summary=f"Filler summary {index:02d}",
                thread_state=filler_states[index % len(filler_states)],
                last_activity_at=NOW - timedelta(seconds=300 + index * 30),
            )
        )

    thread_messages: dict[UUID, list[Message]] = {thread.id: [] for thread in threads}
    thread_messages[MAIN_THREAD_ID] = [
        _message(
            MAIN_THREAD_ID,
            "Main thread internal note",
            role=MessageRole.ASSISTANT,
            run_id=MAIN_RUN_ID,
            created_at=NOW,
        )
    ]
    thread_messages[TOPIC_THREAD_ID] = [
        _message(
            TOPIC_THREAD_ID,
            "hidden topic transcript about flights and hotels",
            role=MessageRole.ASSISTANT,
            run_id=TOPIC_RUN_ID,
            created_at=NOW - timedelta(seconds=30),
        )
    ]
    goal_messages: list[Message] = []
    for index in range(55):
        content = f"older hidden goal note {index:02d}"
        if index == 50:
            content = "hidden goal transcript: reconcile invoices with the ledger"
        elif index == 54:
            content = "hidden goal transcript: final billing audit report"
        goal_messages.append(
            _message(
                GOAL_THREAD_ID,
                content,
                role=(
                    MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT
                ),
                run_id=GOAL_RUN_MAIN_ID if index >= 40 else GOAL_RUN_OLD_ID,
                created_at=NOW - timedelta(minutes=30) + timedelta(seconds=index),
                tool_calls=(
                    [{"id": "call_goal_1", "name": "file_read", "arguments": {}}]
                    if index == 54
                    else None
                ),
                tool_call_id="call_goal_1" if index == 53 else None,
            )
        )
    thread_messages[GOAL_THREAD_ID] = goal_messages
    thread_messages[BACKGROUND_THREAD_ID] = [
        _message(
            BACKGROUND_THREAD_ID,
            "hidden background transcript: sync details",
            role=MessageRole.ASSISTANT,
            created_at=NOW - timedelta(seconds=90),
        )
    ]
    thread_messages[LEGACY_THREAD_ID] = [
        _message(
            LEGACY_THREAD_ID,
            "legacy transcript: old session kept compatible",
            role=MessageRole.USER,
            run_id=LEGACY_RUN_ID,
            created_at=NOW - timedelta(seconds=120),
        )
    ]
    thread_messages[LIVE_THREAD_ID] = [
        _message(
            LIVE_THREAD_ID,
            "hidden background transcript: live job output",
            role=MessageRole.ASSISTANT,
            run_id=BACKGROUND_RUN_LIVE_ID,
            created_at=NOW - timedelta(seconds=180),
        )
    ]
    for index in range(53):
        thread_id = UUID(int=2000 + index)
        thread_messages[thread_id] = [
            _message(
                thread_id,
                f"filler message {index:02d}",
                role=MessageRole.ASSISTANT,
                created_at=NOW - timedelta(seconds=300 + index * 30),
            )
        ]
    threads_by_id = {thread.id: thread for thread in threads}

    def _refresh_counts() -> None:
        for thread in threads:
            thread.message_count = len(thread_messages.get(thread.id, []))

    conversation = Conversation(
        id=CONVERSATION_ID,
        title="Cortex",
        created_at=NOW - timedelta(hours=2),
    )
    conversation_turns: list[ConversationTurn] = []
    for index in range(48):
        started = NOW - timedelta(minutes=100 - index)
        content = f"Conversation turn {index:02d}: hello from the owner"
        if index == 10:
            content = "Long content: " + ("x" * 2400)
        run_id = MAIN_RUN_ID if index in (3, 4) else UUID(int=5000 + index)
        conversation_turns.append(
            ConversationTurn(
                thread_id=MAIN_THREAD_ID,
                run_id=run_id,
                thread_kind=ThreadKind.MAIN,
                started_at=started,
                messages=[
                    ConversationMessage(
                        id=uuid4(),
                        role=MessageRole.USER,
                        content=content,
                        created_at=started,
                    ),
                    ConversationMessage(
                        id=uuid4(),
                        role=MessageRole.ASSISTANT,
                        content=f"Reply {index:02d} from Cortex",
                        created_at=started + timedelta(seconds=1),
                    ),
                ],
            )
        )
    for index in range(2):
        started = NOW - timedelta(minutes=130 - index)
        conversation_turns.append(
            ConversationTurn(
                thread_id=MAIN_THREAD_ID,
                run_id=UUID(int=5100 + index),
                thread_kind=ThreadKind.MAIN,
                started_at=started,
                messages=[
                    ConversationMessage(
                        id=uuid4(),
                        role=MessageRole.USER,
                        content=f"Older turn {index + 1}: earlier conversation",
                        created_at=started,
                    )
                ],
            )
        )
    conversation_turns.append(
        ConversationTurn(
            thread_id=TOPIC_THREAD_ID,
            run_id=TOPIC_RUN_ID,
            thread_kind=ThreadKind.TOPIC,
            started_at=NOW - timedelta(minutes=20),
            messages=[
                ConversationMessage(
                    id=uuid4(),
                    role=MessageRole.ASSISTANT,
                    content="Topic turn visible in the conversation",
                    created_at=NOW - timedelta(minutes=20),
                )
            ],
        )
    )
    conversation_turns.append(
        ConversationTurn(
            thread_id=LEGACY_THREAD_ID,
            run_id=LEGACY_RUN_ID,
            thread_kind=ThreadKind.LEGACY,
            started_at=NOW - timedelta(minutes=10),
            messages=[
                ConversationMessage(
                    id=uuid4(),
                    role=MessageRole.ASSISTANT,
                    content="Legacy turn visible in the conversation",
                    created_at=NOW - timedelta(minutes=10),
                )
            ],
        )
    )

    class DemoThreadRepository:
        async def get_default_conversation(self) -> Conversation:
            return conversation

        async def conversation_turns(
            self,
            conversation_id: UUID,
            *,
            limit: int = 50,
            before: datetime | None = None,
        ) -> ConversationPage:
            ordered = sorted(
                conversation_turns, key=lambda turn: (turn.started_at, str(turn.thread_id))
            )
            eligible = [
                turn
                for turn in ordered
                if before is None or turn.started_at < before
            ]
            page = eligible[-limit:]
            has_more = len(eligible) > limit
            next_before = page[0].started_at if has_more and page else None
            return ConversationPage(
                conversation=conversation,
                turns=page,
                next_before=next_before,
            )

        async def search_threads(
            self,
            *,
            q: str | None = None,
            kind: str | None = None,
            state: str | None = None,
            limit: int = 50,
            before: datetime | None = None,
        ) -> ThreadPage:
            _refresh_counts()
            matches: list[Session] = []
            for thread in threads:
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
                            *(
                                message.content
                                for message in thread_messages.get(thread.id, [])
                            ),
                        ]
                    ).lower()
                    if needle not in haystack:
                        continue
                matches.append(thread)
            matches.sort(
                key=lambda item: (item.last_activity_at, str(item.id)), reverse=True
            )
            has_more = len(matches) > limit
            page = matches[:limit]
            return ThreadPage(
                items=page,
                next_before=page[-1].last_activity_at if has_more and page else None,
            )

        async def get_thread_by_id(self, thread_id: UUID) -> Session | None:
            _refresh_counts()
            return threads_by_id.get(thread_id)

        async def list_thread_messages(
            self,
            thread_id: UUID,
            *,
            limit: int = 50,
            before: datetime | None = None,
        ) -> list[Message]:
            rows = [
                message
                for message in thread_messages.get(thread_id, [])
                if before is None or message.created_at < before
            ]
            rows.sort(key=lambda message: (message.created_at, str(message.id)))
            return rows[-limit:]

        async def list_interactive_threads(
            self, conversation_id: UUID
        ) -> list[Session]:
            return [
                thread
                for thread in threads
                if thread.kind in (ThreadKind.MAIN, ThreadKind.TOPIC, ThreadKind.LEGACY)
            ]

        async def list_threads(self, conversation_id: UUID) -> list[Session]:
            return list(threads)

        async def latest_run_id(self, thread_id: UUID) -> UUID | None:
            if thread_id == MAIN_THREAD_ID:
                return MAIN_RUN_ID
            if thread_id == GOAL_THREAD_ID:
                return GOAL_RUN_MAIN_ID
            if thread_id == LIVE_THREAD_ID:
                return BACKGROUND_RUN_LIVE_ID
            return None

    # ─── run + debug event repository ───────────────────────────────────────

    runs: dict[UUID, Run] = {}
    events: dict[UUID, list[DebugEvent]] = {}

    def _run(
        run_id: UUID,
        *,
        thread_id: UUID,
        kind: RunKind,
        status: RunStatus,
        started_at: datetime,
        ended_at: datetime | None = None,
        stop_reason: str | None = "responded",
        latency_ms: int | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        error: str | None = None,
        goal_id: UUID | None = None,
    ) -> Run:
        total = prompt_tokens + completion_tokens
        run = Run(
            id=run_id,
            conversation_id=CONVERSATION_ID,
            thread_id=thread_id,
            kind=kind,
            status=status,
            stop_reason=stop_reason,
            goal_id=goal_id,
            started_at=started_at,
            ended_at=ended_at,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total,
            error=error,
            created_at=started_at,
        )
        runs[run_id] = run
        events.setdefault(run_id, [])
        return run

    _run(
        MAIN_RUN_ID,
        thread_id=MAIN_THREAD_ID,
        kind=RunKind.CHAT,
        status=RunStatus.COMPLETED,
        started_at=NOW - timedelta(seconds=20),
        ended_at=NOW - timedelta(seconds=10),
        stop_reason="responded",
        latency_ms=800,
        prompt_tokens=12,
        completion_tokens=8,
    )
    _run(
        GOAL_RUN_MAIN_ID,
        thread_id=GOAL_THREAD_ID,
        kind=RunKind.GOAL,
        status=RunStatus.COMPLETED,
        started_at=NOW - timedelta(minutes=2),
        ended_at=NOW - timedelta(minutes=1),
        stop_reason="responded",
        latency_ms=1234,
        prompt_tokens=10,
        completion_tokens=20,
        goal_id=UUID("b0000000-0000-4000-8000-000000000001"),
    )
    _run(
        GOAL_RUN_OLD_ID,
        thread_id=GOAL_THREAD_ID,
        kind=RunKind.GOAL,
        status=RunStatus.FAILED,
        started_at=NOW - timedelta(minutes=10),
        ended_at=NOW - timedelta(minutes=9),
        stop_reason="error",
        latency_ms=400,
        prompt_tokens=4,
        completion_tokens=2,
        error="goal exploded",
        goal_id=UUID("b0000000-0000-4000-8000-000000000002"),
    )
    _run(
        BACKGROUND_RUN_LIVE_ID,
        thread_id=LIVE_THREAD_ID,
        kind=RunKind.BACKGROUND,
        status=RunStatus.RUNNING,
        started_at=NOW - timedelta(seconds=180),
        stop_reason=None,
        latency_ms=None,
        prompt_tokens=3,
        completion_tokens=0,
    )
    _run(
        TOPIC_RUN_ID,
        thread_id=TOPIC_THREAD_ID,
        kind=RunKind.CHAT,
        status=RunStatus.COMPLETED,
        started_at=NOW - timedelta(minutes=20),
        ended_at=NOW - timedelta(minutes=19),
        stop_reason="responded",
        latency_ms=600,
        prompt_tokens=5,
        completion_tokens=5,
    )
    _run(
        LEGACY_RUN_ID,
        thread_id=LEGACY_THREAD_ID,
        kind=RunKind.CHAT,
        status=RunStatus.COMPLETED,
        started_at=NOW - timedelta(minutes=10),
        ended_at=NOW - timedelta(minutes=9),
        stop_reason="responded",
        latency_ms=500,
        prompt_tokens=2,
        completion_tokens=2,
    )

    event_id = 0

    def _event(
        run_id: UUID,
        seq: int,
        event_type: str,
        payload: dict[str, Any],
        *,
        created_at: datetime | None = None,
    ) -> DebugEvent:
        nonlocal event_id
        event_id += 1
        run = runs[run_id]
        event = DebugEvent(
            id=event_id,
            run_id=run_id,
            conversation_id=CONVERSATION_ID,
            thread_id=run.thread_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
            created_at=created_at or (run.started_at or NOW),
        )
        events.setdefault(run_id, []).append(event)
        return event

    goal_event_start = NOW - timedelta(minutes=2)
    goal_payloads: list[tuple[str, dict[str, Any]]] = [
        (
            "run_started",
            {
                "kind": "goal",
                "status": "running",
                "goal_id": str(UUID("b0000000-0000-4000-8000-000000000001")),
            },
        ),
        (
            "thread_routed",
            {
                "source_thread_id": str(MAIN_THREAD_ID),
                "target_thread_id": str(GOAL_THREAD_ID),
                "reason": "goal_owner",
                "created_thread": False,
                "degraded": False,
            },
        ),
        (
            "context_assembled",
            {
                "blocks": [
                    {"name": "system", "count": 1, "truncated": False},
                    {
                        "name": "memory",
                        "count": 5,
                        "truncated": True,
                        "drop_reason": "budget_exceeded",
                    },
                    {
                        "name": "history",
                        "count": 12,
                        "truncated": True,
                        "drop_reason": "window_exceeded",
                    },
                ],
                "degraded_dimensions": ["memory"],
            },
        ),
        (
            "prompt",
            {
                "model": "demo-model",
                "messages": [
                    {
                        "role": "system",
                        "content": "You are Cortex. <img src=x onerror=alert(1)>",
                    },
                    {"role": "user", "content": "Audit the billing ledger"},
                ],
                "tools": ["file_read", "shell"],
                "system_context": ["rules"],
            },
        ),
        (
            "model_response",
            {
                "decision": "execute_tools",
                "text": "Let me read the ledger.",
                "reasoning": "The goal needs the billing file.",
                "model": "demo-model",
                "latency_ms": 120,
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                "tool_calls": [
                    {
                        "id": "call_demo_1",
                        "name": "file_read",
                        "arguments": {"path": "README.md"},
                    }
                ],
                "stop_reason": "tool_calls",
            },
        ),
        (
            "tool_start",
            {
                "tool_name": "file_read",
                "tool_call_id": "call_demo_1",
                "arguments": {"path": "README.md"},
            },
        ),
        (
            "tool_done",
            {
                "tool_name": "file_read",
                "tool_call_id": "call_demo_1",
                "success": True,
                "output": "README contents",
                "error": None,
                "execution_time_ms": 42,
            },
        ),
        (
            "consent_requested",
            {
                "tool_name": "file_write",
                "tool_call_id": "call_demo_2",
                "question": "Allow writing notes.txt?",
                "options": list(CONSENT_OPTIONS),
            },
        ),
        (
            "consent_resolved",
            {"answer": "approve", "tool_name": "file_write"},
        ),
        (
            "thread_summary_updated",
            {"chars": 120, "summary_through_message_id": "msg-123"},
        ),
        (
            "error",
            {"code": "demo_warning", "error": "non-fatal demo error", "message": "non-fatal demo error"},
        ),
        (
            "run_finished",
            {
                "status": "completed",
                "stop_reason": "responded",
                "latency_ms": 1234,
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            },
        ),
    ]
    for index, (event_type, payload) in enumerate(goal_payloads, start=1):
        _event(
            GOAL_RUN_MAIN_ID,
            index,
            event_type,
            payload,
            created_at=goal_event_start + timedelta(seconds=index),
        )
    _event(
        GOAL_RUN_OLD_ID,
        1,
        "run_started",
        {"kind": "goal", "status": "running"},
        created_at=NOW - timedelta(minutes=10),
    )
    _event(
        GOAL_RUN_OLD_ID,
        2,
        "error",
        {"code": "goal_error", "error": "goal exploded"},
        created_at=NOW - timedelta(minutes=10) + timedelta(seconds=1),
    )
    _event(
        GOAL_RUN_OLD_ID,
        3,
        "run_finished",
        {"status": "failed", "stop_reason": "error", "error": "goal exploded"},
        created_at=NOW - timedelta(minutes=9),
    )
    _event(
        MAIN_RUN_ID,
        1,
        "run_started",
        {"kind": "chat", "status": "running"},
        created_at=NOW - timedelta(seconds=20),
    )
    _event(
        BACKGROUND_RUN_LIVE_ID,
        1,
        "run_started",
        {"kind": "background", "status": "running"},
        created_at=NOW - timedelta(seconds=180),
    )
    for run_id in (TOPIC_RUN_ID, LEGACY_RUN_ID):
        _event(
            run_id,
            1,
            "run_started",
            {"kind": "chat", "status": "running"},
            created_at=runs[run_id].started_at or NOW,
        )
        _event(
            run_id,
            2,
            "run_finished",
            {"status": "completed", "stop_reason": "responded", "latency_ms": 500},
            created_at=runs[run_id].ended_at or NOW,
        )

    class DemoRunRepository:
        async def get_run(self, run_id: UUID) -> Run | None:
            return runs.get(run_id)

        async def list_runs(
            self,
            thread_id: UUID | None = None,
            *,
            conversation_id: UUID | None = None,
            limit: int = 50,
        ) -> list[Run]:
            matches = [
                run
                for run in runs.values()
                if (thread_id is None or run.thread_id == thread_id)
                and (conversation_id is None or run.conversation_id == conversation_id)
            ]
            matches.sort(
                key=lambda run: (run.created_at, str(run.id)), reverse=True
            )
            return matches[:limit]

        async def count_runs_for_thread(self, thread_id: UUID) -> int:
            return sum(1 for run in runs.values() if run.thread_id == thread_id)

        async def list_debug_events(
            self,
            run_id: UUID,
            *,
            after_seq: int = 0,
            limit: int = 500,
        ) -> list[DebugEvent]:
            if run_id == BACKGROUND_RUN_LIVE_ID:
                run = runs[run_id]
                if after_seq == 0:
                    return [event for event in events[run_id] if event.seq > 0]
                if after_seq >= 1 and run.status == RunStatus.RUNNING:
                    run.status = RunStatus.COMPLETED
                    run.stop_reason = "responded"
                    run.latency_ms = 500
                    run.completion_tokens = 7
                    run.total_tokens = run.prompt_tokens + 7
                    run.ended_at = datetime.now(UTC)
                    finish = _event(
                        run_id,
                        2,
                        "run_finished",
                        {
                            "status": "completed",
                            "stop_reason": "responded",
                            "latency_ms": 500,
                            "usage": {
                                "prompt_tokens": run.prompt_tokens,
                                "completion_tokens": 7,
                                "total_tokens": run.total_tokens,
                            },
                        },
                        created_at=run.ended_at,
                    )
                    return [finish]
                return []
            rows = sorted(
                (event for event in events.get(run_id, []) if event.seq > after_seq),
                key=lambda event: event.seq,
            )
            return rows[:limit]

    # ─── consent gate ───────────────────────────────────────────────────────

    class DemoConsentGate:
        def __init__(self) -> None:
            self.pending: dict[UUID, PendingConsent] = {
                MAIN_THREAD_ID: PendingConsent(
                    session_id=MAIN_THREAD_ID,
                    call=ToolCall(
                        id="call_pending_1",
                        name="file_write",
                        arguments={"path": "pending.txt"},
                    ),
                    question="Allow writing pending.txt?",
                    expires_at=time.time() + 900,
                )
            }

        def pending_consent(self, session_id: UUID) -> PendingConsent | None:
            return self.pending.get(session_id)

        async def resolve_consent(self, session_id: UUID, decision: Any) -> Any:
            self.pending.pop(session_id, None)
            return None

        def clear(self, session_id: UUID) -> None:
            self.pending.pop(session_id, None)

    consent_gate = DemoConsentGate()

    # ─── scripted execution module ──────────────────────────────────────────

    class ScriptedExecutionModule:
        def __init__(self) -> None:
            self.buffer = TurnBuffer()
            self.tasks: set[asyncio.Task[None]] = set()
            self.attempts: dict[str, int] = {}
            self.calls: list[str] = []

        def _markdown_answer(self) -> str:
            return (
                "# Heading One\n\n"
                "## Heading Two\n\n"
                "### Heading Three\n\n"
                "Paragraph with **bold**, *italic*, `inline code`, a "
                "[safe link](https://example.com), a "
                "[mail link](mailto:owner@example.com), and an unsafe "
                "[bad link](javascript:alert(1)).\n\n"
                "- alpha\n- beta\n\n"
                "1. first\n2. second\n\n"
                "> quoted line\n\n"
                "```js\nconst value = 1;\n```\n\n"
                "Literal <img src=x onerror=alert(1)> and <script>alert(1)</script> "
                "and **unterminated"
            )

        def _frames(self, message: str) -> list[tuple[str, dict[str, Any], int]]:
            self.attempts[message] = self.attempts.get(message, 0) + 1
            attempt = self.attempts[message]
            if message == "Explain the run":
                answer = "## Summary\n\nHere is **bold** text."
                return [
                    ("thinking", {"message": "Planning the answer"}, 120),
                    ("text", {"delta": answer}, 180),
                    ("tool_start", {"tool_name": "file_read", "tool_call_id": "call_demo_1"}, 150),
                    (
                        "tool_done",
                        {
                            "tool_name": "file_read",
                            "tool_call_id": "call_demo_1",
                            "success": True,
                            "output": "README contents",
                            "error": None,
                            "execution_time_ms": 42,
                        },
                        600,
                    ),
                    (
                        "tool_done",
                        {
                            "tool_name": "ghost",
                            "tool_call_id": "call_orphan",
                            "success": True,
                            "output": "should drop",
                            "error": None,
                            "execution_time_ms": 1,
                        },
                        60,
                    ),
                    (
                        "tool_start",
                        {"tool_name": "shell", "tool_call_id": "call_unmatched"},
                        60,
                    ),
                    (
                        "done",
                        {
                            "final_message": answer,
                            "tool_calls": ["file_read", "shell"],
                            "iterations": 2,
                        },
                        180,
                    ),
                ]
            if message == "needs consent":
                return [
                    ("thinking", {"message": "Checking permission"}, 100),
                    (
                        "consent_requested",
                        {
                            "tool_name": "file_write",
                            "tool_call_id": "call_consent_2",
                            "question": "Allow writing notes.txt?",
                            "options": list(CONSENT_OPTIONS),
                        },
                        180,
                    ),
                    (
                        "done",
                        {
                            "final_message": "Waiting for your consent.",
                            "tool_calls": [],
                            "iterations": 1,
                        },
                        450,
                    ),
                ]
            if message == "approve for this session":
                consent_gate.clear(MAIN_THREAD_ID)
                text = "Consent received: approve for this session"
                return [
                    ("thinking", {"message": "Consent accepted"}, 100),
                    ("text", {"delta": text}, 100),
                    ("done", {"final_message": text, "tool_calls": [], "iterations": 1}, 100),
                ]
            if message == "deny":
                text = "Denied — nothing executed."
                return [
                    ("text", {"delta": text}, 100),
                    ("done", {"final_message": text, "tool_calls": [], "iterations": 1}, 100),
                ]
            if message == "Ask me":
                question = "Which file should I open?"
                return [
                    (
                        "ask_user",
                        {
                            "question": question,
                            "options": ["notes.txt", "todo.txt"],
                        },
                        180,
                    ),
                    (
                        "done",
                        {
                            "final_message": question,
                            "tool_calls": [],
                            "iterations": 1,
                        },
                        450,
                    ),
                ]
            if message in ("notes.txt", "custom.txt"):
                text = f"Opened {message}."
                return [
                    ("text", {"delta": text}, 100),
                    ("done", {"final_message": text, "tool_calls": [], "iterations": 1}, 100),
                ]
            if message == "Ask again":
                question = "Which file should I open?"
                return [
                    (
                        "ask_user",
                        {
                            "question": question,
                            "options": ["notes.txt", "todo.txt"],
                        },
                        180,
                    ),
                    (
                        "done",
                        {
                            "final_message": question,
                            "tool_calls": [],
                            "iterations": 1,
                        },
                        300,
                    ),
                ]
            if message == "fail please":
                if attempt == 1:
                    return [
                        ("thinking", {"message": "Calling the model"}, 120),
                        (
                            "error",
                            {
                                "error": "Upstream model failed",
                                "code": "provider_error",
                            },
                            150,
                        ),
                    ]
                text = "Recovered after retry"
                return [
                    ("thinking", {"message": "Retrying the model"}, 100),
                    ("text", {"delta": text}, 100),
                    ("done", {"final_message": text, "tool_calls": [], "iterations": 1}, 100),
                ]
            if message == "cut connection":
                return [
                    ("thinking", {"message": "Working before the cut"}, 150),
                    ("text", {"delta": "Partial answer before the cut."}, 250),
                    (
                        "tool_start",
                        {"tool_name": "file_read", "tool_call_id": "call_resume_1"},
                        250,
                    ),
                    (
                        "tool_done",
                        {
                            "tool_name": "file_read",
                            "tool_call_id": "call_resume_1",
                            "success": True,
                            "output": "resumed output",
                            "error": None,
                            "execution_time_ms": 77,
                        },
                        150,
                    ),
                    ("text", {"delta": "Final answer after resume."}, 150),
                    (
                        "done",
                        {
                            "final_message": "Final answer after resume.",
                            "tool_calls": ["file_read"],
                            "iterations": 1,
                        },
                        150,
                    ),
                ]
            if message == "markdown":
                return [
                    ("text", {"delta": self._markdown_answer()}, 100),
                    ("done", {"final_message": "", "tool_calls": [], "iterations": 1}, 100),
                ]
            text = f"Echo: {message}"
            return [
                ("thinking", {"message": "Thinking about it"}, 80),
                ("text", {"delta": text}, 100),
                ("done", {"final_message": text, "tool_calls": [], "iterations": 1}, 100),
            ]

        async def start_sessionless_turn(
            self,
            *,
            user_message: str,
            conversation_id: UUID | None = None,
            max_iterations: int | None = None,
            stream: bool = True,
            trace_enabled: bool = False,
            on_done: Any = None,
        ) -> TurnStream:
            self.calls.append(user_message)
            run_id = uuid4()
            turn_id = self.buffer.open(
                MAIN_THREAD_ID,
                user_message,
                conversation_id=CONVERSATION_ID,
                thread_id=MAIN_THREAD_ID,
                run_id=run_id,
            )
            frames = self._frames(user_message)
            task = asyncio.create_task(self._run_script(turn_id, frames))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            return TurnStream(
                turn_id=turn_id,
                frames=self.buffer.follow(MAIN_THREAD_ID, turn_id, 0),
                session_id=MAIN_THREAD_ID,
                conversation_id=CONVERSATION_ID,
                thread_id=MAIN_THREAD_ID,
                run_id=run_id,
            )

        async def _run_script(
            self, turn_id: str, frames: list[tuple[str, dict[str, Any], int]]
        ) -> None:
            for event, data, delay_ms in frames:
                await asyncio.sleep(delay_ms / 1000)
                self.buffer.append(turn_id, event, data)
                if event in ("done", "error"):
                    self.buffer.complete(turn_id)
                    return
            self.buffer.complete(turn_id)

        def resume_turn(
            self,
            session_id: UUID | None = None,
            turn_id: str = "",
            after: int = 0,
        ) -> TurnStream:
            if session_id is None:
                session_id = self.buffer.session_for_turn(turn_id)
                if session_id is None:
                    raise NoResumableTurn(f"No resumable turn {turn_id}")
            return TurnStream(
                turn_id=turn_id,
                frames=self.buffer.follow(session_id, turn_id, after),
                session_id=session_id,
            )

    class FakeRuleService:
        async def list_active(self) -> list[Any]:
            return []

    class FakeFeedbackQueue:
        async def enqueue(self, item: Any) -> Any:
            return item

        async def list_pending(self, limit: int = 10) -> list[Any]:
            return []

        async def mark_attributed(self, feedback_id: UUID, now: datetime) -> None:
            return None

        async def drop_stale(self, cutoff: datetime) -> int:
            return 0

    class FakeInteractionService:
        async def get_session(self, session_id: UUID) -> Any:
            return None

        async def get_or_create_session(self, session_id: UUID | None) -> Any:
            return Session(id=session_id or MAIN_THREAD_ID, conversation_id=CONVERSATION_ID)

    pool = FakePool()
    thread_repo = DemoThreadRepository()
    run_repo = DemoRunRepository()
    execution_module = ScriptedExecutionModule()
    set_app_state(
        {
            "db_pool": pool,
            "thread_repository": thread_repo,
            "run_repository": run_repo,
            "execution_module": execution_module,
            "interaction_service": FakeInteractionService(),
            "rule_service": FakeRuleService(),
            "feedback_queue": FakeFeedbackQueue(),
            "consent_gate": consent_gate,
            "observability_service": None,
            "session_repository": None,
        }
    )

    app = create_api_app(get_settings())
    app.add_middleware(
        RequestLogMiddleware, log_path=str(state / "requests.jsonl")
    )
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Web console demo server")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--token", required=True)
    args = parser.parse_args()

    state = Path(args.state_dir).expanduser().resolve()
    state.mkdir(parents=True, exist_ok=True)
    prepare_state(state)
    configure_env(state)
    os.chdir(state)

    import uvicorn

    app = build_app(args, state)
    atexit.register(lambda: None)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
