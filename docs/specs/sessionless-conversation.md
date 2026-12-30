---
feature: sessionless-conversation
repo: salvatorebottiglieri/botti-agent
branch: feat-281-sessionless-conversation
tracker: #281
---

# Cortex core: sessionless conversation with hidden threads/runs

> Tracker: issue #281 (epic #280). Phase 1 design. The owner answered Q1–Q10 in chat on
> 2026-12-29, accepting all the recommended options; the `## Design answers` gate is signed in
> `## Approvals`.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, measured premises, model and the owner's design answers | — | — |
| 2 · Product review | skip | core API/DB/debug seam; no UI while the existing mobile client keeps working through compatibility routes | section: Product review | — |
| 3 · System architecture | run | new conversation/thread/run/debug data model, additive migration, API compatibility and context assembly need a module map, contracts and system invariants | — | — |
| 4 · Tickets | run | split into storage/migration, routing/context, compatibility/consent/resume and debug-seam slices | — | — |
| 5 · Program design | run | module interfaces, repositories, DebugSink protocol, migration, routing and context signatures | — | — |
| 6 · Implement-loop | run | — | — | api |

Approved: 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/adr/`, `docs/specs/sessionless-conversation.md`, `migrations/`, `src/cortex/agentic/`, `src/cortex/api/`, `src/cortex/execution/`, `src/cortex/observability/`, `src/cortex/sessions/`, `tests/` |
| Stored data | yes |
| Public surface | yes |
| Tickets | 4 |
| Suggested | high — read paths: docs/adr/, docs/specs/sessionless-conversation.md, migrations/, src/cortex/agentic/, src/cortex/api/, src/cortex/execution/, src/cortex/observability/, src/cortex/sessions/, tests/; stored data: yes; public surface: yes; tickets: 4; not med because stored data: yes |
| Decision | high |
| Approved | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" |

## Problem Statement

Cortex is built around **sessions** as a user-facing container. The API, the database, the agentic
loop, goals, notifications and the Flutter client all expose or create sessions; the user picks one
in the Sessions screen and "New session" starts another. This splits one continuous relationship
with the assistant into arbitrary rows, and makes the planned web console, voice surface and
project tools start from the wrong abstraction.

Measured on this worktree (see `## Premises`): every message belongs to one session (`messages.session_id`
is `NOT NULL`), the context builder reads only that session's last 20 messages, the turn buffer and
pending consent are keyed by session id, the mobile client creates sessions explicitly, and goal
execution creates an anonymous session that no user can see or link back to the conversation.
The loop's only structured process record is the opt-in, pseudonymized and retention-deleted
`loop_events` trace store; there is no hidden thread/run model, no debug event seam, no debug route,
and no way to inspect context blocks, prompts, tool arguments, timings or tokens for a run.

The owner's product decision (#280) is one continuous conversation for the user, with Cortex managing
hidden internal threads/runs for topics, goals and background tasks, inspectable through a debug seam.
This feature delivers that core; it does not deliver a web UI, voice, or project tools.

## Solution

One **Conversation** per Cortex installation, persistent across clients and devices, is the only
conversation the user experiences. Behind it Cortex keeps hidden **Threads** (main, topic, goal,
background, legacy) and **Runs** (one execution of a thread: a chat turn, a goal run, a background
task). The visible conversation is a read model: an ordered projection of visible turns across its
threads. No session list is needed to read or continue it.

- **Storage and migration.** Additive migration: a `conversations` table with one default row,
  `sessions` rows become hidden threads linked to that conversation (new `conversation_id`, `kind`,
  `title`, `summary` fields; existing state, metadata and trace flag stay), a `runs` table and a
  structured `debug_events` table, and an optional `messages.run_id` link. Existing sessions and
  messages are preserved and linked to the default conversation; the most recent active session
  becomes the `main` thread (a fresh main thread is created if none exists).
- **Compatibility.** Every existing `/sessions`, `/chat`, `/chat/stream`, `/chat/stream/resume` and
  `/sessions/{id}/pending-consent` contract keeps working unchanged for old clients; a legacy
  session is simply a hidden thread with `kind='legacy'` and keeps its own message history. The
  turn buffer/resume contract (#251, ADR-0035) and the consent/pending-consent path are untouched.
  New sessionless routes and a new read model (`GET /conversation`, `GET /conversation/pending-consent`)
  serve new clients; `POST /chat` and `POST /chat/stream` accept an omitted `session_id`.
- **Hidden threads and routing.** A main thread is the default target for interactive chat. Goals
  create a goal thread and goal run; background tasks create background threads and runs through the
  same seam; topic threads are created/reused by an automatic router. A consent answer always routes
  to the thread holding the pending consent. Routing decisions are recorded as debug events. The
  exact topic-routing policy is an owner question (Q5).
- **Context assembly and memory.** A run's context is assembled from explicit bounded blocks: the
  target thread's recent window, its thread summary, bounded summaries of sibling threads, the main
  conversation continuity window when the target is not main, the existing Memory bundle (facts,
  personality, ambient, rules, inferred context) and the precondition-filtered tools. A context
  manifest names every block and every truncation; no truncation is silent.
- **Debug seam.** A new observability seam records one run record and an ordered stream of
  structured debug events for every run: thread/run/conversation ids, context blocks, prompt,
  model response and token usage, tool start/done (arguments, output, error, duration), consent
  events, timings and errors. The seam is read through minimal authenticated, read-only debug
  endpoints so the demo and the future debug panel can inspect every step; `loop_events` stays the
  separate opt-in pseudonymized trace store. Payload content and retention are an owner question (Q8).

The feature is delivered in one vertical slice per subsystem (storage/migration, routing/context,
API compatibility, debug seam), with an API-level demo proving a reopened client continues the same
conversation and that hidden threads and debug events exist for every step.

## User Stories

1. As the owner, I want one continuous conversation that persists across clients and devices, so
   that I never have to pick or manage a session.
2. As the owner, I want my conversation history to continue after reopening a client, so that the
   assistant remembers the thread of our relationship.
3. As the owner, I want Cortex to keep separate internal threads for different topics, so that
   unrelated work does not pollute the active context.
4. As the owner, I want a goal I start to run in its own hidden thread linked to our conversation,
   so that its work is auditable and does not get lost in an anonymous session.
5. As the owner, I want background work to have its own hidden thread/run, so that long-running
   tasks can be inspected later.
6. As the owner, I want topic switching to be automatic, so that I do not have to name a thread.
7. As the owner, I want the assistant to see relevant summaries of other hidden threads when I
   return to a topic, so that context survives topic switching without unbounded prompts.
8. As the owner, I want background and goal results to reach me in the single conversation (and by
   notification where it exists), so that I am not forced to visit a sessions or goals list to find
   out what happened.
9. As the owner, I want to see a consent request and answer it in the one conversation, so that
   host-access safety still works without sessions.
10. As the owner of the machines Cortex acts on, I want an approval to be re-issued verbatim to the
    thread that requested it and never to another thread or twice, so that hidden routing cannot
    repeat or misroute a side effect.
11. As an existing mobile user, I want the current Flutter app to keep working through its session
    routes during the migration, so that I am not broken by the server change.
12. As a developer building the web console, I want sessionless chat and conversation-read
    endpoints, so that the new client never has to create a session.
13. As a developer, I want every run to carry a stable `run_id`, `thread_id` and `conversation_id`,
    so that debug, trace and future UI can correlate everything.
14. As a developer, I want the context manifest to name the blocks and truncations for every
    reasoning step, so that a prompt problem is diagnosable rather than guessed.
15. As a developer, I want structured debug events for context, prompts, model responses, tool
    calls, consent, timings, tokens and errors, so that the debug panel can show every step.
16. As a developer, I want searchable, inspectable hidden threads and runs through an authenticated
    debug API, so that I can answer "what happened in this run?" without reading logs.
17. As a server operator, I want the migration to be additive and idempotent, with existing
    sessions, messages, turn buffers and pending consent preserved, so that an upgrade loses no
    work.
18. As a server operator, I want debug and hidden-thread data bounded by explicit retention rules,
    so that the database does not grow without limit.
19. As a security-conscious owner, I want debug data and hidden threads accessible only with the
    existing bearer authentication, and I want no new policy in any client, so that the trust
    boundary stays where it is (ADR-0032, ADR-0027).
20. As the workflow, I want every invariant and compatibility promise pinned by a test that can
    fail, so that a later workstream cannot silently drop the single-conversation contract.

## Acceptance

- [ ] AC-1: One conversation exists per installation; `GET /conversation` returns its identity and a chronologically ordered projection of visible turns across its threads, without any session list.
- [ ] AC-2: Existing `/sessions`, `/chat`, `/chat/stream`, `/chat/stream/resume` and `/sessions/{id}/pending-consent` contracts keep working; a legacy session is a hidden thread linked to the one conversation; turn buffer/resume (#251) and consent/pending-consent regression tests stay green.
- [ ] AC-3: The migration is additive and idempotent; `conversations`, `runs`, `debug_events`, `messages.run_id` and the new `sessions` fields are created, existing rows are backfilled to the default conversation, the most recent active session becomes `main` (or a fresh main thread is created), and the pre-migration backup path is preserved.
- [ ] AC-4: Hidden threads are created and linked automatically: a main thread exists at boot, each goal creates a goal thread and goal run, the background-run seam creates background threads, and the approved topic-routing policy creates/reuses topic threads; every routing decision is a debug event.
- [ ] AC-5: Context assembly for a sessionless run uses the target thread window, bounded thread summaries, main continuity when applicable, the existing Memory bundle and precondition-filtered tools; it respects explicit bounds and emits a context manifest that names every block and truncation (no silent truncation).
- [ ] AC-6: Every run records a structured debug event stream with thread/run/conversation ids, seq, context blocks, prompt, model response, token usage, latency, tool start/done (arguments/output/error/duration), consent events, errors and final status, retained per the approved policy.
- [ ] AC-7: The debug API exposes searchable/filterable hidden threads and run details with ordered events; it is read-only, authenticated by the existing bearer token, and returns no debug data without auth.
- [ ] AC-8: Sessionless `POST /chat` and `POST /chat/stream` work without `session_id`, resolve/create the thread via routing, keep the existing SSE frame contract with `conversation_id`/`thread_id`/`run_id` on the `turn` frame, and `GET /chat/stream/resume` works with `turn_id` and `after` (session_id optional) with no gap, duplicate or resend.
- [ ] AC-9: A consent answer routes to the thread holding the pending consent, `/conversation/pending-consent` returns the answerable pending consent (or 404), the legacy per-session consent route still works, and expired/denied approvals never execute.
- [ ] AC-10: Goal/background results surface in the one conversation per the approved option; the existing goals API and mobile Goals behaviour remain functional; `loop_events` keeps its opt-in pseudonymized trace contract and never mixes with debug events.
- [ ] AC-11: `CONTEXT.md`, `docs/specs/architecture.md`, `docs/specs/agentic-loop.md`, the sessions/API specs and an ADR record the sessionless model, migration, compatibility and debug seam; tests cover model/repositories, routes, context invariants, debug events, migration and mobile compatibility.

## Premises

Measured on 2026-12-29 from the worktree root on `feat-281-sessionless-conversation` at base
`664cc23`; every command is read-only.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | Sessions are the persisted conversation unit; every message has a non-null session FK. | `grep -n "CREATE TABLE IF NOT EXISTS sessions\|session_id UUID NOT NULL REFERENCES sessions" migrations/002_sessions.sql` | `4:CREATE TABLE IF NOT EXISTS sessions (`<br>`18:    session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,` | Confirmed |
| P2 | ContextBuilding reads history from one session and caps it at 20 messages / 10 facts. | `grep -n "max_messages: int\|max_facts: int\|get_messages(" src/cortex/agentic/context_builder.py` | `45:        max_messages: int = 20,`<br>`46:        max_facts: int = 10,`<br>`78:        messages = await self._session_repository.get_messages(` | Confirmed |
| P3 | The chat loop reads and persists against one session; goal mode creates its own anonymous session. | `grep -n "history = await self._session_repository.get_messages\|MessageRole.USER, user_message\|session_id = uuid4()" src/cortex/agentic/loop.py` | `204:            history = await self._session_repository.get_messages(`<br>`219:                session_id, MessageRole.USER, user_message`<br>`622:        session_id = uuid4()  # Create session for goal` | Confirmed |
| P4 | The turn buffer is process-local, one per session, 2000 frames, 10-minute lazy TTL. | `grep -n "MAX_FRAMES = \|TURN_TTL = \|_sessions: dict" src/cortex/execution/turns.py` | `37:MAX_FRAMES = 2000`<br>`38:TURN_TTL = timedelta(minutes=10)`<br>`147:        self._sessions: dict[UUID, _Turn] = {}` | Confirmed |
| P5 | Pending consent is process memory keyed by session id, TTL 900 s. | `grep -n "_pending: dict\|def pending_consent\|consent_ttl_seconds: float" src/cortex/tools/access_client.py` | `80:        consent_ttl_seconds: float = 900.0,`<br>`95:        self._pending: dict[UUID, PendingConsent] = {}`<br>`132:    def pending_consent(self, session_id: UUID) -> PendingConsent \| None:` | Confirmed |
| P6 | The Flutter client creates/list/opens/ends/resumes sessions, reads pending consent per session, and sends `session_id` on chat and resume. | `grep -n "Future<Session> createSession\|Future<List<Session>> listSessions\|Future<PendingConsent?> pendingConsent\|'session_id': sessionId" mobile/lib/src/api/cortex_api.dart` | `57:  Future<Session> createSession();`<br>`60:  Future<List<Session>> listSessions({int limit});`<br>`97:  Future<PendingConsent?> pendingConsent(String sessionId);`<br>`299:      ..body = jsonEncode(<String, Object?>{'message': message, 'session_id': sessionId});`<br>`312:        'session_id': sessionId,` | Confirmed |
| P7 | Goals are an independent table/API with no session/thread link. | `grep -n "session_id" src/cortex/goals/*.py src/cortex/api/routes/goals.py \|\| echo "(no session_id in goals)"; grep -n "CREATE TABLE IF NOT EXISTS goals" migrations/005_api_and_minions.sql` | `(no session_id in goals)`<br>`33:CREATE TABLE IF NOT EXISTS goals (` | Confirmed |
| P8 | No thread/run/debug table or `thread_id` exists. | `grep -rnE "CREATE TABLE IF NOT EXISTS (threads\|runs\|debug_events)\|thread_id" migrations src/cortex \|\| echo "no thread/run/debug_events table or thread_id"` | `no thread/run/debug_events table or thread_id` | Confirmed |
| P9 | No debug route exists in the API or execution layer. | `grep -rn "debug" src/cortex/api src/cortex/execution \|\| echo "no debug references in api/execution"` | `no debug references in api/execution` | Confirmed |
| P10 | The API runs in one uvicorn process (no workers), so a process-local turn buffer is visible to reconnects. | `grep -c "workers" src/cortex/__main__.py Dockerfile docker-compose.yml; grep -n "uvicorn.Server(config)" src/cortex/__main__.py` | `src/cortex/__main__.py:0`<br>`Dockerfile:0`<br>`docker-compose.yml:0`<br>`28:        server = uvicorn.Server(config)` | Confirmed |
| P11 | `loop_events` is opt-in, pseudonymized before insert and retention-deleted; it is not a clear-text debug store. | `grep -n "if trace_enabled and recorder is not None\|_PII_FIELDS: dict\|DELETE FROM loop_events" src/cortex/execution/module.py src/cortex/trace/recorder.py src/cortex/trace/repository.py` | `src/cortex/execution/module.py:171:            if trace_enabled and recorder is not None`<br>`src/cortex/trace/recorder.py:67:_PII_FIELDS: dict[type[LoopEvent], tuple[str, ...]] = {`<br>`src/cortex/trace/repository.py:84:                "DELETE FROM loop_events WHERE created_at < $1",` | Confirmed |
| P12 | Memory facts/concepts have no session/thread scope; `session_id` is only a relevance boost. | `(grep -n "session_id" migrations/003_facts.sql \|\| echo "(no session_id in facts schema)"); grep -n "def _calculate_relevance_score" -A 16 src/cortex/memory/context_provider.py \| head -20` | `(no session_id in facts schema)`<br>`239:    def _calculate_relevance_score(self, fact: Fact, query: str, session_id: UUID \| None) -> float:`<br>`251:        if session_id and fact.payload.get("session_id"):` | Confirmed |
| P13 | Auth is one bearer API key from `api_keys`; there is no user/device identity or per-user conversation. | `grep -n "TOKEN_HEADER\|async def get_api_key\|FROM api_keys" src/cortex/api/auth.py \| head -6` | `17:TOKEN_HEADER = APIKeyHeader(name="Authorization", auto_error=False)`<br>`42:async def get_api_key(`<br>`85:                "SELECT id, key_hash, name FROM api_keys WHERE key_hash = $1 AND revoked_at IS NULL",` | Confirmed |
| P14 | Existing tests pin the session, chat, turn-resume and turn-buffer contracts. | `grep -h "def test_" tests/unit/api/test_sessions_routes.py tests/unit/api/test_chat_stream.py tests/unit/api/test_chat_stream_resume.py tests/unit/execution/test_turn_buffer.py \| wc -l` | `56` | Confirmed |
| P15 | The resume route and turn buffer are addressed by `session_id` today; sessionless resume must resolve `turn_id` to a thread or keep `session_id` optional. | `sed -n '191,212p' src/cortex/api/routes/chat.py; grep -n "def open(self, session_id" src/cortex/execution/turns.py` | `191:@router.get(`<br>`192:    "/stream/resume",`<br>`204:async def chat_stream_resume(`<br>`205:    session_id: UUID,`<br>`150:    def open(self, session_id: UUID, user_message: str) -> str:` | Confirmed |
| P16 | Existing sessions already carry `metadata` and `trace_enabled`, so additive thread fields do not break old rows. | `grep -n "metadata JSONB\|trace_enabled" migrations/004_sessions.sql migrations/007_traces.sql` | `migrations/004_sessions.sql:11:    metadata JSONB DEFAULT '{}'`<br>`migrations/007_traces.sql:7:ALTER TABLE sessions ADD COLUMN IF NOT EXISTS trace_enabled BOOLEAN NOT NULL DEFAULT false;` | Confirmed |
| P17 | Notifications exist only for goal terminal states and consent requests; there is no background/topic result notification kind. | `grep -n "GOAL_COMPLETED\|GOAL_FAILED\|CONSENT_REQUESTED" src/cortex/notifications/publisher.py \| head -6` | `38:    if event_type in (EventTypes.GOAL_COMPLETED.value, EventTypes.GOAL_FAILED.value):`<br>`42:        completed = event_type == EventTypes.GOAL_COMPLETED.value`<br>`56:    if event_type == EventTypes.CONSENT_REQUESTED.value:` | Confirmed |
| P18 | Migration order is sorted SQL in per-file transactions and a pre-migration backup runs by default. | `grep -n "backup_on_migration\|sorted(MIGRATIONS_DIR.glob\|async with conn.transaction" src/cortex/db/migrations/runner.py` | `38:    When migrations are pending and ``safety.backup_on_migration`` is set, a`<br>`69:        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))`<br>`72:        if pending and settings.safety.backup_on_migration:`<br>`83:            async with conn.transaction():` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Conversation` | no — singleton created at boot/migration, never ended | — |
| `Thread` | yes — reuses the existing session lifecycle (`created` → `active` → `idle` → `ended`) with hidden kinds | required, see [Thread](#thread) |
| `Run` | yes — one execution per chat turn/goal/background task with a new run status | required, see [Run](#run) |
| `Debug event` | no — append-only immutable record | — |
| `Turn buffer` | yes — existing #251 lifecycle, unchanged by this feature | required (unchanged), see [Turn buffer](#turn-buffer) |
| `Pending consent` | yes — existing lifecycle, now routed by conversation | required (unchanged), see [Pending consent](#pending-consent) |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `GET /conversation` | route | design-time — `cortex.api.routes.conversation.get_conversation` | planned phase 6 |
| `GET /conversation/pending-consent` | route | design-time — `get_conversation_pending_consent` | planned phase 6 |
| `POST /chat/stream` | route | `src.cortex.api.routes.chat.chat_stream` | `src/cortex/api/routes/chat.py:113` |
| `GET /chat/stream/resume` | route | `src.cortex.api.routes.chat.chat_stream_resume` | `src/cortex/api/routes/chat.py:204` |
| `GET /sessions/{session_id}/pending-consent` | route | `src.cortex.api.routes.sessions.get_pending_consent` | `src/cortex/api/routes/sessions.py` |
| `Conversation` | entity | design-time — `cortex.sessions.models.Conversation` | planned phase 6 |
| `Thread` | entity | `src.cortex.sessions.models.Session` (extended as the thread) | `src/cortex/sessions/models.py:40` |
| `Run` | entity | design-time — `cortex.observability.models.Run` | planned phase 6 |
| `DebugEvent` | entity | design-time — `cortex.observability.models.DebugEvent` | planned phase 6 |
| `ContextBuilder` | symbol | `src.cortex.agentic.context_builder.ContextBuilder` | `src/cortex/agentic/context_builder.py:20` |
| `AgentLoop` | symbol | `src.cortex.agentic.loop.AgentLoop` | `src/cortex/agentic/loop.py:48` |
| `ExecutionModule` | symbol | `src.cortex.execution.module.ExecutionModule` | `src/cortex/execution/module.py:31` |
| `TurnBuffer` | symbol | `src.cortex.execution.turns.TurnBuffer` | `src/cortex/execution/turns.py:136` |
| `PostgresSessionRepository` | symbol | `src.cortex.sessions.repository.PostgresSessionRepository` | `src/cortex/sessions/repository.py:14` |
| `SidecarToolExecutor` | symbol | `src.cortex.tools.access_client.SidecarToolExecutor` | `src/cortex/tools/access_client.py:61` |
| `sessions`, `messages` | entity | existing tables | `migrations/002_sessions.sql`, `migrations/004_sessions.sql` |
| `loop_events` | entity | existing trace table, untouched | `migrations/007_traces.sql` |
| `conversations`, `runs`, `debug_events` | entity | design-time — new additive tables | planned phase 6 |
| `ThreadRouter` | symbol | design-time — `cortex.execution` routing seam | planned phase 6 |
| `DebugRecorder` / `DebugSink` | symbol | design-time — `cortex.observability` recorder and `agentic` probe protocol | planned phase 6 |
| `GET /debug/threads`, `GET /debug/threads/{thread_id}`, `GET /debug/runs/{run_id}`, `GET /debug/runs/{run_id}/events` | route | design-time — read-only debug seam | planned phase 6 |
| `ObservabilityService` / `DebugRecorder` | symbol | design-time — `cortex.observability` published interface | planned phase 6 |
| `Flutter mobile client` | external | `cortex_mobile` HTTP client | `mobile/lib/src/api/cortex_api.dart` |
| `LLM provider` | external | OpenAI-compatible provider | `cortex.llm` |

### Flow

Sessionless interactive turn (one visible conversation, hidden routing):

```mermaid
flowchart LR
  Client[Client] -->|POST /chat/stream, no session_id| API[API]
  API --> Router[ThreadRouter]
  Router -->|pending consent| ConsentThread[Thread with pending consent]
  Router -->|deterministic/topic routing| Choice{Existing thread or new topic thread?}
  Choice -->|reuse| Thread[Thread]
  Choice -->|new| NewThread[Create topic thread]
  NewThread --> Thread
  ConsentThread --> Thread
  Thread --> Run[Create Run]
  Run --> Context[ContextBuilder]
  Context --> Memory[Memory bundle + tools]
  Context --> Debug[DebugRecorder]
  Run --> Reasoner[Reasoner]
  Reasoner --> Debug
  Reasoner --> LoopExec[LoopExecutor]
  LoopExec --> Tools[Tools / host sidecar]
  Tools --> Debug
  LoopExec --> Persist[Persist messages to thread]
  Run --> Done[SSE turn frames + TurnBuffer]
  Done --> Client
```

Goal/background hidden run and conversation projection:

```mermaid
flowchart LR
  Owner[Owner / API client] -->|POST /goals or background trigger| Exec[ExecutionModule]
  Exec --> Thread[Create goal/background thread]
  Thread --> Run[Create Run + start loop]
  Run --> Debug[DebugRecorder events]
  Run --> Report[Append visible report turn to Conversation]
  Report --> Conversation[Single Conversation projection]
  Debug --> DebugAPI[Read-only Debug API]
  Thread --> Conversation
```

Legacy compatibility path (unchanged contract):

```mermaid
flowchart LR
  OldClient[Existing Flutter client] -->|POST /sessions| LegacyThread[Legacy thread kind=legacy]
  OldClient -->|POST /chat/stream + session_id| LegacyThread
  LegacyThread --> Loop[AgentLoop on that thread]
  Loop --> Buffer[Per-thread TurnBuffer]
  OldClient -->|GET /chat/stream/resume session_id| Buffer
  OldClient -->|GET /sessions/{id}/pending-consent| Pending[PendingConsent keyed by thread id]
```

### Sequence

Sessionless chat turn (new canonical path, Q1=A and Q5=A):

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant API as API
  participant EX as ExecutionModule
  participant RT as ThreadRouter
  participant S as sessions
  participant O as observability
  participant CB as ContextBuilder
  participant M as memory
  participant R as Reasoner
  participant T as tools / ConsentGate
  participant TB as TurnBuffer

  C->>API: POST /chat/stream {message, no session_id}
  API->>EX: start_sessionless_turn(message, ...)
  EX->>RT: route(conversation, message)
  RT->>S: find pending consent / ask_user / open threads
  S-->>RT: thread candidates
  RT-->>EX: target thread (existing or new topic)
  EX->>S: ensure thread belongs to default Conversation
  EX->>O: start_run(conversation_id, thread_id, "chat")
  EX->>CB: build(thread_id, conversation_id, run_id, message, mode=CHAT)
  CB->>S: read thread window + summaries + main continuity
  CB->>M: get_memory_context(session_id=thread_id, query, max_facts=10)
  M-->>CB: MemoryContext bundle
  CB-->>EX: Context + block manifest
  EX->>O: record(context_assembled, prompt)
  EX->>R: reason_stream(context)
  R-->>EX: Decision / text deltas
  EX->>O: record(model_response, tool_start)
  alt EXECUTE_TOOLS
    EX->>T: execute tool calls
    T-->>EX: ToolResult (or consent_required halt)
    EX->>O: record(tool_done / consent_requested)
    EX->>S: persist assistant tool_calls + tool_results (run_id)
  else RESPOND
    EX->>S: persist assistant answer (run_id)
  end
  EX->>O: finish_run(status, usage, latency)
  EX->>TB: append wire frames / complete
  TB-->>C: SSE frames (id: seq, turn, thinking, text, tool, done, error)
```

Goal/background hidden run and report turn (Q7=A and Q10=A):

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant API as API
  participant EX as ExecutionModule
  participant S as sessions
  participant O as observability
  participant G as goals
  participant L as AgentLoop

  C->>API: POST /goals {description}
  API->>EX: create_goal(description)
  EX->>G: create(goal)
  EX->>S: create thread kind=goal linked to default Conversation
  EX->>O: start_run(conversation_id, goal_thread_id, "goal", goal_id)
  EX->>L: run_goal(goal_id, thread_id)
  L-->>EX: GoalResult (or failed)
  EX->>O: record(run_finished) / finish_run
  EX->>S: append assistant report turn to main thread
  EX-->>API: Goal
  API-->>C: goal response (existing shape)
```

Legacy compatibility turn (existing Flutter client, unchanged contract):

```mermaid
sequenceDiagram
  autonumber
  participant C as Existing Flutter client
  participant API as API
  participant IS as InteractionService
  participant S as sessions
  participant EX as ExecutionModule
  participant TB as TurnBuffer
  participant CG as ConsentGate

  C->>API: POST /sessions
  API->>S: create thread kind=legacy linked to Conversation
  S-->>API: SessionResponse (unchanged)
  C->>API: POST /chat/stream {message, session_id}
  API->>IS: get_session + get_or_create_session (unchanged)
  API->>EX: start_turn(session_id, ...) (unchanged)
  EX->>S: legacy thread history + persistence
  EX->>TB: per-thread buffer (unchanged)
  TB-->>C: SSE frames (turn frame gains additive ids)
  C->>API: GET /chat/stream/resume?session_id=&turn_id=&after=
  API->>EX: resume_turn(session_id, turn_id, after)
  C->>API: GET /sessions/{id}/pending-consent
  API->>CG: pending_consent(thread_id) (unchanged)
```

### State machines

### Thread

```mermaid
stateDiagram-v2
  %% Thread
  [*] --> Created : conversation created / legacy migration / router
  Created --> Active : first message or run starts
  Active --> Idle : run completes / inactivity
  Idle --> Active : routed message or resumed run
  Active --> Ended : legacy session end / thread closed
  Idle --> Ended : legacy session end / thread closed
  Ended --> [*]
```

### Run

```mermaid
stateDiagram-v2
  %% Run
  [*] --> Pending : run created
  Pending --> Running : execution starts
  Running --> Completed : RESPOND / goal completed / stream done
  Running --> Failed : error / max_iterations / goal failed
  Running --> Cancelled : shutdown / explicit cancel
  Completed --> [*]
  Failed --> [*]
  Cancelled --> [*]
```

A halted consent or ask_user turn finishes its HTTP turn as Completed with a stop reason in the
run metadata; the pending consent remains in the sidecar and is resolved by the next routed turn.

### Turn buffer

```mermaid
stateDiagram-v2
  %% Turn buffer
  [*] --> Running : turn opened
  Running --> Complete : terminal frame (done / error)
  Running --> Expired : TTL / frame cap / superseded
  Complete --> Expired : TTL / superseded
  Expired --> [*]
```

### Pending consent

```mermaid
stateDiagram-v2
  %% Pending consent
  [*] --> Pending : consent_required
  Pending --> Approved : owner approves call
  Pending --> ApprovedSession : owner approves session
  Pending --> Denied : owner denies
  Pending --> Expired : TTL elapsed
  Pending --> Denied : expired approval answered
  Approved --> [*]
  ApprovedSession --> [*]
  Denied --> [*]
  Expired --> [*]
```

## Implementation decisions

- **D1 — Conversation and thread storage.** A `conversations` table holds one default conversation
  per installation (a deterministic default row created by migration). Existing `sessions` rows
  become hidden **threads**: add `conversation_id` (FK, backfilled, then `NOT NULL`), `kind`
  (`main`, `topic`, `goal`, `background`, `legacy`), `title` and `summary` (plus
  `summary_through_message_id` for bounded summarization). Existing `state` (`created`/`active`/
  `idle`/`ended`), `metadata` and `trace_enabled` stay. The most recently active non-ended session
  becomes `main`; if none exists, migration creates a fresh active `main` thread. The visible
  conversation is a read model over threads of the default conversation; no thread list is a user
  concept.
- **D2 — Run model.** Add a `runs` table (or the observability module's owned store) with `id`,
  `conversation_id`, `thread_id`, `kind` (`chat`/`goal`/`background`), `status`, optional
  `goal_id`, `started_at`, `ended_at`, token totals, `latency_ms`, `error` and metadata. Every chat
  turn, goal execution and background task creates a run; every message persisted by a run carries
  its `run_id` (nullable for legacy rows). Runs are not visible as a user concept; they are the
  unit of debug inspection.
- **D3 — Additive migration.** Add one migration that creates the new tables and columns, inserts
  the default conversation, backfills every existing session/message, and leaves `sessions`,
  `messages`, `goals`, `loop_events`, `rules`, `facts` and all existing rows intact. Backfill is
  idempotent; the existing pre-migration backup path runs first. No table is renamed or dropped;
  old `session_id` columns and FKs remain the thread link.
- **D4 — Compatibility contract.** Keep every existing `/sessions`, `/chat`, `/chat/stream`,
  `/chat/stream/resume` and `/sessions/{id}/pending-consent` route shape, status code and payload
  field. An old client's session id is a thread id; its chat runs against that thread with today's
  context window and today's TurnBuffer/PendingConsent semantics. `POST /sessions` creates a
  hidden thread (`kind='legacy'`) linked to the default conversation and returns the same
  `SessionResponse`. The existing mobile client therefore does not break in this delivery.
- **D5 — Sessionless API.** Add `GET /conversation` returning the one conversation identity and a
  paginated, chronologically ordered projection of visible turns across its threads (each turn
  names its thread/run ids), and `GET /conversation/pending-consent` returning the answerable
  pending consent across the conversation or 404. `POST /chat` and `POST /chat/stream` accept an
  omitted `session_id`; when omitted the server routes the message to a thread (D6). The `turn`
  SSE frame keeps its existing `turn_id` and `session_id` fields (set to the resolved thread id for
  compatibility) and adds `conversation_id`, `thread_id` and `run_id`; existing clients ignore
  unknown fields. `GET /chat/stream/resume` keeps its existing query and response semantics;
  `session_id` becomes optional and may be resolved from `turn_id` in the in-memory turn registry.
  No user-facing session list is required by the new routes.
- **D6 — Hidden thread creation and routing.** Main thread is the default. A goal creation creates
  a `goal` thread and goal run linked to the goal (replacing the anonymous `uuid4()` session in
  goal mode). A background task creates a `background` thread and run through the same execution
  seam. A message that parses as a consent answer routes to the thread that holds the conversation's
  pending consent before any topic logic. Interactive topic routing follows the owner's Q5 answer;
  whichever policy is chosen, every routing decision is a debug event naming the source/target
  thread and the reason. Thread titles are derived from the first message/topic or goal
  description and stored for search.
- **D7 — Context assembly and memory.** Extend `ContextBuilder` to build for a run with
  `conversation_id`, `thread_id` and `run_id`, composing explicit bounded blocks:
  1. target thread's last `max_messages - 1` messages (default 20);
  2. the target thread's stored summary;
  3. bounded summaries of sibling threads in the same conversation (default at most 5 summaries,
     each at most 2000 chars; exact constants pinned in phase 5);
  4. when the target is not the main thread, a bounded main-thread continuity window;
  5. the existing `MemoryContext` bundle (facts max 10, personality, ambient, rules, inferred
     context) and precondition-filtered tools; goal context in goal mode.
  D4/D5 keep the old single-thread path unchanged for legacy sessions. The context carries a
  manifest of blocks (source, item count, chars, truncated flag, dropped reason) and keeps existing
  `degraded_dimensions`; the manifest is recorded as a debug event and no truncation is silent.
  Thread summaries are produced from persisted thread messages by an injected summarizer, bounded
  and stored with the message watermark; a summarizer failure degrades to the prior summary and is
  recorded, never breaking the turn.
- **D8 — Consent and pending-consent survival.** `PendingConsent` stays owned by the sidecar
  executor and keyed by the thread id (`session_id` on the old wire); no schema or TTL change. The
  conversation-level consent read scans threads of the conversation (at most one answerable
  interactive pending is expected; multiple are all returned? phase 5 will pin the response shape).
  A consent answer is routed to the owning thread and the loop's verbatim re-issue/denial/expiry
  behaviour is unchanged. Legacy `/sessions/{id}/pending-consent` remains byte-compatible.
- **D9 — Debug seam.** Add a new `observability` module (group-3 consumer, same layer as trace)
  owning `runs` and `debug_events`, plus an `agentic`-side `DebugSink`/probe protocol injected by
  the composition root. The loop, context builder and executor emit structured events scoped to a
  run: `run_started`, `thread_routed`, `context_assembled` (blocks + manifest), `prompt`
  (messages/tools/model), `model_response` (decision/text/reasoning, usage, latency),
  `tool_start`/`tool_done` (name, call id, arguments, output/error, duration),
  `consent_requested`/`consent_resolved`, `thread_summary_updated`, `error`, `run_finished`.
  Events are append-only with monotonic per-run `seq` and links to conversation/thread/run.
  `loop_events` and `TraceRecorder` remain untouched and separate; a debug event never writes to
  `loop_events` and vice versa.
- **D10 — Debug API (minimal seam for the future panel).** Add authenticated, read-only endpoints
  `GET /debug/threads` (filter by kind/status and search by title/summary/message text),
  `GET /debug/threads/{thread_id}` (thread metadata, summary, runs and message references),
  `GET /debug/runs/{run_id}` (run record) and `GET /debug/runs/{run_id}/events` (ordered debug
  events). They read through the sessions and observability doors, return no policy and require the
  existing bearer auth. Full debug panel UI and advanced filters belong to workstream 2. Payload
  content and retention follow the owner's Q8/Q9 answers.
- **D11 — Goal/background surfacing.** Goals create a goal thread/run and keep `/goals` and the
  mobile Goals tab working. How a terminal goal/background result appears in the single
  conversation (inline report turn, notification only, or full projection) follows the owner's
  Q7/Q10 answers. Existing notifications still fire for goal terminal states and consent requests.
- **D12 — Module boundaries and composition.** `sessions` owns the conversation/thread/message
  tables and conversation read model; `observability` owns runs/debug_events and their recorder;
  `execution` owns routing and turn orchestration and calls both through their published doors;
  `agentic` receives the pure `DebugSink` protocol (defined in `agentic`/shared, so no upward
  import) and context manifest types, and never imports `observability`; `api` reads through the
  published doors. Update `pyproject.toml` import-linter contracts in phase 3/6, with tests that can
  fail on an upward import or a second writer of a stored table.
- **D13 — Documentation and glossary.** `CONTEXT.md` gains the resolved terms `Conversation`,
  `Thread`, `Run`, `Debug event`, `Thread summary`, `Legacy session` and the routing term chosen by
  the owner; `architecture.md`, `agentic-loop.md` and the sessions/API specs move with the code.
  An ADR records the sessionless model, the additive migration and the compatibility decision.

## System Architecture

### Module map

Branch of `modular-monolith`: **FEATURE** on the existing monolith (fitness function in
`pyproject.toml` `[tool.importlinter]`, tests in `tests/unit/test_module_boundaries.py`). `+` marks
a new module, `~` a changed interface/data/edge, `-` removed; unchanged dependencies are named in
`Depends on` without a marker.

| Module | Bounded context (`CONTEXT.md`) | Published interface | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| `sessions` (`cortex.sessions`) `~` | Conversation · Thread · Message | `cortex.sessions`: existing `SessionRepository` / legacy `Session` surface unchanged, plus `Conversation`, `Thread`, `ThreadKind`, `ConversationRepository`, `ThreadRepository`, `ConversationReadModel` | `conversations`, `sessions` (threads; extended), `messages` (adds nullable `run_id`) | `db`, `shared` | — |
| `observability` (`cortex.observability`) `+` | Observability & Debug — Run · Debug event | `cortex.observability`: `ObservabilityService`, `RunRepository`, `DebugEventRepository`, `Run`, `DebugEvent`, `RunKind`, `RunStatus`, `DebugEventType` | `runs`, `debug_events` | `db`, `config`, `shared` | — (called through the door; no bus event) |
| `execution` (`cortex.execution`) `~` | Agentic Loop · Turn buffer · Thread routing | `cortex.execution`: `ExecutionModule` (existing chat/goal + sessionless turn resolution, `resume_turn`, `TurnBuffer`/`TurnStream`/`WireFrame`), `ThreadRouter` behind the door | the per-thread turn buffer (process memory, not a table) | `agentic`, `sessions`, `goals`, `observability` `+`, `trace` (unchanged) | `goal.*` (existing) |
| `agentic` (`cortex.agentic`) `~` | Agentic Loop · Context | `ContextBuilder.build(...) -> Context` (adds run/thread/conversation context and the block manifest); `AgentLoop` accepts an injected `DebugSink` protocol and run context; `DebugSink` protocol lives here | — | `sessions`, `memory`, `tools`, `rules`, `llm`, `shared` (unchanged) | — |
| `api` (`cortex.api`) `~` | Route layer | existing `/sessions*`, `/goals*`, `/notifications*` unchanged; sessionless `POST /chat`, `POST /chat/stream`, `GET /chat/stream/resume` (optional `session_id`), new `GET /conversation`, `GET /conversation/pending-consent`, read-only `/debug/threads*` and `/debug/runs*` | — | `execution`, `sessions`, `observability` `+`, `interaction`, `shared`, `tools` (ConsentGate injected; type-only) | — |
| `goals` (`cortex.goals`) | Goals — Goal | unchanged (`GoalRepository`, `Goal`, `GoalStatus`) | `goals`, `goal_steps` | `db` | `goal.created` (consumed, existing) |
| `trace` (`cortex.trace`) | Trace & Audit — Trace | unchanged (`TraceRecorder`, `TraceRepository`, `loop_events`) | `loop_events` | `db`, `llm` | — |

Changed edges (a diff on `architecture.md` § module map):

| Consumer | Was | Becomes | Edge |
|---|---|---|---|
| `execution` | imported `agentic`, `sessions`, `goals`, `trace` | also calls the `observability` door for run/debug lifecycle | `+ execution -> observability` |
| `api` | imported `execution`, `sessions`, `interaction` | also reads `observability` for debug endpoints and calls `sessions` for the conversation read model | `+ api -> observability`; `~ api -> sessions` |
| `sessions` | `SessionRepository` on sessions/messages | adds `ConversationRepository` / `ThreadRepository` / `ConversationReadModel` peer methods; legacy methods stay | `~ execution -> sessions`, `~ api -> sessions`, `~ agentic -> sessions` |
| `agentic` | `ContextBuilder` read one session window | reads thread window + summaries + main continuity through the sessions door | `~ agentic -> sessions` |

The `shared` kernel gains no domain concept: the `DebugSink` protocol belongs to `agentic`, is
structurally satisfied by the observability recorder and is wired by `main`; there is **no** edge
`agentic -> observability` and **no** edge `observability -> agentic` (both depend on
`shared`/`db`/`config` only). The graph stays acyclic: `observability` sits in group 3 beside
`eval` and `trace`; `execution` and `api` (group 2) import down to it, and `observability` imports
only down to `db`, `config`, `shared`.

```mermaid
flowchart LR
  api --> execution
  api --> sessions
  api --> interaction
  api -->|+ new| observability
  execution --> agentic
  execution --> sessions
  execution --> goals
  execution --> trace
  execution -->|+ new| observability
  agentic --> sessions
  agentic --> memory
  agentic --> tools
  agentic --> rules
  observability --> db
  observability --> config
  sessions --> db
```

### Model

The flow, sequence and state diagrams live in the spec's `## Model` (above); this section owns the
contracts they refer to and does not duplicate the diagrams.

### Endpoint contracts

```text
GET /conversation?limit=50&before=<instant>
  Response: {
    conversation: { id: UUID, title: string, created_at: instant },
    turns: [ ConversationTurn ],
    next_before: instant | null
  }
  ConversationTurn: {
    thread_id: UUID,
    run_id: UUID | null,
    thread_kind: "main" | "topic" | "legacy",
    started_at: instant,
    messages: [ { id: UUID, role: string, content: string,
                  tool_calls?: object[], tool_call_id?: string | null,
                  created_at: instant } ]
  }
  Behaviour: the one Conversation of the installation; visible turns across its
             `main`, `topic` and `legacy` threads, ordered chronologically and grouped
             by (thread, run) so one run's messages never interleave with another's.
             Internal `goal`/`background` thread transcripts are excluded; a completed
             goal/background report is a message in the `main` thread. `limit` is the
             number of turns (default 50, max 200); `before` is an exclusive upper bound
             on a turn's first-message timestamp; `next_before` is null when no older
             turn remains.
  Errors:   401 — unauthorized
            422 — malformed limit/before

GET /conversation/pending-consent
  Response: {
    conversation_id: UUID, thread_id: UUID, session_id: UUID,
    run_id: UUID | null, tool_name: string, tool_call_id: string,
    question: string, options: [string]
  }
  Behaviour: the answerable pending consent across the conversation's interactive threads;
             `session_id` equals `thread_id` (legacy wire name). If several are answerable,
             returns the one with the earliest `expires_at`; `options` is exactly CONSENT_OPTIONS
             (`approve`, `approve for this session`, `deny`). Read-only.
  Errors:   401 — unauthorized
            404 { error: "not_found", detail: "No pending consent" }

POST /chat
  Request:  { message: string, session_id?: UUID, mode?: "chat" | "goal",
              max_iterations?: int, stream?: bool }  (existing ChatRequest shape)
  Response: { session_id: UUID, conversation_id: UUID, thread_id: UUID, run_id: UUID,
              message: string, iterations: int, tools_used: [string] }
  Behaviour: session_id supplied -> legacy thread path, unchanged; session_id omitted ->
             sessionless routing (pending consent/ask_user wait, else deterministic +
             topic router) creates/uses a thread and a run in the default Conversation.
             `session_id` in the response is the resolved thread id.
  Errors:   401 — unauthorized
            404 { error: "not_found", detail: "Session not found" } — supplied session_id unknown
            422 — validation error
            500 — internal error (existing shape)

POST /chat/stream
  Request:  same as POST /chat
  Response: text/event-stream; every frame `id: <seq>` from 1; seq 1 event `turn` with
            { turn_id: UUID, session_id: UUID, conversation_id: UUID,
              thread_id: UUID, run_id: UUID };
            then the shipped frames unchanged:
            thinking | text | tool_start | tool_done | ask_user | consent_requested | done | error
  Behaviour: detached turn in execution; sessionless routing when session_id is omitted;
             one buffer per resolved thread; legacy session_id path unchanged; a new turn
             supersedes that thread's previous buffer.
  Errors:   401, 404 not_found (supplied unknown session_id), 422, same as POST /chat

GET /chat/stream/resume?turn_id=<uuid>&after=<integer>[&session_id=<uuid>]
  Response: text/event-stream; replays buffered frames with seq > after, then continues
            live while the turn runs until done/error; same frame names and id: <seq>.
  Behaviour: `session_id` stays accepted and optional. When omitted, the server resolves the
             thread from `turn_id`; when supplied, the legacy per-thread check is unchanged.
             Resume appends no user message and re-issues no tool call.
  Errors:   401 — unauthorized
            404 { error: "not_found", detail: "Session not found" } — supplied session_id unknown
            404 { error: "no_resumable_turn", detail: … } — absent/expired/capped/superseded,
                 wrong turn_id, after past the last frame, or unknown turn_id when session_id omitted
            422 — missing or malformed turn_id/after/session_id

GET /debug/threads?q=<text>&kind=<kind>&state=<state>&limit=50&before=<instant>
  Response: { items: [ DebugThreadSummary ], next_before: instant | null }
  DebugThreadSummary: { id: UUID, conversation_id: UUID, kind: string, state: string,
                        title: string, summary: string | null, message_count: int,
                        run_count: int, last_activity_at: instant, created_at: instant }
  Behaviour: read-only search/filter over all hidden threads (main/topic/goal/background/legacy);
             `q` searches title, summary and message content via Postgres full-text search;
             `kind`/`state` filter exactly; `limit` default 50 max 200; `before` exclusive.
  Errors:   401 — unauthorized
            422 — malformed filter/limit

GET /debug/threads/{thread_id}?limit=50&before=<instant>
  Response: { thread: DebugThreadSummary, runs: [ Run ], messages: [ Conversation message with
              thread_id/run_id ] }
  Behaviour: full inspectable hidden thread; messages paginated by limit (default 50, max 200),
             `runs` newest first; read-only.
  Errors:   401, 404 { error: "not_found", detail: "Thread not found" }, 422

GET /debug/runs/{run_id}
  Response: { run: Run }
  Run: { id, conversation_id, thread_id, kind, status, stop_reason, goal_id,
         started_at, ended_at, latency_ms, prompt_tokens, completion_tokens,
         total_tokens, error, metadata }
  Errors:   401, 404 { error: "not_found", detail: "Run not found" }

GET /debug/runs/{run_id}/events?after_seq=<int>&limit=500
  Response: { events: [ DebugEvent ], next_after_seq: int | null }
  DebugEvent: { id, run_id, conversation_id, thread_id, seq, event_type, payload, created_at }
  Behaviour: ordered by seq; events with seq > after_seq; `limit` default 500 max 2000;
             read-only; all debug routes require the existing bearer token and never accept a
             mutating method.
  Errors:   401, 404 { error: "not_found", detail: "Run not found" }, 422

Existing routes kept unchanged:
  POST /sessions | GET /sessions | GET /sessions/{id} | POST /sessions/{id}/messages |
  POST /sessions/{id}/end | POST /sessions/{id}/resume | GET /sessions/{id}/pending-consent |
  POST /goals | GET /goals | GET /goals/{id} | /notifications/subscriptions | /health
```

### Data model

**Migration `014_sessionless_conversation.sql` — additive and idempotent.** Existing tables,
columns, rows, `loop_events`, `goals` and the trace store are not renamed, dropped or rewritten.
Cross-module references are bare UUIDs (module law 3); only same-module references use FKs.

```sql
-- conversations: one default conversation per install (deterministic id)
CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'Cortex',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata JSONB NOT NULL DEFAULT '{}'
);
INSERT INTO conversations (id, title)
VALUES ('00000000-0000-0000-0000-000000000001', 'Cortex')
ON CONFLICT (id) DO NOTHING;

-- sessions become hidden threads (additive columns; existing rows backfilled)
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS conversation_id UUID REFERENCES conversations(id) ON DELETE CASCADE;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS kind VARCHAR(20) NOT NULL DEFAULT 'legacy';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS title TEXT NOT NULL DEFAULT '';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary TEXT;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS summary_through_message_id UUID REFERENCES messages(id) ON DELETE SET NULL;
UPDATE sessions SET conversation_id = '00000000-0000-0000-0000-000000000001'
 WHERE conversation_id IS NULL;
ALTER TABLE sessions ALTER COLUMN conversation_id SET NOT NULL;
-- one main thread per conversation; the busiest/latest active legacy session becomes main,
-- otherwise insert a fresh active main row (idempotent guarded block in the migration).
CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_one_main
    ON sessions(conversation_id) WHERE kind = 'main';
CREATE INDEX IF NOT EXISTS idx_sessions_conversation_activity
    ON sessions(conversation_id, last_activity_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_conversation_kind ON sessions(conversation_id, kind);
CREATE INDEX IF NOT EXISTS idx_sessions_search
    ON sessions USING GIN (to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(summary, '')));

-- runs: owned by observability; thread/conversation/goal are bare UUID references (law 3)
CREATE TABLE IF NOT EXISTS runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL,
    thread_id UUID NOT NULL,
    kind VARCHAR(20) NOT NULL CHECK (kind IN ('chat', 'goal', 'background')),
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
    stop_reason VARCHAR(40),
    goal_id UUID,
    started_at TIMESTAMPTZ,
    ended_at TIMESTAMPTZ,
    latency_ms INTEGER,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_runs_thread ON runs(thread_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_conversation ON runs(conversation_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);

-- debug_events: owned by observability; append-only, per-run monotonic seq
CREATE TABLE IF NOT EXISTS debug_events (
    id BIGSERIAL PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    conversation_id UUID NOT NULL,
    thread_id UUID NOT NULL,
    seq BIGINT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (run_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_debug_events_run ON debug_events(run_id, seq);
CREATE INDEX IF NOT EXISTS idx_debug_events_thread ON debug_events(thread_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_debug_events_created ON debug_events(created_at);

-- messages: which run produced a row (nullable for legacy rows); search support for debug
ALTER TABLE messages ADD COLUMN IF NOT EXISTS run_id UUID;
CREATE INDEX IF NOT EXISTS idx_messages_run ON messages(run_id) WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_messages_content_search
    ON messages USING GIN (to_tsvector('simple', content));
```

**Run and debug-event vocabulary (payload shapes pinned in phase 5):**

- `RunStatus`: `pending` → `running` → `completed` | `failed` | `cancelled`; a halted consent or
  ask_user turn ends the run `completed` with `stop_reason` in `{responded, ask_user,
  consent_requested, max_iterations, error}`.
- `DebugEventType`: `run_started`, `thread_routed`, `context_assembled` (blocks + truncation
  manifest), `prompt` (messages/tools/model), `model_response` (decision/text/reasoning, usage,
  latency), `tool_start` / `tool_done` (name, call id, arguments, output/error, duration),
  `consent_requested` / `consent_resolved`, `thread_summary_updated`, `error`, `run_finished`.
- Retention (Q8/Q9): visible conversation turns + thread summaries stay until owner deletion;
  hidden thread raw internal transcripts default 30 days; debug events default 7 days; all
  configurable. Cleanup is a CLI job; no debug endpoint mutates data.

### System invariants

The seven laws of the module map, then the domain laws of the sessionless core. `Negation → test`
is the exact query/assertion that must fail when the law breaks.

| ID | Invariant (law) | Negation → test | Verified in |
|---|---|---|---|
| N-1 | **Law 1** — every module is one bounded context, named by a `CONTEXT.md` term | a module name that needs "and" or a `CONTEXT.md` term with no owning module | `tests/unit/test_sessionless_docs_and_demo.py::test_context_glossary_defines_the_sessionless_terms` |
| N-2 | **Law 2** — another module reaches a module only through its published interface | `uv run lint-imports` red on a `protected` contract, e.g. `api` importing `cortex.observability.repository` | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package` |
| N-3 | **Law 3** — each stored table belongs to one module, which alone reads and writes it; cross-module references are bare IDs | a second module writing `runs`/`debug_events` or a cross-module FK | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package` |
| N-4 | **Law 4** — the module dependency graph is acyclic | `uv run lint-imports` `acyclic_siblings` red on a two-module cycle, or `layers` red on `observability -> execution/agentic` | `tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list` |
| N-5 | **Law 5** — a call when the answer is needed, an event when others only react | a debug process step published on the bus, or a goal completion turned into a return value | `tests/unit/observability/test_no_loop_events_mix.py::test_debug_and_trace_stay_separate` |
| N-6 | **Law 6** — `shared/` holds technical vocabulary only and imports no module | `cortex.shared` importing `cortex.observability` or any other module at runtime | `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module` |
| N-7 | **Law 7** — a module's tests exercise it through its published interface | a test importing a protected submodule; `tests/` is outside `root_package` only for fakes at the seam | `tests/unit/test_module_boundaries.py::test_observability_internals_are_private_to_observability` |
| N-8 | **I1** — one Conversation per installation; no session list is needed to read or continue it | a second Conversation row, or a conversation endpoint exposing a session list | `tests/unit/api/test_conversation_routes.py::TestConversationReadModel::test_one_conversation_per_install` |
| N-9 | **I2** — every Thread belongs to the one Conversation and has a base `ThreadKind`/`SessionState` | a `sessions` row with null `conversation_id` or an invalid `kind`/`state` | `tests/unit/sessions/test_conversation_repository.py::TestConversationModels::test_every_thread_is_linked_to_the_default_conversation` |
| N-10 | **I3** — exactly one `main` thread per Conversation | zero or two `sessions` rows with `kind='main'` for the default conversation | `tests/unit/sessions/test_conversation_repository.py::TestConversationModels::test_exactly_one_main_thread` |
| N-11 | **I4** — existing `/sessions` contracts and legacy rows survive unchanged and link to the Conversation | an existing route status/shape changes, a legacy row loses its messages, or a legacy session is not a hidden thread linked to the Conversation | `tests/unit/api/test_conversation_routes.py::TestLegacySessionLinkage::test_legacy_session_creation_is_linked_to_the_default_conversation` · `tests/unit/test_migrations_sessionless.py::test_migration_is_idempotent_and_backfills` |
| N-12 | **I5** — the #251 turn buffer/resume contract survives; sessionless resume resolves `turn_id` without gap, duplicate or resend | a missing/duplicated seq after resume, a new user message or tool re-issue on resume, or an unknown `turn_id` answering 200 when `session_id` is omitted | `tests/unit/api/test_chat_stream_resume.py::test_sessionless_resume_resolves_turn_id` · `tests/unit/api/test_chat_stream_resume.py::test_frame_ids_are_monotonic_and_open_with_turn` |
| N-13 | **I6** — a consent answer routes to the thread holding the pending consent and never executes on denial or expiry | a consent answer answered by another thread, a permitted call after `deny`/expiry, or `/conversation/pending-consent` returning an unanswerable pending | `tests/unit/api/test_conversation_consent.py::TestConsentReplyRouting::test_consent_answer_route_through_real_loop_approves_once_and_denies_never_executes` |
| N-14 | **I7** — context assembly is bounded (thread window ≤20, facts ≤10, sibling summaries ≤5, each summary ≤2000 chars, main continuity ≤10 messages) and the manifest names every block/truncation | a run exceeding a bound or a truncation absent from `context_assembled.payload.blocks` | `tests/unit/agentic/test_context_assembly.py::test_bounds_and_manifest` |
| N-15 | **I8** — a hidden thread's raw transcript never enters another thread's prompt; only its summary does, except the bounded main-thread continuity window | a goal/background thread message verbatim in another thread's prompt, or a summary containing a non-persisted round | `tests/unit/agentic/test_context_assembly.py::test_hidden_thread_raw_messages_never_leak` · `tests/unit/agentic/test_context_assembly.py::test_hidden_deterministic_summary_never_leaks_raw_transcript_into_sibling_prompt` |
| N-16 | **I9** — every Run has a valid lifecycle (`pending -> running -> completed / failed / cancelled`) and its debug events have per-run `seq` starting at 1, +1, unique | two `run_started`/`run_finished` rows, a status outside the enum, or a gap/duplicate in `(run_id, seq)` | `tests/unit/observability/test_run_recorder.py::test_run_lifecycle_and_event_seq` |
| N-17 | **I10** — every Run records context blocks, prompt, model response (usage/latency), each tool start/done with arguments/output/error/duration, consent events and the final status | a healthy run missing any required `DebugEventType` or carrying no thread/run/conversation ids | `tests/unit/observability/test_debug_seam.py::test_every_run_records_process_events` |
| N-18 | **I11** — debug events and `loop_events` never mix; a debug recorder failure never alters the turn's SSE frames or tool execution | a `loop_events` row written by debug capture, a debug event read from `loop_events`, or a stream/error changing when the sink fails | `tests/unit/observability/test_no_loop_events_mix.py::test_debug_and_trace_stay_separate` |
| N-19 | **I12** — debug and conversation read endpoints are read-only, require the bearer token, and expose searchable hidden threads/ordered run events | an unauthenticated 2xx on `/conversation` or `/debug/*`, a mutating method accepted on debug, or thread search missing a matching title/summary/message | `tests/unit/api/test_debug_routes.py::TestDebugAuth::test_debug_routes_require_bearer_auth` · `tests/unit/api/test_debug_routes.py::TestDebugThreadsList::test_search_covers_title_summary_and_message_content` |
| N-20 | **I13** — a goal creates a goal thread and goal run linked to the goal; goal mode never creates an anonymous session | a goal with no `kind='goal'` thread/run, or a `goal_id` absent from `runs` | `tests/unit/execution/test_goal_thread.py::test_goal_creates_linked_thread_and_run_and_executes_in_goal_thread` |
| N-21 | **I14** — a completed goal/background run appends a report turn to the main thread; its internal transcript is excluded from `GET /conversation` and visible in debug | a terminal goal with no main-thread report, or a goal thread internal message in the conversation projection | `tests/unit/execution/test_goal_thread.py::test_goal_report_surfaces_and_internal_transcript_stays_hidden_in_conversation` |
| N-22 | **I15** — the migration is additive and idempotent, preserves existing rows, links them to the default Conversation and leaves one main thread | re-running `014` changes existing rows, loses a message, fails, or leaves null/duplicate main | `tests/unit/test_migrations_sessionless.py::test_migration_is_idempotent_and_backfills` |
| N-23 | **I16** — sessionless routing picks the consent/ask_user thread first, then applies deterministic rules + the topic router, and records every decision | a consent/ask_user reply routed elsewhere, a new thread created without a `thread_routed` event, or an ambiguous message not routed/recorded | `tests/unit/execution/test_thread_routing.py::test_deterministic_default_routes_to_main_without_topic_router` · `tests/unit/execution/test_thread_routing.py::test_consent_reply_routes_to_owning_thread_before_topic_router` |
| N-24 | **I17** — any valid bearer token/device reads and continues the same Conversation | two valid tokens returning different `/conversation` identities or message histories | `tests/unit/api/test_conversation_routes.py::TestConversationAuth::test_all_tokens_share_one_conversation` |
| N-25 | **I18** — retention bounds hold: debug events older than the configured window are deleted, hidden raw transcripts expire after their window, visible turns and summaries survive | a debug row or hidden transcript older than its window surviving cleanup, or a visible turn deleted | `tests/unit/observability/test_retention.py::test_debug_events_expire_visible_turns_survive` |

### Architecture notes

- **Module placement.** `cortex.observability` joins group 3 (`cortex.eval : cortex.observability :
  cortex.trace`) in `pyproject.toml`'s `layers` contract; `acyclic_siblings` covers it; add one
  `protected` contract (`observability internals are private to observability`, protecting
  `recorder`, `repository`, `service`), add `cortex.observability` to the `shared` kernel's
  `forbidden_modules`, add `observability` to `DOOR_MODULES` in
  `tests/unit/test_module_boundaries.py`, and add any new `execution.routing` file to execution's
  protected list. No new edge goes upward and no contract carries `ignore_imports`.
- **DebugSink without an upward edge.** `agentic` defines the structural `DebugSink` protocol
  (`record(kind, payload)`, run/thread/conversation ids in the envelope); the observability
  recorder satisfies it structurally and the composition root (`main`) injects it. `agentic`
  imports neither observability nor execution; `observability` imports neither agentic nor
  execution nor sessions.
- **Routing (Q5=A).** Order for a sessionless chat message: (1) if a conversation thread has an
  answerable pending consent and the message parses as a consent reply, route there; (2) if an
  interactive thread's latest run has `stop_reason='ask_user'` and no newer message, route the
  reply there; (3) if `session_id` is supplied, the legacy thread path (unchanged); (4) otherwise
  call the small injected topic router with the conversation's open threads (main + recent topic
  summaries); it may reuse one or create a `topic` thread, title it from the topic and return the
  decision; (5) router failure/unavailable falls back deterministically to the main thread and
  records a degraded `thread_routed` event. Every path writes a `thread_routed` debug event on the
  new run.
- **Context blocks (D7 contract).** The manifest names exactly: `thread_window` (last 20 messages),
  `thread_summary`, `sibling_summaries` (≤5, each ≤2000 chars), `main_continuity` (≤10 messages
  when target is not main), `memory_facts` (≤10), `memory_personality_ambient`, `rules`,
  `inferred_context`, `tools` (post-`ConstraintGuard`), `goal_context` (goal mode only). Any drop
  or truncation carries a `drop_reason`; existing `degraded_dimensions` stays.
- **Turn buffer and consent.** `TurnBuffer` remains process-local per thread with `MAX_FRAMES=2000`
  and `TURN_TTL=10m`; add a `turn_id -> thread_id` lookup so resume can omit `session_id` without
  changing replay/completion/supersession rules. `PendingConsent` stays in `SidecarToolExecutor`,
  keyed by thread id (`session_id` on the legacy wire), TTL 900 s; `/conversation/pending-consent`
  resolves across interactive threads (earliest `expires_at` if several); a consent answer routes
  to the owning thread and re-issues the exact call only on approval. Expired/denied answers never
  execute.
- **Debug failures are fail-open.** A failing debug recorder logs a warning and never alters the
  turn's SSE frames, persistence, tool execution or consent path; healthy-run requirements are
  pinned by I9–I11. Trace capture (`loop_events`) keeps its existing opt-in/pseudonymized contract
  and is never used by the debug seam.
- **Migration strategy.** One additive transaction under the existing migration runner and
  pre-migration backup: create tables/columns/indexes, insert the fixed default Conversation row,
  backfill existing `sessions.conversation_id`, choose the most recently active non-ended session
  as `main` (fresh active `main` if none), then set `NOT NULL`. `messages.run_id` stays nullable for
  legacy rows; `loop_events` is untouched; old clients never need to know the change.
- **Compatibility boundary.** Existing `/sessions`, `/chat*`, `/goals*` and `/notifications*`
  routes, status codes and payload fields stay byte-compatible; legacy sessions are hidden
  `legacy` threads linked to the default Conversation and remain visible in `GET /conversation`
  (Q4=A). The only additive wire changes are optional request fields, the extra ids on the `turn`
  frame/`ChatResponse` and the new routes; an old client ignores them.
- **Retention and cleanup (Q8/Q9).** Configurable windows live in a new settings slice (`debug` or
  `observability` section, exact name pinned in phase 5): visible turns + thread summaries stay
  until owner deletion; hidden `goal`/`background` raw transcript rows expire at 30 days; debug
  events expire at 7 days; cleanup via CLI (`cortex debug:cleanup` or existing cleanup pattern,
  pinned in phase 5). No API route deletes debug data.

## Testing decisions

- **Test external behaviour at the highest seam.** Following the repo's existing route-level tests
  (`tests/unit/api/test_sessions_routes.py`, `test_chat_stream.py`, `test_chat_stream_resume.py`,
  `tests/unit/execution/test_turn_buffer.py`), drive the real FastAPI app through HTTP with a fake
  pool/scripted repository and a fake/scripted reasoner rather than testing private helpers.
- **Repository / migration seam.** Pin the additive migration and backfill (default conversation,
  legacy sessions link, main selection, idempotence, existing rows/messages preserved) and the
  `sessions`/`runs`/`debug_events` repositories through the module doors; use a fake pool or the
  existing migration-test pattern (`tests/unit/test_migrations_backup.py`).
- **Context assembly seam.** Unit-test `ContextBuilder` with a fake thread repository and memory
  provider: bounds, block ordering, no duplicate thread/message, summary caps, truncation manifest,
  degraded memory, and legacy single-thread parity.
- **Routing and hidden-thread seam.** With a fake topic router/model and deterministic rules, assert
  main/goal/background/topic thread creation, linking, consent-answer precedence, and that every
  decision emits a debug event. Each routing policy option in Q5 names the tests that pin it.
- **Compatibility and safety seam.** Keep the existing 56 session/chat/resume/turn-buffer tests
  green; add regression tests that a legacy session creates a linked thread, `/chat/stream` with
  `session_id` behaves exactly as before, `/chat/stream/resume` still replays with no gap/duplicate,
  and `/sessions/{id}/pending-consent` plus the new conversation consent route resolve the same
  pending consent without executing on expiry/denial.
- **Debug seam.** Assert every run writes the structured event sequence with thread/run/
  conversation ids, seq ordering, tokens/timings, tool arguments/output/error, context manifest and
  error paths; assert `loop_events` stays untouched; assert debug endpoints are read-only,
  authenticated, searchable and return ordered events.
- **Demo surface `api`.** Add `tests/app/demo/sessionless-conversation.py` (precedent:
  `tests/app/demo/mobile-offline-resume.py` and `admin-panel-server.py`) booting the real FastAPI
  app with a fake pool and scripted LLM: a sessionless turn creates/routes a hidden thread, a
  reopened client reads the same conversation, a goal creates a goal thread/run, the debug API
  shows every step, and a legacy session still resumes a cut turn. The demo asserts AC-1..AC-11 in
  order and has a revert witness.
- **Acceptance criteria and traceability.** Phase 4/6 map every `AC-n` to Python tests through
  `## Traceability`; every system invariant has a test that can fail and a mutation prover later.

## Out of scope

- Web console UI and the debug panel UI (workstream 3 of #280).
- Full-duplex voice calls and STT/TTS (workstream 5).
- Project tool registry, CLI tool packs and project consent UX (workstream 4).
- Migrating the Flutter app's session UX unless the owner chooses that in Q1 (then phase 2 is
  amended to run and mobile paths enter the plan).
- Full observability/debug workstream features beyond the seam and minimal read API (advanced
  filters, replay, UI, long-term analytics).
- Multi-worker / distributed turn buffer or moving the resume buffer to Postgres (ADR-0035 remains).
- Multi-user accounts, device-specific conversations, or auth redesign (the single owner bearer
  token stays unless Q2 changes it).
- Rewriting `loop_events`, the evidence/rule systems, memory extraction, or the host-access sidecar
  policy.
- Old sessions being deleted or rewritten destructively during migration.

## Traceability

Every feature-wide ticket acceptance criterion (AC-1..AC-18, in the `## Tickets` order) maps to
Python tests below; each system invariant in `### System invariants` carries an id `N-1..N-25` and
a check that can fail. The API demo `tests/app/demo/sessionless-conversation.py` plays the same
AC-1..AC-18 in order, and each ticket's mutation matrix is recorded in `## Delivery`.

| RF | Tests | NFR |
|---|---|---|
| AC-1 | `tests/unit/test_migrations_sessionless.py::test_migration_is_idempotent_and_backfills` · `tests/unit/test_migrations_sessionless.py::test_migration_is_additive_without_destructive_statements` | N-9, N-10, N-22 |
| AC-2 | `tests/unit/api/test_conversation_routes.py::TestConversationReadModel::test_one_conversation_per_install` · `tests/unit/api/test_conversation_routes.py::TestConversationReadModel::test_conversation_returns_turn_shape_and_pagination` | N-8, N-24 |
| AC-3 | `tests/unit/api/test_conversation_routes.py::TestLegacySessionLinkage::test_legacy_session_creation_is_linked_to_the_default_conversation` · `tests/unit/api/test_chat_sessionless.py::test_legacy_session_id_path_is_unchanged_and_never_calls_sessionless` · `tests/unit/api/test_chat_stream_resume.py::test_resume_does_not_restart_the_turn` | N-11 |
| AC-4 | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package` · `tests/unit/test_migrations_sessionless.py::test_migration_is_additive_without_destructive_statements` | N-2, N-3 |
| AC-5 | `tests/unit/api/test_chat_sessionless.py::test_post_chat_stream_without_session_id_emits_additive_turn_frame` · `tests/unit/api/test_chat_sessionless.py::test_post_chat_without_session_id_returns_additive_ids_and_message` · `tests/unit/execution/test_thread_routing.py::test_topic_router_creates_a_titled_topic_thread` | N-23 |
| AC-6 | `tests/unit/api/test_chat_sessionless.py::test_sessionless_resume_resolves_turn_id_without_session_id` · `tests/unit/api/test_chat_stream_resume.py::test_sessionless_resume_resolves_turn_id` · `tests/unit/execution/test_sessionless_turn.py::test_sessionless_resume_resolves_thread_from_turn_id` | N-12 |
| AC-7 | `tests/unit/agentic/test_context_assembly.py::test_bounds_and_manifest` · `tests/unit/agentic/test_context_assembly.py::test_deterministic_summary_fallback_is_bounded` · `tests/unit/agentic/test_context_assembly.py::test_hidden_deterministic_summary_never_leaks_raw_transcript_into_sibling_prompt` | N-14, N-15 |
| AC-8 | `tests/unit/execution/test_thread_routing.py::test_deterministic_default_routes_to_main_without_topic_router` · `tests/unit/execution/test_thread_routing.py::test_consent_reply_routes_to_owning_thread_before_topic_router` · `tests/unit/agentic/test_context_assembly.py::test_thread_summary_updates_with_bounded_watermark` | N-23, N-14 |
| AC-9 | `tests/unit/observability/test_run_recorder.py::test_run_lifecycle_and_event_seq` · `tests/unit/test_module_boundaries.py::test_observability_internals_are_private_to_observability` | N-16, N-2, N-4, N-6, N-7 |
| AC-10 | `tests/unit/execution/test_goal_thread.py::test_goal_creates_linked_thread_and_run_and_executes_in_goal_thread` · `tests/unit/execution/test_goal_thread.py::test_ensure_goal_thread_creates_hidden_goal_thread_linked_to_conversation` | N-20 |
| AC-11 | `tests/unit/execution/test_goal_thread.py::test_background_run_seam_creates_hidden_thread_run_and_report_turn` · `tests/unit/execution/test_goal_thread.py::test_goal_report_surfaces_and_internal_transcript_stays_hidden_in_conversation` | N-21 |
| AC-12 | `tests/unit/api/test_conversation_consent.py::TestConversationPendingConsentRoute::test_returns_the_earliest_answerable_pending_in_exact_shape` · `tests/unit/api/test_conversation_consent.py::TestConsentReplyRouting::test_consent_answer_route_through_real_loop_approves_once_and_denies_never_executes` · `tests/unit/execution/test_sessionless_turn.py::test_ask_user_reply_routes_to_waiting_thread_then_the_wait_clears` | N-13 |
| AC-13 | `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_route_truth` · `tests/unit/api/test_chat_stream_resume.py::test_resume_does_not_restart_the_turn` | N-11, N-12 |
| AC-14 | `tests/unit/observability/test_debug_seam.py::test_every_run_records_process_events` · `tests/unit/observability/test_debug_seam.py::test_goal_and_background_runs_record_debug_events` | N-17 |
| AC-15 | `tests/unit/observability/test_no_loop_events_mix.py::test_debug_and_trace_stay_separate` · `tests/unit/observability/test_no_loop_events_mix.py::test_failing_debug_event_store_logs_and_never_changes_the_stream` | N-18 |
| AC-16 | `tests/unit/api/test_debug_routes.py::TestDebugThreadsList::test_search_covers_title_summary_and_message_content` · `tests/unit/api/test_debug_routes.py::TestDebugAuth::test_debug_routes_require_bearer_auth` · `tests/unit/api/test_debug_routes.py::TestDebugRoutesReadOnly::test_no_mutating_method_is_accepted` | N-19 |
| AC-17 | `tests/unit/observability/test_retention.py::test_retention_policy_defaults_match_the_approved_tiers` · `tests/unit/observability/test_retention.py::test_debug_events_expire_visible_turns_survive` · `tests/unit/observability/test_retention.py::test_cleanup_is_idempotent_and_safe_on_empty_stores` | N-25 |
| AC-18 | `tests/unit/test_sessionless_docs_and_demo.py::test_context_glossary_defines_the_sessionless_terms` · `tests/unit/test_sessionless_docs_and_demo.py::test_adr_records_sessionless_model_migration_compatibility_debug_and_retention` · `tests/unit/test_sessionless_docs_and_demo.py::test_demo_script_covers_ac_1_to_ac_11_and_runs_green` · `tests/unit/test_module_boundaries.py::test_observability_internals_are_private_to_observability` | N-1, N-2, N-3, N-4, N-5, N-6, N-7 |

## Tickets

Linear frontier in dependency order, published on the tracker with `ready-for-agent`; the existing parent issue #281 is untouched.

- #285 — Conversation, hidden threads and additive migration: the default Conversation, threads linked to it, additive idempotent migration, `GET /conversation` read model and legacy `/sessions` compatibility. Blocked by: none.
- #286 — Sessionless chat, thread routing and bounded context assembly: sessionless `POST /chat`/`POST /chat/stream`, `turn_id` resume, deterministic + topic-router routing, bounded context blocks/manifest and the Run lifecycle in the observability module. Blocked by: #285.
- #287 — Goals, background runs, consent routing and report turn: goal/background hidden threads and runs, main-thread report turn, `/conversation/pending-consent` and consent/ask_user routing, legacy consent/resume regression. Blocked by: #285, #286.
- #288 — Observability debug seam, read-only debug API and documentation: structured debug events for every run, searchable debug endpoints, retention tiers, boundary contracts and docs/ADR/demo. Blocked by: #285, #286, #287.

## Design answers

The owner answered all ten questions in chat on 2026-12-29, accepting the recommended option for
each: `"Accetta tutte le raccomandate (Recommended)"`. Q1–Q8 and Q10 resolve to option A; Q9
resolves to option B. The `Design answers` gate is gated by default and is signed through the
owner's password (desk window / `wf_approve` / `wf.py approve`); the signature row is written by
the approval tool and is not reproducible here.

| # | Question | Options | Recommendation | Answer |
|---|---|---|---|---|
| Q1 | Should #281 also migrate the Flutter app to the single-conversation UX, or keep it working unchanged through compatibility routes? | A) keep mobile unchanged, compatibility routes keep it working; migrate its UX in a later client workstream. B) migrate Flutter now in #281 (remove Sessions UX, single conversation, new API calls; phase 2 becomes run). C) minimal mobile change now: stop creating sessions but keep the rest of the screens. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q2 | What is the conversation identity and auth scope? | A) one conversation per Cortex install, shared by all paired clients/tokens, auth unchanged (existing bearer token). B) one conversation per API token/device. C) introduce user accounts/multi-user conversation scoping now. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q3 | How should the existing `/sessions` API and data behave during the migration? | A) preserve the route contract exactly: old sessions become hidden `legacy` threads, old client keeps working; new `/conversation` merges visible turns. B) collapse all sessions to one canonical conversation row; `POST /sessions` always returns it (old app sees one row). C) remove legacy session routes in this delivery (breaks the old mobile client). | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q4 | How should existing sessions be migrated into the single conversation? | A) all existing sessions become hidden threads; the most recently active session becomes `main`; visible turns from all threads project chronologically into the one conversation. B) only the most recent active session becomes the conversation; older sessions are archived hidden/debug-only. C) start a fresh empty conversation; old sessions stay only in debug/archive. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q5 | How are hidden topic threads created and routed automatically? | A) deterministic rules first (consent/goal/background/continuation) plus a small LLM topic router for ambiguous interactive messages that can reuse/create a topic thread; every decision recorded in debug. B) an LLM router call for every interactive message (simpler policy, extra latency/cost per turn). C) deterministic only in #281: only goals/background create threads; interactive chat always stays in main; no automatic topic threads yet. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q6 | What context should a sessionless turn see across hidden threads? | A) target thread recent window (20) + its summary + bounded summaries of up to 5 sibling threads + a bounded main-thread continuity window when target is not main + existing Memory bundle (facts max 10, rules, personality, ambient, inferred context) + filtered tools. B) target thread only + Memory bundle; no cross-thread summaries (strict isolation). C) all recent messages across all threads in one global window, no summaries. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q7 | How does a goal/background result surface to the user without sessions? | A) append an assistant report turn to the main conversation when the run completes, plus existing push notifications where present; full internal transcript in debug. B) notification only; conversation unchanged; inspect in Goals/debug. C) project all background thread messages live into the conversation timeline. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q8 | What may the debug seam store and for how long? | A) clear-text structured debug events (context blocks, prompts, model responses, tool arguments/output) in local Postgres, owner-auth read-only API, configurable retention default 7 days; `loop_events` trace untouched. B) pseudonymized/redacted payloads — safer, but the debug panel sees placeholders. C) metadata/ids/tokens/timings only — no prompt or context payloads. | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q9 | What are the retention rules for the single conversation and hidden threads? | A) keep everything indefinitely until manual deletion. B) retention tiers: user-visible conversation turns + thread summaries kept until owner deletes; hidden thread raw internal transcripts default 30 days; debug events default 7 days; all configurable. C) strict retention: delete all conversation/thread/debug data after default 30 days. | B | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option B |
| Q10 | Should the existing Goals API and Goals UX stay, with goal runs linked to hidden threads? | A) keep `/goals` API and the mobile Goals tab working; each goal creates a goal thread/run; goal terminal report also follows Q7. B) keep `/goals` for compatibility only; new clients hide Goals UX and treat goals as hidden runs. C) replace `/goals` with conversation-native background runs (breaking API). | A | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |

## Further Notes

- The owner approved the phase plan, the `high` review level and answers Q1–Q10 on 2026-12-29
  in chat. The `## Design answers` gate signature (`## Approvals`) is applied by the owner's
  password through the signing tool after this edit; no signature is fabricated in the text.
- `docs/adr/` has no sessionless ADR yet; the ADR records the sessionless model, migration and
  compatibility decision in the delivery.
- `CONTEXT.md` new terms are listed in D13 but not edited in this phase; they follow the resolved
  answers.
- The phase-2 skip carries the condition `section: Product review`; if the owner amends Q1 to
  mobile migration or any later slice introduces a UI mockup, phase 2 reopens and must run a
  product review before phase 6.
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-29, owner in chat — "Accetta tutte le raccomandate (Recommended)" | sha256:7ae510c963530b6c8759f4ac5192f2a14ffc6634eda3778b77220a5ff00c4f9c | sig:S9aG9zdVcy2jXFktqSrN8zcVF8+sHM/eF8qn6f/2zYGgJYn6bFtz4DnaEqfgUJ+A61wMNOfzd1ks3aCJSc1rBw== |

## Delivery

- #285 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/289 · Model: docs/models/sessionless-conversation.md · Mutation: sessionless-conversation-285-mutation
- #286 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/289 · Model: docs/models/sessionless-conversation.md · Mutation: sessionless-conversation-286-mutation
- #287 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/289 · Model: docs/models/sessionless-conversation.md · Mutation: sessionless-conversation-287-mutation-r2
- #288 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/289 · Model: docs/models/sessionless-conversation.md · Mutation: sessionless-conversation-288-mutation
