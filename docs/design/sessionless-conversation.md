# Program design: sessionless conversation (#281)

Spec: `docs/specs/sessionless-conversation.md`. Tickets: #285 (conversation/threads/migration),
#286 (sessionless chat/routing/context), #287 (goals/background/consent/report), #288
(observability debug seam/API/docs). Parent: #281.

The shape in one paragraph: one default `Conversation` owns every hidden `Thread` (the existing
`sessions` rows extended with `conversation_id`, `kind`, `title`, `summary`,
`summary_through_message_id`). A new `observability` module owns `Run` and `DebugEvent` rows and
publishes `ObservabilityService`; `execution` creates a Run and a `ThreadRouter` decision for each
sessionless turn, `agentic` receives a structural `DebugSink` protocol and returns a context
manifest, and `api` composes the conversation read model, the sessionless chat/resume routes and
read-only debug routes. Existing session/chat/consent routes keep their wire contract; legacy
sessions become hidden `legacy` threads linked to the default Conversation.

## Call-stack tree

```diff
 POST /chat/stream (chat_stream)
   authenticate / session lookup (legacy path unchanged)
+  session_id omitted
+    ExecutionModule.start_sessionless_turn(user_message, ...)
+      route_sessionless_message(conversation_id, user_message, ...)
+        find_consent_thread(conversation_id, threads, consent_gate)
+        PostgresThreadRepository.list_interactive_threads(conversation_id)
+        topic_router.route(...) (injected; failure -> main)
+      ObservabilityService.start_run(conversation_id, thread_id, "chat")
+        PostgresRunRepository.insert_run(...)
+      ObservabilityService.record(run_id, "thread_routed", ...)
+      AgentLoop.stream_chat(session_id=thread_id, ..., run_context, debug_sink)
+        ContextBuilder.build(thread_id, user_message, Mode.CHAT, run_context, debug_sink)
+          PostgresThreadRepository.conversation_turns(thread_id, ...)
+          DebugSink.record("context_assembled", manifest)
+          DebugSink.record("prompt", ...)
+      ObservabilityService.finish_run(run_id, status, usage, latency)
+        PostgresRunRepository.finish_run_record(...)
+    TurnBuffer / SSE frames (existing, turn frame gains conversation_id/thread_id/run_id)
 GET /chat/stream/resume
~  ExecutionModule.resume_turn(session_id=None, turn_id, after)
+    TurnBuffer.session_for_turn(turn_id)  # resolve thread when session_id omitted
 POST /goals (create_goal)
~  ExecutionModule.create_goal(description, priority, deadline)
+    ensure_goal_thread(threads, conversation_id, goal)
+      PostgresThreadRepository.create_thread(conversation_id, kind="goal", ...)
 GET /conversation
+  read_conversation(limit, before)
+    PostgresThreadRepository.get_default_conversation()
+    PostgresThreadRepository.conversation_turns(conversation_id, limit, before)
 GET /conversation/pending-consent
+  read_conversation_pending_consent()
+    find_consent_thread(...)
 GET /debug/threads
+  list_debug_threads(q, kind, state, limit, before)
+    PostgresThreadRepository.search_threads(...)
 GET /debug/threads/{thread_id}
+  get_debug_thread(thread_id)
+    PostgresThreadRepository.get_thread_by_id(thread_id)
 GET /debug/runs/{run_id}
+  get_debug_run(run_id)
+    PostgresRunRepository.get_run(run_id)
 GET /debug/runs/{run_id}/events
+  get_debug_run_events(run_id, after_seq, limit)
+    PostgresRunRepository.list_debug_events(run_id, after_seq, limit)
```

## File-tree diff

```diff
 src/cortex
 ├── sessions/
~│   ├── models.py            # Conversation, ThreadKind, ThreadSummary types
~│   ├── repository.py        # PostgresThreadRepository: default conversation, create/link/search/read
~│   └── __init__.py          # publish the new conversation/thread names through the door
 ├── execution/
~│   ├── module.py            # sessionless turn resolution, goal thread wiring, finish_run
+│   ├── routing.py           # deterministic routing + injected topic-router seam
~│   └── turns.py             # turn_id -> thread_id lookup for optional-session resume
 ├── agentic/
+│   ├── debug.py             # DebugSink protocol (structural, no observability import)
~│   ├── context_builder.py   # bounded blocks + manifest, run/thread/conversation context
~│   └── loop.py              # inject DebugSink/run context into stream_chat
+├── observability/
+│   ├── __init__.py          # door: ObservabilityService, Run, DebugEvent, repositories
+│   ├── models.py            # Run, RunKind, RunStatus, DebugEvent, DebugEventType
+│   ├── service.py           # start_run, finish_run, record (fail-open)
+│   └── repository.py        # PostgresRunRepository
 ├── api/
~│   ├── schemas.py           # conversation/debug/chat additive response shapes
~│   ├── main.py              # mount conversation/debug routers, wiring state
+│   └── routes/
+│       ├── conversation.py  # GET /conversation, GET /conversation/pending-consent
~│       └── debug.py         # GET /debug/threads*, /debug/runs*
~│       └── chat.py          # sessionless branch, optional session_id resume, additive response ids
 ├── goals/                   # unchanged interface; goal runs link by bare goal id
 ├── trace/                   # unchanged; loop_events never mixed with debug_events
 └── main.py                  # wire observability, thread router, debug sink, conversation routes
 migrations/
+└── 014_sessionless_conversation.sql  # additive tables/columns/indexes + idempotent backfill
 docs/
├── design/sessionless-conversation.md
└── adr/0036-sessionless-conversation.md # delivery ADR
 tests/
+├── unit/sessions/test_conversation_repository.py
+├── unit/test_migrations_sessionless.py
+├── unit/api/test_conversation_routes.py
+├── unit/api/test_conversation_consent.py
+├── unit/api/test_debug_routes.py
+├── unit/execution/test_thread_routing.py
+├── unit/execution/test_goal_thread.py
+├── unit/agentic/test_context_assembly.py
+├── unit/observability/test_run_recorder.py
+├── unit/observability/test_debug_seam.py
+├── unit/observability/test_no_loop_events_mix.py
+├── unit/observability/test_retention.py
+└── app/demo/sessionless-conversation.py
```

## Premises

- **Premise**: the existing session/message/chat/turn-buffer contracts are pinned by 56 tests and
  must stay byte-compatible. **verdict**: confirmed. **evidence**:
  `grep -h "def test_" tests/unit/api/test_sessions_routes.py tests/unit/api/test_chat_stream.py tests/unit/api/test_chat_stream_resume.py tests/unit/execution/test_turn_buffer.py | wc -l` → `56`
  (spec `## Premises` P14).
- **Premise**: `ContextBuilder.build` currently reads one session window and returns a `Context`
  with no block manifest; its required parameters are `session_id`, `user_message`, `mode`.
  **verdict**: confirmed. **evidence**: `src/cortex/agentic/context_builder.py:45-105`
  (spec P2; signature checked by `guards/check_design.py`).
- **Premise**: the loop's only persistence surface is `SessionRepository.add_message` with
  `tool_calls`/`tool_call_id`; `messages.run_id` is nullable-additive. **verdict**: confirmed.
  **evidence**: `src/cortex/sessions/repository.py:85-115`, `migrations/006_message_tool_call_id.sql`.
- **Premise**: existing pending consent is in-memory per thread id and the legacy route reads it
  directly. **verdict**: confirmed. **evidence**: `src/cortex/tools/access_client.py:95,132`,
  `src/cortex/api/routes/sessions.py` (`get_pending_consent`).
- **Premise**: `cortex.shared` has no module import at runtime and import-linter enforces one
  `protected` contract per door module; a new `observability` module must join `DOOR_MODULES`.
  **verdict**: confirmed. **evidence**: `pyproject.toml:94-113,244-280`,
  `tests/unit/test_module_boundaries.py:34-50`.
- **Premise**: a single uvicorn process serves the API, so the process-local TurnBuffer is visible
  to resume requests. **verdict**: confirmed. **evidence**: spec P10 (`workers` count 0,
  `src/cortex/__main__.py:28`).

## Type signatures

```python
# src/cortex/agentic/context_builder.py
class ContextBuilder:
    async def build(
        self,
        session_id: UUID,
        user_message: str,
        mode: Mode,
        *,
        goal_id: UUID | None = None,
        fact_types: list[str] | None = None,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> Context: ...

# src/cortex/agentic/debug.py (new)
class DebugSink:
    def record(self, kind: str, payload: dict[str, Any]) -> None: ...

# src/cortex/agentic/loop.py
class AgentLoop:
    async def stream_chat(
        self,
        session_id: UUID,
        user_message: str,
        *,
        max_iterations: int | None = None,
        stream: bool = False,
        run_context: RunContext | None = None,
        debug_sink: DebugSink | None = None,
    ) -> AsyncGenerator[LoopEvent, None]: ...

# src/cortex/execution/module.py
class ExecutionModule:
    async def start_sessionless_turn(
        self,
        *,
        user_message: str,
        conversation_id: UUID | None = None,
        max_iterations: int | None = None,
        stream: bool = True,
        trace_enabled: bool = False,
        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,
    ) -> TurnStream: ...

    def resume_turn(
        self,
        session_id: UUID | None = None,
        turn_id: str = "",
        after: int = 0,
    ) -> TurnStream: ...

    async def create_goal(
        self,
        description: str,
        priority: str = "normal",
        deadline: Any | None = None,
    ) -> Goal: ...

# src/cortex/execution/routing.py (new)
def route_sessionless_message(
    conversation_id: UUID,
    user_message: str,
    consent_gate: ConsentGate,
    threads: ThreadRepository,
    topic_router: TopicRouter,
) -> RoutingDecision: ...

def ensure_goal_thread(
    threads: ThreadRepository,
    conversation_id: UUID,
    goal: Goal,
) -> Thread: ...

def find_consent_thread(
    conversation_id: UUID,
    threads: ThreadRepository,
    consent_gate: ConsentGate,
) -> Thread | None: ...

# src/cortex/execution/turns.py
class TurnBuffer:
    def session_for_turn(self, turn_id: str) -> UUID | None: ...

# src/cortex/sessions/repository.py
class PostgresThreadRepository:
    async def get_default_conversation(self) -> Conversation: ...
    async def create_thread(self, conversation_id: UUID, *, kind: str, title: str = "") -> Thread: ...
    async def conversation_turns(
        self,
        conversation_id: UUID,
        *,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ConversationPage: ...
    async def search_threads(
        self,
        *,
        q: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        limit: int = 50,
        before: datetime | None = None,
    ) -> ThreadPage: ...
    async def list_interactive_threads(self, conversation_id: UUID) -> list[Thread]: ...
    async def get_thread_by_id(self, thread_id: UUID) -> Thread | None: ...

# src/cortex/observability/service.py (new)
class ObservabilityService:
    async def start_run(
        self,
        conversation_id: UUID,
        thread_id: UUID,
        kind: str,
        *,
        goal_id: UUID | None = None,
    ) -> Run: ...
    async def finish_run(
        self,
        run_id: UUID,
        *,
        status: str,
        stop_reason: str | None = None,
        usage: dict[str, int] | None = None,
        latency_ms: int | None = None,
        error: str | None = None,
    ) -> Run | None: ...
    async def record(self, run_id: UUID, event_type: str, payload: dict[str, Any]) -> None: ...

# src/cortex/observability/repository.py (new)
class PostgresRunRepository:
    async def insert_run(self, run: Run) -> Run: ...
    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None: ...
    async def insert_debug_event(
        self, run_id: UUID, seq: int, event_type: str, payload: dict[str, Any]
    ) -> DebugEvent: ...
    async def list_debug_events(
        self, run_id: UUID, after_seq: int = 0, limit: int = 500
    ) -> list[DebugEvent]: ...
    async def get_run(self, run_id: UUID) -> Run | None: ...

# src/cortex/api/routes/conversation.py (new)
async def read_conversation(
    limit: int = 50,
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
) -> ConversationPage: ...

async def read_conversation_pending_consent(
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    consent_gate: ConsentGate | None = Depends(get_consent_gate),
) -> ConversationPendingConsent: ...

# src/cortex/api/routes/debug.py (new)
async def list_debug_threads(
    q: str | None = None,
    kind: str | None = None,
    state: str | None = None,
    limit: int = 50,
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
) -> ThreadPage: ...

async def get_debug_thread(
    thread_id: UUID,
    limit: int = 50,
    before: datetime | None = None,
    thread_repo: ThreadRepository = Depends(get_thread_repository),
    run_repo: RunRepository = Depends(get_run_repository),
) -> DebugThreadDetail: ...

async def get_debug_run(
    run_id: UUID,
    run_repo: RunRepository = Depends(get_run_repository),
) -> Run: ...

async def get_debug_run_events(
    run_id: UUID,
    after_seq: int = 0,
    limit: int = 500,
    run_repo: RunRepository = Depends(get_run_repository),
) -> DebugEventPage: ...

# src/cortex/api/routes/chat.py
async def chat_stream(
    request: ChatRequest,
    key: str = Depends(get_api_key),
    interaction_service: InteractionService = Depends(get_interaction_service),
    execution_module: ExecutionModule = Depends(get_execution_module),
    rule_service: RuleService = Depends(get_rule_service),
    feedback_queue: FeedbackQueue = Depends(get_feedback_queue),
) -> StreamingResponse: ...

async def chat_stream_resume(
    session_id: UUID | None = None,
    turn_id: str = "",
    after: int = 0,
    key: str = Depends(get_api_key),
    interaction_service: InteractionService = Depends(get_interaction_service),
    execution_module: ExecutionModule = Depends(get_execution_module),
) -> StreamingResponse: ...
```

## Contracts and exits

The machine block below declares one contract per edge with all four exit kinds (`returns`,
`absent`, `raises`, `effect`). Internal calls point at repo files; contracts to the new
`observability` files carry a `residual` because that directory does not exist until #286/#288
create it (the checker's external-frontier rule). All failures in the debug seam are fail-open:
the recording call logs and returns, never altering the turn.

## Decision — conversation identity and compatibility API

- **Choice**: one fixed default `Conversation` per installation; existing sessions become hidden
  `threads` linked to it; legacy `/sessions`, `/chat*`, `/chat/stream/resume` and
  `/sessions/{id}/pending-consent` contracts stay unchanged; new `GET /conversation` and
  `/conversation/pending-consent` serve new clients, and `POST /chat`/`/chat/stream` accept an
  omitted `session_id`; the `turn` frame gains additive `conversation_id`/`thread_id`/`run_id`.
- **Alternatives rejected**: collapsing all sessions into one canonical session row (breaks old
  client expectations and loses per-thread history), removing legacy routes (breaks the existing
  Flutter client), or making every device/token its own Conversation (breaks cross-device
  continuity).
- **Consequences**: the migration is additive and idempotent with a fixed default conversation
  UUID; old clients ignore additive fields; the existing 56 session/chat/resume tests remain the
  compatibility contract; a future web/mobile control shell gets a sessionless API from day one.
- **Owner sign-off**: 2026-12-29 — "Accetta tutte le raccomandate (Recommended)" (Q1/Q2/Q3/Q4).

## Decision — bounded cross-thread context and deterministic-first routing

- **Choice**: interactive chat defaults to `main`; consent/ask_user waits route deterministically to
  their owning thread; goals and background work get their own hidden threads; ambiguous
  interactive messages use a small injected topic-router seam (failure falls back to `main`). A
  turn sees the target thread window (≤20 messages), its summary, up to 5 sibling summaries
  (≤2000 chars each), a bounded main continuity window (≤10 messages when target is not `main`),
  the existing Memory bundle (≤10 facts, rules, personality, ambient, inferred context) and
  filtered tools; a manifest names every block and truncation.
- **Alternatives rejected**: LLM routing every turn (extra latency/cost on every message), no
  automatic topic threads (empty topic concept), or a single global message window (unbounded and
  interleaved).
- **Consequences**: routing/summarizer calls add one small LLM call on ambiguous interactive
  messages and are recorded in debug; every context is bounded and auditable; legacy session
  context stays single-thread unchanged.
- **Owner sign-off**: 2026-12-29 — "Accetta tutte le raccomandate (Recommended)" (Q5/Q6).

## Decision — clear-text debug seam with separate storage and retention tiers

- **Choice**: a new `observability` module owns `runs` and `debug_events` (clear-text structured
  events: context blocks, prompts, model responses with usage/latency, tool arguments/output/error/
  duration, consent, errors, finish) behind a `DebugSink` protocol in `agentic`; debug events
  expire after a configurable default of 7 days, hidden raw transcripts after 30 days, visible
  turns + summaries stay until owner deletion; `loop_events` remains the separate opt-in
  pseudonymized trace store.
- **Alternatives rejected**: reusing `loop_events` (pseudonymized/opt-in/retention-deleted, cannot
  serve as a clear-text debug history), pseudonymizing debug payloads (the debug panel needs the
  real context/prompt), or metadata-only events (cannot diagnose context or tool failures).
- **Consequences**: debug storage grows and is retained in local Postgres, protected by the
  existing bearer token; a debug writer failure is fail-open and never changes a turn; cleanup is a
  configurable CLI job; no debug route mutates data.
- **Owner sign-off**: 2026-12-29 — "Accetta tutte le raccomandate (Recommended)" (Q8/Q9).

## Decision — goal/background reports surface in the single conversation

- **Choice**: goals keep `/goals` and the existing Goals UX and create a linked `goal` thread/run
  instead of an anonymous session; background work uses a `background` thread/run; a terminal
  goal/background run appends an assistant report turn to the `main` thread, while its internal
  transcript is excluded from `GET /conversation` and available only through the debug seam.
- **Alternatives rejected**: notification-only (user must leave the conversation to discover the
  result), projecting every background message live into the conversation (noisy/interleaved), or
  replacing `/goals` (breaks the existing client/API).
- **Consequences**: conversation projection must distinguish visible (`main`/`topic`/`legacy`) from
  hidden (`goal`/`background`) threads; the Goals API response shape is unchanged; report turns
  carry the goal/thread/run ids for traceability.
- **Owner sign-off**: 2026-12-29 — "Accetta tutte le raccomandate (Recommended)" (Q7/Q10).

## External fixtures

None — the tests use in-process fake LLM/reasoner, fake pool and scripted tool/consent doubles; no
captured third-party payload or external schema is stored.

```json design
{
  "feature": "sessionless-conversation",
  "call_stack": {
    "name": "chat_stream / read_conversation / list_debug_threads",
    "children": [
      {
        "name": "ExecutionModule.start_sessionless_turn",
        "note": "sessionless branch; legacy session_id path unchanged",
        "children": [
          {"name": "route_sessionless_message", "note": "consent/ask_user wait, then deterministic + topic router", "children": [
            {"name": "find_consent_thread"},
            {"name": "PostgresThreadRepository.list_interactive_threads"}
          ]},
          {"name": "ObservabilityService.start_run", "children": [{"name": "PostgresRunRepository.insert_run"}]},
          {"name": "ObservabilityService.record", "children": [{"name": "PostgresRunRepository.insert_debug_event"}]},
          {"name": "AgentLoop.stream_chat", "children": [
            {"name": "ContextBuilder.build", "children": [
              {"name": "PostgresThreadRepository.conversation_turns"},
              {"name": "DebugSink.record"}
            ]}
          ]},
          {"name": "ObservabilityService.finish_run", "children": [{"name": "PostgresRunRepository.finish_run_record"}]}
        ]
      },
      {
        "name": "read_conversation",
        "children": [
          {"name": "PostgresThreadRepository.get_default_conversation"},
          {"name": "PostgresThreadRepository.conversation_turns"}
        ]
      }
    ]
  },
  "file_tree": [
    {"kind": "mod", "path": "src/cortex/sessions/models.py", "note": "Conversation, ThreadKind, ThreadSummary"},
    {"kind": "mod", "path": "src/cortex/sessions/repository.py", "note": "PostgresThreadRepository conversation/thread methods"},
    {"kind": "mod", "path": "src/cortex/sessions/__init__.py", "note": "publish conversation/thread door names"},
    {"kind": "mod", "path": "src/cortex/execution/module.py", "note": "sessionless turn, goal thread, run finish"},
    {"kind": "add", "path": "src/cortex/execution/routing.py", "note": "ThreadRouter seam and consent/goal routing helpers"},
    {"kind": "mod", "path": "src/cortex/execution/turns.py", "note": "turn_id -> session_id lookup"},
    {"kind": "add", "path": "src/cortex/agentic/debug.py", "note": "DebugSink protocol"},
    {"kind": "mod", "path": "src/cortex/agentic/context_builder.py", "note": "bounded blocks + context manifest"},
    {"kind": "mod", "path": "src/cortex/agentic/loop.py", "note": "inject run context and DebugSink"},
    {"kind": "add", "path": "src/cortex/observability/__init__.py", "note": "observability module door"},
    {"kind": "add", "path": "src/cortex/observability/models.py", "note": "Run, RunStatus, DebugEvent, DebugEventType"},
    {"kind": "add", "path": "src/cortex/observability/service.py", "note": "ObservabilityService run lifecycle and recording"},
    {"kind": "add", "path": "src/cortex/observability/repository.py", "note": "PostgresRunRepository"},
    {"kind": "mod", "path": "src/cortex/api/schemas.py", "note": "conversation/debug/chat additive response shapes"},
    {"kind": "add", "path": "src/cortex/api/routes/conversation.py", "note": "GET /conversation, GET /conversation/pending-consent"},
    {"kind": "add", "path": "src/cortex/api/routes/debug.py", "note": "read-only /debug/threads* and /debug/runs*"},
    {"kind": "mod", "path": "src/cortex/api/routes/chat.py", "note": "sessionless branch, optional session_id resume, additive ids"},
    {"kind": "mod", "path": "src/cortex/api/main.py", "note": "mount conversation/debug routers"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "wire observability, thread router, debug sink"},
    {"kind": "add", "path": "migrations/014_sessionless_conversation.sql", "note": "additive conversation/thread/run/debug schema + backfill"},
    {"kind": "add", "path": "tests/unit/sessions/test_conversation_repository.py", "note": "conversation/thread repositories"},
    {"kind": "add", "path": "tests/unit/test_migrations_sessionless.py", "note": "migration idempotence and backfill"},
    {"kind": "add", "path": "tests/unit/api/test_conversation_routes.py", "note": "conversation read model and reports"},
    {"kind": "add", "path": "tests/unit/api/test_conversation_consent.py", "note": "conversation pending consent and routing"},
    {"kind": "add", "path": "tests/unit/api/test_debug_routes.py", "note": "debug auth/read-only/search"},
    {"kind": "add", "path": "tests/unit/execution/test_thread_routing.py", "note": "deterministic + topic-router decisions"},
    {"kind": "add", "path": "tests/unit/execution/test_goal_thread.py", "note": "goal thread/run link"},
    {"kind": "add", "path": "tests/unit/agentic/test_context_assembly.py", "note": "bounds, manifest, no hidden leak"},
    {"kind": "add", "path": "tests/unit/observability/test_run_recorder.py", "note": "run lifecycle and event seq"},
    {"kind": "add", "path": "tests/unit/observability/test_debug_seam.py", "note": "every required debug event kind"},
    {"kind": "add", "path": "tests/unit/observability/test_no_loop_events_mix.py", "note": "debug/trace separation and fail-open"},
    {"kind": "add", "path": "tests/unit/observability/test_retention.py", "note": "retention tiers and cleanup"},
    {"kind": "add", "path": "tests/app/demo/sessionless-conversation.py", "note": "API demo AC-1..AC-11"},
    {"kind": "add", "path": "docs/adr/0036-sessionless-conversation.md", "note": "delivery ADR"}
  ],
  "signatures": [
    {"module": "src/cortex/agentic/context_builder.py", "language": "python", "code": "class ContextBuilder:\n    async def build(\n        self,\n        session_id: UUID,\n        user_message: str,\n        mode: Mode,\n        *,\n        goal_id: UUID | None = None,\n        fact_types: list[str] | None = None,\n        run_context: RunContext | None = None,\n        debug_sink: DebugSink | None = None,\n    ) -> Context: ..."},
    {"module": "src/cortex/agentic/debug.py", "language": "python", "code": "class DebugSink:\n    def record(self, kind: str, payload: dict[str, Any]) -> None: ..."},
    {"module": "src/cortex/agentic/loop.py", "language": "python", "code": "class AgentLoop:\n    async def stream_chat(\n        self,\n        session_id: UUID,\n        user_message: str,\n        *,\n        max_iterations: int | None = None,\n        stream: bool = False,\n        run_context: RunContext | None = None,\n        debug_sink: DebugSink | None = None,\n    ) -> AsyncGenerator[LoopEvent, None]: ..."},
    {"module": "src/cortex/execution/module.py", "language": "python", "code": "class ExecutionModule:\n    async def start_sessionless_turn(\n        self,\n        *,\n        user_message: str,\n        conversation_id: UUID | None = None,\n        max_iterations: int | None = None,\n        stream: bool = True,\n        trace_enabled: bool = False,\n        on_done: Callable[[ResponseDoneEvent], Awaitable[None]] | None = None,\n    ) -> TurnStream: ...\n    def resume_turn(\n        self,\n        session_id: UUID | None = None,\n        turn_id: str = \"\",\n        after: int = 0,\n    ) -> TurnStream: ...\n    async def create_goal(\n        self,\n        description: str,\n        priority: str = \"normal\",\n        deadline: Any | None = None,\n    ) -> Goal: ..."},
    {"module": "src/cortex/execution/routing.py", "language": "python", "code": "def route_sessionless_message(\n    conversation_id: UUID,\n    user_message: str,\n    consent_gate: ConsentGate,\n    threads: ThreadRepository,\n    topic_router: TopicRouter,\n) -> RoutingDecision: ...\ndef ensure_goal_thread(\n    threads: ThreadRepository,\n    conversation_id: UUID,\n    goal: Goal,\n) -> Thread: ...\ndef find_consent_thread(\n    conversation_id: UUID,\n    threads: ThreadRepository,\n    consent_gate: ConsentGate,\n) -> Thread | None: ..."},
    {"module": "src/cortex/execution/turns.py", "language": "python", "code": "class TurnBuffer:\n    def session_for_turn(self, turn_id: str) -> UUID | None: ..."},
    {"module": "src/cortex/sessions/repository.py", "language": "python", "code": "class PostgresThreadRepository:\n    async def get_default_conversation(self) -> Conversation: ...\n    async def create_thread(self, conversation_id: UUID, *, kind: str, title: str = \"\") -> Thread: ...\n    async def conversation_turns(\n        self,\n        conversation_id: UUID,\n        *,\n        limit: int = 50,\n        before: datetime | None = None,\n    ) -> ConversationPage: ...\n    async def search_threads(\n        self,\n        *,\n        q: str | None = None,\n        kind: str | None = None,\n        state: str | None = None,\n        limit: int = 50,\n        before: datetime | None = None,\n    ) -> ThreadPage: ...\n    async def list_interactive_threads(self, conversation_id: UUID) -> list[Thread]: ...\n    async def get_thread_by_id(self, thread_id: UUID) -> Thread | None: ..."},
    {"module": "src/cortex/observability/service.py", "language": "python", "code": "class ObservabilityService:\n    async def start_run(\n        self,\n        conversation_id: UUID,\n        thread_id: UUID,\n        kind: str,\n        *,\n        goal_id: UUID | None = None,\n    ) -> Run: ...\n    async def finish_run(\n        self,\n        run_id: UUID,\n        *,\n        status: str,\n        stop_reason: str | None = None,\n        usage: dict[str, int] | None = None,\n        latency_ms: int | None = None,\n        error: str | None = None,\n    ) -> Run | None: ...\n    async def record(self, run_id: UUID, event_type: str, payload: dict[str, Any]) -> None: ..."},
    {"module": "src/cortex/observability/repository.py", "language": "python", "code": "class PostgresRunRepository:\n    async def insert_run(self, run: Run) -> Run: ...\n    async def finish_run_record(self, run_id: UUID, **fields: Any) -> Run | None: ...\n    async def insert_debug_event(\n        self, run_id: UUID, seq: int, event_type: str, payload: dict[str, Any]\n    ) -> DebugEvent: ...\n    async def list_debug_events(\n        self, run_id: UUID, after_seq: int = 0, limit: int = 500\n    ) -> list[DebugEvent]: ...\n    async def get_run(self, run_id: UUID) -> Run | None: ..."},
    {"module": "src/cortex/api/routes/conversation.py", "language": "python", "code": "async def read_conversation(\n    limit: int = 50,\n    before: datetime | None = None,\n    thread_repo: ThreadRepository = Depends(get_thread_repository),\n) -> ConversationPage: ...\nasync def read_conversation_pending_consent(\n    thread_repo: ThreadRepository = Depends(get_thread_repository),\n    consent_gate: ConsentGate | None = Depends(get_consent_gate),\n) -> ConversationPendingConsent: ..."},
    {"module": "src/cortex/api/routes/debug.py", "language": "python", "code": "async def list_debug_threads(\n    q: str | None = None,\n    kind: str | None = None,\n    state: str | None = None,\n    limit: int = 50,\n    before: datetime | None = None,\n    thread_repo: ThreadRepository = Depends(get_thread_repository),\n) -> ThreadPage: ...\nasync def get_debug_thread(\n    thread_id: UUID,\n    limit: int = 50,\n    before: datetime | None = None,\n    thread_repo: ThreadRepository = Depends(get_thread_repository),\n    run_repo: RunRepository = Depends(get_run_repository),\n) -> DebugThreadDetail: ...\nasync def get_debug_run(\n    run_id: UUID,\n    run_repo: RunRepository = Depends(get_run_repository),\n) -> Run: ...\nasync def get_debug_run_events(\n    run_id: UUID,\n    after_seq: int = 0,\n    limit: int = 500,\n    run_repo: RunRepository = Depends(get_run_repository),\n) -> DebugEventPage: ..."},
    {"module": "src/cortex/api/routes/chat.py", "language": "python", "code": "async def chat_stream(\n    request: ChatRequest,\n    key: str = Depends(get_api_key),\n    interaction_service: InteractionService = Depends(get_interaction_service),\n    execution_module: ExecutionModule = Depends(get_execution_module),\n    rule_service: RuleService = Depends(get_rule_service),\n    feedback_queue: FeedbackQueue = Depends(get_feedback_queue),\n) -> StreamingResponse: ...\nasync def chat_stream_resume(\n    session_id: UUID | None = None,\n    turn_id: str = \"\",\n    after: int = 0,\n    key: str = Depends(get_api_key),\n    interaction_service: InteractionService = Depends(get_interaction_service),\n    execution_module: ExecutionModule = Depends(get_execution_module),\n) -> StreamingResponse: ..."}
  ],
  "data_flow": {
    "nodes": [
      {"id": "ContextBuilder.build", "module": "src/cortex/agentic/context_builder.py", "kind": "mod"},
      {"id": "DebugSink.record", "module": "src/cortex/agentic/debug.py", "kind": "add"},
      {"id": "AgentLoop.stream_chat", "module": "src/cortex/agentic/loop.py", "kind": "mod"},
      {"id": "ExecutionModule.start_sessionless_turn", "module": "src/cortex/execution/module.py", "kind": "add"},
      {"id": "ExecutionModule.resume_turn", "module": "src/cortex/execution/module.py", "kind": "mod"},
      {"id": "ExecutionModule.create_goal", "module": "src/cortex/execution/module.py", "kind": "mod"},
      {"id": "route_sessionless_message", "module": "src/cortex/execution/routing.py", "kind": "add"},
      {"id": "ensure_goal_thread", "module": "src/cortex/execution/routing.py", "kind": "add"},
      {"id": "find_consent_thread", "module": "src/cortex/execution/routing.py", "kind": "add"},
      {"id": "TurnBuffer.session_for_turn", "module": "src/cortex/execution/turns.py", "kind": "add"},
      {"id": "PostgresThreadRepository.get_default_conversation", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "PostgresThreadRepository.create_thread", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "PostgresThreadRepository.conversation_turns", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "PostgresThreadRepository.search_threads", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "PostgresThreadRepository.list_interactive_threads", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "PostgresThreadRepository.get_thread_by_id", "module": "src/cortex/sessions/repository.py", "kind": "add"},
      {"id": "ObservabilityService.start_run", "module": "src/cortex/observability/service.py", "kind": "add"},
      {"id": "ObservabilityService.finish_run", "module": "src/cortex/observability/service.py", "kind": "add"},
      {"id": "ObservabilityService.record", "module": "src/cortex/observability/service.py", "kind": "add"},
      {"id": "PostgresRunRepository.insert_run", "module": "src/cortex/observability/repository.py", "kind": "add"},
      {"id": "PostgresRunRepository.finish_run_record", "module": "src/cortex/observability/repository.py", "kind": "add"},
      {"id": "PostgresRunRepository.insert_debug_event", "module": "src/cortex/observability/repository.py", "kind": "add"},
      {"id": "PostgresRunRepository.list_debug_events", "module": "src/cortex/observability/repository.py", "kind": "add"},
      {"id": "PostgresRunRepository.get_run", "module": "src/cortex/observability/repository.py", "kind": "add"},
      {"id": "read_conversation", "module": "src/cortex/api/routes/conversation.py", "kind": "add"},
      {"id": "read_conversation_pending_consent", "module": "src/cortex/api/routes/conversation.py", "kind": "add"},
      {"id": "list_debug_threads", "module": "src/cortex/api/routes/debug.py", "kind": "add"},
      {"id": "get_debug_thread", "module": "src/cortex/api/routes/debug.py", "kind": "add"},
      {"id": "get_debug_run", "module": "src/cortex/api/routes/debug.py", "kind": "add"},
      {"id": "get_debug_run_events", "module": "src/cortex/api/routes/debug.py", "kind": "add"},
      {"id": "chat_stream", "module": "src/cortex/api/routes/chat.py", "kind": "mod"},
      {"id": "chat_stream_resume", "module": "src/cortex/api/routes/chat.py", "kind": "mod"}
    ],
    "edges": [
      {"from": "chat_stream", "to": "ExecutionModule.start_sessionless_turn"},
      {"from": "chat_stream_resume", "to": "ExecutionModule.resume_turn"},
      {"from": "ExecutionModule.start_sessionless_turn", "to": "route_sessionless_message"},
      {"from": "route_sessionless_message", "to": "find_consent_thread"},
      {"from": "route_sessionless_message", "to": "PostgresThreadRepository.list_interactive_threads"},
      {"from": "ExecutionModule.start_sessionless_turn", "to": "ObservabilityService.start_run"},
      {"from": "ObservabilityService.start_run", "to": "PostgresRunRepository.insert_run"},
      {"from": "ExecutionModule.start_sessionless_turn", "to": "ObservabilityService.record"},
      {"from": "ObservabilityService.record", "to": "PostgresRunRepository.insert_debug_event"},
      {"from": "ExecutionModule.start_sessionless_turn", "to": "ObservabilityService.finish_run"},
      {"from": "ObservabilityService.finish_run", "to": "PostgresRunRepository.finish_run_record"},
      {"from": "ExecutionModule.start_sessionless_turn", "to": "AgentLoop.stream_chat"},
      {"from": "AgentLoop.stream_chat", "to": "ContextBuilder.build"},
      {"from": "ContextBuilder.build", "to": "DebugSink.record"},
      {"from": "ContextBuilder.build", "to": "PostgresThreadRepository.conversation_turns"},
      {"from": "ExecutionModule.create_goal", "to": "ensure_goal_thread"},
      {"from": "ensure_goal_thread", "to": "PostgresThreadRepository.create_thread"},
      {"from": "ExecutionModule.resume_turn", "to": "TurnBuffer.session_for_turn"},
      {"from": "read_conversation", "to": "PostgresThreadRepository.get_default_conversation"},
      {"from": "read_conversation", "to": "PostgresThreadRepository.conversation_turns"},
      {"from": "read_conversation_pending_consent", "to": "find_consent_thread"},
      {"from": "list_debug_threads", "to": "PostgresThreadRepository.search_threads"},
      {"from": "get_debug_thread", "to": "PostgresThreadRepository.get_thread_by_id"},
      {"from": "get_debug_run", "to": "PostgresRunRepository.get_run"},
      {"from": "get_debug_run_events", "to": "PostgresRunRepository.list_debug_events"}
    ]
  },
  "contracts": [
    {
      "site": "chat_stream", "callee": "ExecutionModule.start_sessionless_turn",
      "exits": [
        {"kind": "returns", "type": "TurnStream", "handled_at": "src/cortex/api/routes/chat.py:_streaming_response"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/chat.py:legacy_session_id_path"},
        {"kind": "raises", "type": "HTTPException", "handled_at": "src/cortex/api/routes/chat.py:chat_stream_resolution"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "chat_stream_resume", "callee": "ExecutionModule.resume_turn",
      "exits": [
        {"kind": "returns", "type": "TurnStream", "handled_at": "src/cortex/api/routes/chat.py:chat_stream_resume"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/chat.py:404_no_resumable_turn"},
        {"kind": "raises", "type": "HTTPException", "handled_at": "src/cortex/api/routes/chat.py:chat_stream_resume"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.start_sessionless_turn", "callee": "route_sessionless_message",
      "exits": [
        {"kind": "returns", "type": "RoutingDecision", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message_fallback_main"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message_fail_open_main"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "route_sessionless_message", "callee": "find_consent_thread",
      "exits": [
        {"kind": "returns", "type": "Thread | None", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message_next_rule"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message_fail_open_main"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "route_sessionless_message", "callee": "PostgresThreadRepository.list_interactive_threads",
      "exits": [
        {"kind": "returns", "type": "list[Thread]", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/routing.py:main_thread_default"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/execution/routing.py:route_sessionless_message_fail_open_main"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.start_sessionless_turn", "callee": "ObservabilityService.start_run",
      "residual": "a debug persistence failure is fail-open: the turn runs with an untracked run id and a warning, never an exception out of the recorder",
      "exits": [
        {"kind": "returns", "type": "Run", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:fail_open_untracked_run"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:record_failure_is_logged"},
        {"kind": "effect", "type": "row inserted", "handled_at": null}
      ]
    },
    {
      "site": "ObservabilityService.start_run", "callee": "PostgresRunRepository.insert_run",
      "residual": "the new observability module is created in #286/#288; DB/persistence errors are caught by ObservabilityService and logged fail-open",
      "exits": [
        {"kind": "returns", "type": "Run", "handled_at": "src/cortex/observability/service.py:start_run"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:start_run_untracked_run"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:start_run_logs_and_returns"},
        {"kind": "effect", "type": "run row", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.start_sessionless_turn", "callee": "ObservabilityService.record",
      "residual": "debug event recording is fail-open and never changes the SSE frames, persistence, tool execution or consent outcome",
      "exits": [
        {"kind": "returns", "type": "None", "handled_at": "src/cortex/observability/service.py:record"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:record_skipped_without_run"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:record_failure_is_logged"},
        {"kind": "effect", "type": "debug event row", "handled_at": null}
      ]
    },
    {
      "site": "ObservabilityService.record", "callee": "PostgresRunRepository.insert_debug_event",
      "residual": "the new observability module is created in #286/#288; persistence errors are logged and swallowed (fail-open debug seam)",
      "exits": [
        {"kind": "returns", "type": "DebugEvent", "handled_at": "src/cortex/observability/service.py:record"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:record_no_run"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:record_logs_and_swallows"},
        {"kind": "effect", "type": "debug_events row", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.start_sessionless_turn", "callee": "ObservabilityService.finish_run",
      "residual": "run finalization is fail-open; a failure leaves the run row and logs, never changes the client's terminal frame",
      "exits": [
        {"kind": "returns", "type": "Run | None", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:finish_unknown_run_noop"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:finish_run_failure_is_logged"},
        {"kind": "effect", "type": "run status update", "handled_at": null}
      ]
    },
    {
      "site": "ObservabilityService.finish_run", "callee": "PostgresRunRepository.finish_run_record",
      "residual": "the new observability module is created in #286/#288; DB errors are logged fail-open",
      "exits": [
        {"kind": "returns", "type": "Run | None", "handled_at": "src/cortex/observability/service.py:finish_run"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/observability/service.py:finish_run_unknown"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/observability/service.py:finish_run_logs_and_ignores"},
        {"kind": "effect", "type": "run row update", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.start_sessionless_turn", "callee": "AgentLoop.stream_chat",
      "exits": [
        {"kind": "returns", "type": "AsyncGenerator[LoopEvent, None]", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn_empty_stream"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/execution/module.py:start_sessionless_turn_error_frame"},
        {"kind": "effect", "type": "tool side effect via loop", "handled_at": null}
      ]
    },
    {
      "site": "AgentLoop.stream_chat", "callee": "ContextBuilder.build",
      "exits": [
        {"kind": "returns", "type": "Context", "handled_at": "src/cortex/agentic/loop.py:stream_chat"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/agentic/loop.py:context_build_error_event"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/agentic/loop.py:stream_chat_error_event"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "ContextBuilder.build", "callee": "DebugSink.record",
      "exits": [
        {"kind": "returns", "type": "None", "handled_at": "src/cortex/agentic/context_builder.py:build"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/agentic/context_builder.py:debug_sink_optional_noop"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/agentic/context_builder.py:debug_failure_logged_not_fatal"},
        {"kind": "effect", "type": "debug event", "handled_at": null}
      ]
    },
    {
      "site": "ContextBuilder.build", "callee": "PostgresThreadRepository.conversation_turns",
      "exits": [
        {"kind": "returns", "type": "ConversationPage", "handled_at": "src/cortex/agentic/context_builder.py:build"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/agentic/context_builder.py:empty_thread_window"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/agentic/loop.py:stream_chat_error_event"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.create_goal", "callee": "ensure_goal_thread",
      "exits": [
        {"kind": "returns", "type": "Thread", "handled_at": "src/cortex/execution/module.py:create_goal"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/routing.py:ensure_goal_thread_required"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/goals.py:create_goal_error"},
        {"kind": "effect", "type": "goal thread row", "handled_at": null}
      ]
    },
    {
      "site": "ensure_goal_thread", "callee": "PostgresThreadRepository.create_thread",
      "exits": [
        {"kind": "returns", "type": "Thread", "handled_at": "src/cortex/execution/routing.py:ensure_goal_thread"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/execution/routing.py:ensure_goal_thread_required"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/goals.py:create_goal_error"},
        {"kind": "effect", "type": "hidden goal thread", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.resume_turn", "callee": "TurnBuffer.session_for_turn",
      "exits": [
        {"kind": "returns", "type": "TurnStream", "handled_at": "src/cortex/execution/module.py:resume_turn"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/chat.py:404_no_resumable_turn"},
        {"kind": "raises", "type": "NoResumableTurn", "handled_at": "src/cortex/api/routes/chat.py:404_no_resumable_turn"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "read_conversation", "callee": "PostgresThreadRepository.get_default_conversation",
      "exits": [
        {"kind": "returns", "type": "Conversation", "handled_at": "src/cortex/api/routes/conversation.py:read_conversation"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/conversation.py:500_missing_default"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/conversation.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "read_conversation", "callee": "PostgresThreadRepository.conversation_turns",
      "exits": [
        {"kind": "returns", "type": "ConversationPage", "handled_at": "src/cortex/api/routes/conversation.py:read_conversation"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/conversation.py:empty_conversation_page"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/conversation.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "read_conversation_pending_consent", "callee": "find_consent_thread",
      "exits": [
        {"kind": "returns", "type": "ConversationPendingConsent", "handled_at": "src/cortex/api/routes/conversation.py:read_conversation_pending_consent"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/conversation.py:404_no_pending_consent"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/conversation.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "list_debug_threads", "callee": "PostgresThreadRepository.search_threads",
      "exits": [
        {"kind": "returns", "type": "ThreadPage", "handled_at": "src/cortex/api/routes/debug.py:list_debug_threads"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/debug.py:empty_thread_page"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/debug.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "get_debug_thread", "callee": "PostgresThreadRepository.get_thread_by_id",
      "exits": [
        {"kind": "returns", "type": "DebugThreadDetail", "handled_at": "src/cortex/api/routes/debug.py:get_debug_thread"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/debug.py:404_thread_not_found"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/debug.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "get_debug_run", "callee": "PostgresRunRepository.get_run",
      "residual": "the new observability module is created in #286/#288; unknown run is mapped to 404, DB errors to 500",
      "exits": [
        {"kind": "returns", "type": "Run", "handled_at": "src/cortex/api/routes/debug.py:get_debug_run"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/debug.py:404_run_not_found"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/debug.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    },
    {
      "site": "get_debug_run_events", "callee": "PostgresRunRepository.list_debug_events",
      "residual": "the new observability module is created in #286/#288; unknown run is 404, DB errors 500",
      "exits": [
        {"kind": "returns", "type": "DebugEventPage", "handled_at": "src/cortex/api/routes/debug.py:get_debug_run_events"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/routes/debug.py:404_run_not_found"},
        {"kind": "raises", "type": "Exception", "handled_at": "src/cortex/api/routes/debug.py:500_internal_error"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ]
    }
  ]
}
```
