---
feature: mobile-offline-resume
area: mobile
entities: [Turn, TurnBuffer, CachedHistory]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/251
---

# Model: mobile-offline-resume

The as-built model of the offline history cache and the server-side stream resume from #251: a
detached chat turn buffered in process memory with monotonic frame ids and a resume route, and a
versioned device cache that opens the app offline and lets a cut turn continue instead of
resending the user message. Spec: [`docs/specs/mobile-offline-resume.md`](../specs/mobile-offline-resume.md);
design: [`docs/design/mobile-offline-resume.md`](../design/mobile-offline-resume.md); decision:
[ADR-0035](../adr/0035-turn-resume-contract.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Turn` (app, `TurnStatus`) | yes — status enum; this feature adds `resuming` and re-wires `disconnected` from resend to resume | required, see [Turn](#turn) |
| `Turn buffer` (server) | yes — running → complete → expired, bounded by `MAX_FRAMES` and `TURN_TTL` (lazy) | required, see [Turn buffer](#turn-buffer) |
| `History cache` (app) | yes — empty → populated → stale, reconciled with server truth, cleared on unpair | required, see [History cache](#history-cache) |
| `Session` | no — `active`/`idle`/`ended` unchanged by this feature | — |
| `Pairing` | no — paired/unpaired unchanged; unpair gains one more cleanup (the cache) | — |
| `loop_events` | no — the trace store is untouched (opt-in, pseudonymized, retention-deleted) | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatController` | external | `mobile/lib/src/state/chat_controller.dart` | `mobile/lib/src/state/chat_controller.dart:31` |
| `ChatState` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:295` |
| `Turn` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:188` |
| `TurnStatus` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:10` |
| `SseParser` | external | `mobile/lib/src/api/sse.dart` | `mobile/lib/src/api/sse.dart:30` |
| `HttpCortexApi` | external | `mobile/lib/src/api/cortex_api.dart` | `mobile/lib/src/api/cortex_api.dart:97` |
| `PairingController` | external | `mobile/lib/src/state/providers.dart` | `mobile/lib/src/state/providers.dart:61` |
| `DevicePairingStore` | external | `mobile/lib/src/storage/pairing_store.dart` | `mobile/lib/src/storage/pairing_store.dart:58` |
| `HomeShell` | external | `mobile/lib/src/ui/home_shell.dart` | `mobile/lib/src/ui/home_shell.dart:22` |
| `HistoryCache` | external | `mobile/lib/src/storage/history_cache.dart` | `mobile/lib/src/storage/history_cache.dart:383` |
| `SharedPreferencesHistoryCache` | external | `mobile/lib/src/storage/history_cache.dart` | `mobile/lib/src/storage/history_cache.dart:393` |
| `CachedHistory` | external | `mobile/lib/src/storage/history_cache.dart` | `mobile/lib/src/storage/history_cache.dart:292` |
| `POST /chat/stream` | route | `src.cortex.api.routes.chat.chat_stream` | `src/cortex/api/routes/chat.py:122` |
| `GET /chat/stream/resume` | route | `src.cortex.api.routes.chat.chat_stream_resume` | `src/cortex/api/routes/chat.py:204` |
| `GET /sessions/{id}` | route | `src.cortex.api.routes.sessions.get_session` | `src/cortex/api/routes/sessions.py:89` |
| `ExecutionModule` | symbol | `src.cortex.execution.module.ExecutionModule` | `src/cortex/execution/module.py:29` |
| `ExecutionModule.start_turn` | symbol | `src.cortex.execution.module.ExecutionModule.start_turn` | `src/cortex/execution/module.py:177` |
| `ExecutionModule.resume_turn` | symbol | `src.cortex.execution.module.ExecutionModule.resume_turn` | `src/cortex/execution/module.py:213` |
| `TraceRecorder` | symbol | `src.cortex.trace.recorder.TraceRecorder` | `src/cortex/trace/recorder.py:77` |
| `loop_events` | external | `migrations/007_traces.sql` | `migrations/007_traces.sql:11` |
| `TurnBuffer` | entity | `src.cortex.execution.turns.TurnBuffer` | `src/cortex/execution/turns.py:134` |

The Dart rows carry kind `external` on purpose: the vendored model checkers read the **Python**
facts adapter (`guards/model_facts_python.py`), and the repository keeps no `docs/models/facts.json`.
`Code` names the real file so `guards/check_model.py --gate` verifies it exists, and `Source` is
the entry point's `path:line`. The Python rows resolve against the Python facts; the server
module placement and the wire contract are ADR-0035.

## Flow

### A cut turn is resumed (happy path)

```mermaid
flowchart LR
  Phone[Phone: HttpCortexApi + SseParser] -->|POST /chat/stream| API[cortex.api]
  API -->|ExecutionModule.start_turn| Exec[ExecutionModule]
  Exec -->|opens seq 1 turn frame| TurnBuffer
  Exec -->|detached turn task| Loop[Agent loop]
  Loop -->|LoopEvents| Exec
  Exec -->|wire frames seq 2..N| TurnBuffer
  TurnBuffer -->|SSE id: seq| Phone
  Phone -.->|connection drops| TurnBuffer
  Loop -->|keeps filling| TurnBuffer
  Exec -->|trace_enabled only| TraceRecorder
  Phone -->|Reconnect with turn_id + after=N| Resume[GET /chat/stream/resume]
  Resume -->|ExecutionModule.resume_turn| Exec
  Exec -->|turn_id matches| TurnBuffer
  TurnBuffer -->|frames seq > N, then live to done or error| Phone
  Phone -->|GET /sessions/{id}| Sessions[GET /sessions/{id}]
  Sessions -->|persisted messages, server truth| Phone
```

### The app opens with no connection, then the server answers

```mermaid
flowchart LR
  Launch[App launch] --> Pairing[PairingController]
  Pairing -->|baseUrl scope| Store[DevicePairingStore]
  Launch --> Cache[HistoryCache]
  Cache -->|SharedPreferencesHistoryCache| Entry[CachedHistory]
  Entry -->|cached sessions + turns + cachedAt| Screen[ChatState stale]
  Screen -->|Saved state banner| User[Phone]
  User -->|server answered| Server[HttpCortexApi]
  Server -->|GET /sessions, GET /sessions/{id}| Screen
  Screen -->|server truth replaces cache| Cache
```

### No resumable turn: never invent

```mermaid
flowchart LR
  Reconnect[HomeShell resume / Reconnect tap] --> Chat[ChatController]
  Chat -->|GET /chat/stream/resume with turn_id + after| API[cortex.api]
  API -->|ExecutionModule.resume_turn| Exec[ExecutionModule]
  Exec -->|NoResumableTurn| Buffer[TurnBuffer]
  Buffer -->|404 no_resumable_turn| Chat
  Chat -->|drops unconfirmed tail| Screen[Drops unconfirmed tail]
  Screen -->|GET /sessions/{id}| API
  API -->|persisted history| Screen2[Turn shown incomplete, server truth only]
```

## Sequence

### A cut turn is resumed

```mermaid
sequenceDiagram
  participant Phone
  participant HttpCortexApi
  participant SseParser
  participant API as cortex.api
  participant Exec as ExecutionModule
  participant Buffer as TurnBuffer
  participant Loop as Agent loop
  participant Trace as TraceRecorder
  participant Events as loop_events
  participant Shell as HomeShell

  Phone->>HttpCortexApi: POST /chat/stream {session_id, message}
  HttpCortexApi->>API: POST /chat/stream (bearer)
  API->>Exec: ExecutionModule.start_turn(session_id, message, stream, trace_enabled, on_done)
  Exec->>Buffer: open(session_id) — seq 1 turn frame, supersedes the previous buffer
  Exec->>Loop: stream_chat(...) in a detached asyncio.Task
  Loop-->>Exec: LoopEvent (thinking, text, tool_start, tool_done, done)
  Note over Exec,Trace: trace capture only when trace_enabled and a recorder is injected
  Note over Trace,Events: the buffer is never loop_events and never a database write
  Exec->>Buffer: append wire frames seq 2..N
  Buffer-->>API: frames with seq > 0, then live
  API-->>HttpCortexApi: id: <seq> + event + data
  HttpCortexApi-->>SseParser: SSE chunks
  SseParser-->>Phone: TurnFrame(event, seq) into ChatController
  Note over Phone: ChatController sets a Turn status to TurnStatus: resuming on reconnect
  Note over Phone,API: connection drops; the detached turn keeps running
  Phone->>HttpCortexApi: Reconnect with cached turn_id and lastSeq
  HttpCortexApi->>API: GET /chat/stream/resume?session_id=&turn_id=&after=N
  API->>Exec: ExecutionModule.resume_turn(session_id, turn_id, after=N)
  Exec->>Buffer: follow(session_id, turn_id, after=N) — replays internally, raises NoResumableTurn when not resumable
  Buffer-->>API: frames seq > N, then live tail until done or error
  API-->>HttpCortexApi: id: <seq> frames, one stream per turn
  HttpCortexApi-->>SseParser: replayed then live frames
  SseParser-->>Phone: one Turn, one user message, one answer
  Phone->>HttpCortexApi: GET /sessions/{id}?limit=50
  HttpCortexApi->>API: GET /sessions/{id}
  API-->>HttpCortexApi: persisted session and messages (server truth)
  HttpCortexApi-->>Phone: ChatController reconciles ChatState
  Shell->>Phone: app resumed — resumeTurn attempts once
```

### Resume answered 404 `no_resumable_turn`

```mermaid
sequenceDiagram
  participant Phone
  participant HttpCortexApi
  participant API as cortex.api
  participant Exec as ExecutionModule
  participant Buffer as TurnBuffer
  participant History as sessions

  Phone->>HttpCortexApi: Reconnect with turn_id and lastSeq
  HttpCortexApi->>API: GET /chat/stream/resume?session_id=&turn_id=&after=N
  API->>Exec: ExecutionModule.resume_turn(session_id, turn_id, after=N)
  Exec->>Buffer: follow(session_id, turn_id, after=N) — replays internally
  Buffer-->>API: NoResumableTurn (absent, expired, superseded, wrong turn_id, after past end)
  API-->>HttpCortexApi: 404 {"error": "no_resumable_turn"}
  HttpCortexApi-->>Phone: ChatController drops the unconfirmed tail
  Phone->>HttpCortexApi: GET /sessions/{id}?limit=50
  HttpCortexApi->>API: GET /sessions/{id}
  API->>History: get_session conversation
  History-->>API: persisted session and messages
  API-->>HttpCortexApi: 200 session + messages
  HttpCortexApi-->>Phone: ChatController reconciles ChatState; Turn incomplete; save CachedHistory
```

## State machines

### Turn

The `TurnStatus` enum gains `resuming`; a cut `disconnected` turn reconnects to resume instead of
resending, and the first replayed frame moves it on (invariant N-17).

```mermaid
stateDiagram-v2
  %% Turn
  %% TurnStatus: streaming, awaitingAnswer, complete, incomplete, failed, disconnected, resuming
  [*] --> streaming
  streaming --> awaitingAnswer : ask_user / consent_requested
  streaming --> complete : done
  streaming --> incomplete : stream ends without done
  streaming --> failed : error frame
  streaming --> disconnected : transport failure
  disconnected --> resuming : reconnect / app resume
  resuming --> streaming : first replayed frame
  resuming --> complete : replay ends with done
  resuming --> awaitingAnswer : replay halts on a question
  resuming --> incomplete : no_resumable_turn
  resuming --> failed : error frame in replay
  awaitingAnswer --> complete : answer sent
  complete --> [*]
  incomplete --> [*]
  failed --> [*]
  disconnected --> [*] : superseded by a new turn
```

### Turn buffer

One buffer per session, process memory only, checked lazily on access (no sweeper). A capped,
expired or superseded buffer answers `no_resumable_turn` while already-attached followers keep
receiving live frames.

```mermaid
stateDiagram-v2
  %% TurnBuffer
  [*] --> Running : POST /chat/stream starts the turn
  Running --> Complete : terminal frame (done / error)
  Running --> Expired : TURN_TTL reached / MAX_FRAMES cap reached / superseded by a new turn
  Complete --> Expired : TURN_TTL from terminal_at / superseded by a new turn
  Expired --> [*]
```

### History cache

One versioned entry for the current pairing under `cortex.cache.*`; unpair clears it, another
`baseUrl` never reads it, and server truth replaces its rendered state.

```mermaid
stateDiagram-v2
  %% HistoryCache and SharedPreferencesHistoryCache
  %% CachedHistory: versioned JSON entry under cortex.cache.*
  [*] --> Empty
  Empty --> Populated : save() with the pairing baseUrl
  Populated --> Stale : rendered with the server unreachable
  Stale --> Populated : reconciled with server truth
  Populated --> Empty : unpair()
  Stale --> Empty : unpair()
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `Turn` / `TurnStatus` | ~ | #251 adds `TurnStatus.resuming` and the turn's server turn id and last seq, so a cut turn names its intermediate state and reconnects by resuming rather than resending the user message | https://github.com/salvatorebottiglieri/botti-agent/issues/251 |
| 2 | `TurnBuffer` | + | #251 adds the per-session, process-memory turn buffer with monotonic seq frames, `MAX_FRAMES` cap, `TURN_TTL` lazy expiry and one buffer per session, published through `ExecutionModule.start_turn` and `ExecutionModule.resume_turn` (ADR-0035) | https://github.com/salvatorebottiglieri/botti-agent/issues/251 |
| 3 | `GET /chat/stream/resume` | + | #251 adds the replay-then-live resume route and the `404 no_resumable_turn` answer; `POST /chat/stream` gains `id: <seq>` on every frame and the opening `turn` frame while the shipped frames keep their names and payloads | https://github.com/salvatorebottiglieri/botti-agent/issues/251 |
| 4 | `HistoryCache` / `CachedHistory` | + | #251 adds the device read model over `shared_preferences`, scoped to one pairing and one schema version, free of any token or auth header, and cleared by unpair | https://github.com/salvatorebottiglieri/botti-agent/issues/251 |
| 5 | `ChatController` / `ChatState` | ~ | #251 makes session open cache-first with a stale mark and `cachedAt`, wires reconnect to resume and reconcile from `GET /sessions/{id}`, and keeps `retryLast()` for `incomplete`/`failed` only | https://github.com/salvatorebottiglieri/botti-agent/issues/251 |

## Notes

- **The buffer is not the trace store.** `loop_events`, `TraceRecorder` and the trace settings keep
  their contract (opt-in, pseudonymized, retention-deleted). The turn buffer holds clear-text wire
  frames for minutes in process memory and is never written to the database; there is no migration.
- **Single process.** Cortex serves the API in one uvicorn process, so a reconnecting request sees
  the same in-memory buffer. A server restart loses the buffer and answers `no_resumable_turn`; the
  app reconciles from `GET /sessions/{id}` instead of inventing an answer. Multi-worker deployments
  are out of scope.
- **Cache bounds.** The saved sessions list is what `GET /sessions?limit=20` returned, and the
  opened sessions are capped at `CortexCache.maxSessions = 3`; writes are debounced (250 ms) and
  best-effort — storage unavailable leaves no cache and never breaks a turn. The token stays in
  `flutter_secure_storage`.
- **Device-unverified part.** As with the rest of the client, the wire path is verified against a
  fake in widget tests and against the route code; no live Cortex instance was driven.
