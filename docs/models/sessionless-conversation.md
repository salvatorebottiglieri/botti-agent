---
feature: sessionless-conversation
area: core
entities: [Conversation, Thread, Run, DebugEvent]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/281
---

# Model: sessionless-conversation

The as-built model of the sessionless core delivered through #285–#288: one visible Conversation
with hidden threads and runs, bounded context assembly, goal/background report turns, and a
read-only structured debug seam with retention tiers. Spec:
[`docs/specs/sessionless-conversation.md`](../specs/sessionless-conversation.md); design:
[`docs/design/sessionless-conversation.md`](../design/sessionless-conversation.md); decision:
[ADR-0036](../adr/0036-sessionless-conversation.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Conversation` | no — singleton created at boot/migration, never ended | — |
| `Thread` | yes — reuses the session lifecycle (`created` → `active` → `idle` → `ended`) with hidden kinds | required, see [Thread](#thread) |
| `Run` | yes — one execution per chat turn/goal/background task with a run status | required, see [Run](#run) |
| `DebugEvent` | no — append-only immutable record | — |
| `TurnBuffer` | yes — existing #251 lifecycle, unchanged by this feature | required, see [TurnBuffer](#turnbuffer) |
| `PendingConsent` | yes — existing lifecycle, now routed by conversation | required, see [PendingConsent](#pendingconsent) |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Conversation | entity | src.cortex.sessions.models.Conversation | `src/cortex/sessions/models.py:43` |
| Thread | entity | src.cortex.sessions.models.Session | `src/cortex/sessions/models.py:57` |
| Run | entity | src.cortex.observability.models.Run | `src/cortex/observability/models.py:55` |
| DebugEvent | entity | src.cortex.observability.models.DebugEvent | `src/cortex/observability/models.py:99` |
| PendingConsent | symbol | src.cortex.tools.access_client.PendingConsent | `src/cortex/tools/access_client.py` |
| TurnBuffer | symbol | src.cortex.execution.turns.TurnBuffer | `src/cortex/execution/turns.py` |
| ExecutionModule | symbol | src.cortex.execution.module.ExecutionModule | `src/cortex/execution/module.py` |
| ContextBuilder | symbol | src.cortex.agentic.context_builder.ContextBuilder | `src/cortex/agentic/context_builder.py` |
| AgentLoop | symbol | src.cortex.agentic.loop.AgentLoop | `src/cortex/agentic/loop.py` |
| ObservabilityService | symbol | src.cortex.observability.service.ObservabilityService | `src/cortex/observability/service.py` |
| PostgresThreadRepository | symbol | src.cortex.sessions.repository.PostgresThreadRepository | `src/cortex/sessions/repository.py` |
| PostgresRunRepository | symbol | src.cortex.observability.repository.PostgresRunRepository | `src/cortex/observability/repository.py` |
| route_sessionless_message | symbol | src.cortex.execution.routing.route_sessionless_message | `src/cortex/execution/routing.py` |
| ensure_goal_thread | symbol | src.cortex.execution.routing.ensure_goal_thread | `src/cortex/execution/routing.py` |
| find_consent_thread | symbol | src.cortex.execution.routing.find_consent_thread | `src/cortex/execution/routing.py` |
| ConversationRoute | route | src.cortex.api.routes.conversation.read_conversation | `src/cortex/api/routes/conversation.py` |
| PendingConsentRoute | route | src.cortex.api.routes.conversation.read_conversation_pending_consent | `src/cortex/api/routes/conversation.py` |
| ChatStreamRoute | symbol | src.cortex.api.routes.chat.chat_stream | `src/cortex/api/routes/chat.py` |
| ResumeRoute | symbol | src.cortex.api.routes.chat.chat_stream_resume | `src/cortex/api/routes/chat.py` |
| DebugThreadsRoute | symbol | src.cortex.api.routes.debug.list_debug_threads | `src/cortex/api/routes/debug.py` |
| DebugThreadRoute | symbol | src.cortex.api.routes.debug.get_debug_thread | `src/cortex/api/routes/debug.py` |
| DebugRunRoute | symbol | src.cortex.api.routes.debug.get_debug_run | `src/cortex/api/routes/debug.py` |
| DebugRunEventsRoute | symbol | src.cortex.api.routes.debug.get_debug_run_events | `src/cortex/api/routes/debug.py` |

## Flow

Sessionless interactive turn (one visible Conversation, hidden routing and bounded context):

```mermaid
flowchart LR
  ConversationRoute[ConversationRoute] --> Conversation
  ChatStreamRoute[ChatStreamRoute] --> ExecutionModule
  ExecutionModule --> route_sessionless_message
  route_sessionless_message --> find_consent_thread
  route_sessionless_message --> PostgresThreadRepository
  route_sessionless_message --> Thread
  ExecutionModule --> ObservabilityService
  ObservabilityService --> Run
  ObservabilityService --> DebugEvent
  ObservabilityService --> PostgresRunRepository
  ExecutionModule --> ContextBuilder
  ContextBuilder --> PostgresThreadRepository
  ExecutionModule --> AgentLoop
  AgentLoop --> DebugEvent
  ExecutionModule --> TurnBuffer
  ResumeRoute[ResumeRoute] --> ExecutionModule
  PendingConsentRoute[PendingConsentRoute] --> PendingConsent
  PendingConsent --> find_consent_thread
```

Goal/background hidden run, report turn and debug inspection:

```mermaid
flowchart LR
  ExecutionModule --> ensure_goal_thread
  ensure_goal_thread --> Thread
  ExecutionModule --> Run
  Run --> DebugEvent
  ExecutionModule --> Thread
  ExecutionModule --> Conversation
  DebugThreadsRoute[DebugThreadsRoute] --> PostgresThreadRepository
  DebugThreadRoute[DebugThreadRoute] --> PostgresThreadRepository
  DebugRunRoute[DebugRunRoute] --> PostgresRunRepository
  DebugRunEventsRoute[DebugRunEventsRoute] --> PostgresRunRepository
  PostgresThreadRepository --> Thread
  PostgresRunRepository --> Run
  PostgresRunRepository --> DebugEvent
```

## Sequence

Sessionless chat turn with debug seam and resume:

```mermaid
sequenceDiagram
  participant C as Client
  participant ChatStreamRoute
  participant ExecutionModule
  participant route_sessionless_message
  participant PostgresThreadRepository
  participant ObservabilityService
  participant ContextBuilder
  participant AgentLoop
  participant TurnBuffer
  participant DebugEvent
  C->>ChatStreamRoute: POST /chat/stream {message}
  ChatStreamRoute->>ExecutionModule: start_sessionless_turn
  ExecutionModule->>route_sessionless_message: route(main/conversation, consent, topic router)
  route_sessionless_message->>PostgresThreadRepository: interactive threads, consent, ask_user
  PostgresThreadRepository-->>route_sessionless_message: Thread
  route_sessionless_message-->>ExecutionModule: RoutingDecision
  ExecutionModule->>ObservabilityService: start_run(conversation, thread, chat)
  ObservabilityService->>DebugEvent: run_started / thread_routed
  ExecutionModule->>ContextBuilder: build(thread, run_context, debug_sink)
  ContextBuilder-->>ExecutionModule: Context + manifest
  ExecutionModule->>DebugEvent: context_assembled
  ExecutionModule->>AgentLoop: stream_chat(thread, run_context, debug_sink)
  AgentLoop->>DebugEvent: prompt / model_response / tool_start / tool_done / error
  ExecutionModule->>ObservabilityService: finish_run(status, usage, latency)
  ObservabilityService->>DebugEvent: run_finished
  ExecutionModule->>TurnBuffer: frames + complete
  TurnBuffer-->>C: SSE frames with turn_id/thread_id/run_id
  C->>ResumeRoute: GET /chat/stream/resume?turn_id&after
  ResumeRoute->>ExecutionModule: resume_turn(turn_id)
  ExecutionModule->>TurnBuffer: replay seq > after then live
```

Goal/background hidden run and report turn:

```mermaid
sequenceDiagram
  participant Client
  participant ExecutionModule
  participant ensure_goal_thread
  participant PostgresThreadRepository
  participant ObservabilityService
  participant AgentLoop
  participant Thread
  participant Conversation
  Client->>ExecutionModule: create_goal(description)
  ExecutionModule->>ensure_goal_thread: goal -> hidden goal thread
  ensure_goal_thread->>PostgresThreadRepository: create_thread(kind=goal)
  PostgresThreadRepository-->>ensure_goal_thread: Thread
  ExecutionModule->>ObservabilityService: start_run(conversation, goal_thread, goal, goal_id)
  ObservabilityService-->>ExecutionModule: Run
  ExecutionModule->>AgentLoop: run_goal(goal_id, session_id=goal_thread)
  AgentLoop-->>ExecutionModule: GoalResult
  ExecutionModule->>Thread: append assistant report turn to main thread
  Thread->>Conversation: visible projection excludes hidden transcript
  ExecutionModule->>ObservabilityService: finish_run(completed)
```

## State machines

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

### TurnBuffer

```mermaid
stateDiagram-v2
  %% TurnBuffer
  [*] --> Running : turn opened
  Running --> Complete : terminal frame (done / error)
  Running --> Expired : TTL / frame cap / superseded
  Complete --> Expired : TTL / superseded
  Expired --> [*]
```

### PendingConsent

```mermaid
stateDiagram-v2
  %% PendingConsent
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

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `Thread` | ~ | #287 adds hidden `goal` and `background` kinds; the existing session lifecycle is unchanged and hidden transcripts stay out of `GET /conversation` except terminal report turns | https://github.com/salvatorebottiglieri/botti-agent/issues/281 |
| 2 | `Run` | ~ | #288 completes the structured debug event vocabulary and terminal-only run lifecycle with per-run sequence, fail-open recorder and retention cleanup | https://github.com/salvatorebottiglieri/botti-agent/issues/281 |
| 3 | `PendingConsent` | ~ | #287 adds conversation-level pending-consent lookup and routing to the owning thread while the per-session contract is unchanged | https://github.com/salvatorebottiglieri/botti-agent/issues/281 |

## Notes

`loop_events` is owned by `trace` and is deliberately absent from this model's debug seam: it is
never written or read by `observability`. Visible turns and thread summaries remain until owner
deletion; hidden raw transcripts default to 30 days and debug events to 7 days, configurable via
`OBSERVABILITY_*` and `cortex debug:cleanup`.
