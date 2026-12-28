---
feature: mobile-offline-resume
repo: salvatorebottiglieri/botti-agent
branch: feat-251-mobile-offline-resume
tracker: #251
---

# Mobile offline cache and stream resume

> Tracker: issue #251. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.
> Decision for the server half: [ADR-0035](../adr/0035-turn-resume-contract.md).

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | offline/loading/error states in the app | — | — |
| 3 · System architecture | run | event-store resume contract on the server and the client cache boundary | — | — |
| 4 · Tickets | run | server resume contract, client cache, reconnect wiring | — | — |
| 5 · Program design | run | resume stream types and cache signatures | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-offline-resume.md`, `mobile/lib/`, `mobile/test/`, `src/cortex/` |
| Stored data | yes |
| Public surface | yes |
| Tickets | 1 |
| Suggested | high — read paths: docs/specs/mobile-offline-resume.md, mobile/lib/, mobile/test/, src/cortex/; stored data: yes; public surface: yes; tickets: 1; not med because stored data: yes |
| Decision | high |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Product review

Decision: **run** — the feature adds and changes phone UI (the saved/offline banner, the
cached-state screens, the reconnect-to-resume banner and the `resuming` state, the
`no_resumable_turn` reconcile state, the empty/loading/error states and the unpair wording).

Mockup: `.scratch/product-review/mobile-offline-resume/index.html` (self-contained HTML, no JS,
no images, no SVG, inline styles; palette from `mobile/lib/design/tokens.dart` dark ramp — the
app's default theme — and its radii/spacing roles).

The mockup renders the problem card, the success criteria — at least one for every persona in the
user stories (phone user opening offline, phone user reconnecting, phone user whose turn can no
longer be resumed, owner of the machines Cortex acts on, security-conscious user, user pairing a
different server, server operator, developer) and one for each edge-case state (empty, loading,
error, long content, 320 dp viewport at text scale 2.0) — and fourteen wireframe panels:

1. Sessions, offline — the cached list under a "Saved state · last synced 14:02" banner;
2. Chat, offline — the open turn restored from cache, half-answer marked as saved mid-turn;
3–5. the reconnect sequence left-to-right: the disconnected banner with **Reconnect**, the
   `resuming` state with the composer disabled, and the resumed turn complete with one user
   bubble, one answer and one tool card;
6–8. the `no_resumable_turn` path: the interrupted turn with its unconfirmed tail dropped and the
   user message kept, the reconciled state from `GET /sessions/{id}` (server truth), and a non-404
   resume failure that keeps the saved turn and offers retry;
9. cold open — cached content visible while the server is being checked (loading, never blank);
10. empty — paired, nothing saved yet, offline;
11. error — a 401 named as a pairing problem with the saved history kept;
12. unpair confirmation naming the saved history it removes;
13. long content — clamped session title, wrapping user bubble, horizontally scrolling code block;
14. small viewport — 320 dp at text scale 2.0, banner wrapped, button reachable, nothing clipped.

Product decisions taken here (copy and placement, inside the approved plan): the saved-state mark
is a banner above the conversation and the sessions list, reading `Saved state · last synced
HH:mm` with an offline sentence, and it disappears when the server's answer replaces the cache;
the reconnect banner says "The connection dropped mid-turn. The turn is kept; reconnect to
continue where it stopped." with a single **Reconnect** action (the word "resend" is gone); the
resuming indication is an info banner with a spinner, the label "Resuming the turn" and the
composer disabled with placeholder "Resuming…"; a turn that can no longer be resumed shows the
note "Interrupted — the server no longer holds this turn" while the user message stays visible and
the composer is usable; a 401 banner points at Status and says the saved history was kept; the
unpair dialog states it removes the address, the token and every saved session and message on the
device.

## Problem Statement

A phone's network comes and goes: a lift, a dead zone, a tailnet reconnect. Cortex's Android client
handles neither consequence honestly today.

- **Nothing survives without a connection.** Close the app in a dead zone and reopen it: the
  Sessions list fails, the open conversation is gone, and the half-answer that was on screen is
  gone with it. The client keeps history only in memory, so an offline start shows an empty app.
- **A cut turn has only one way back, and it is the wrong one.** When the stream drops mid-answer
  the app keeps what it rendered and offers *Reconnect* — which **resends the last user message
  as a new turn**. The server persists user messages as they arrive, so the resend leaves a
  duplicate user message in the session, runs the model a second time, and can re-issue tool
  calls that already had side effects on the user's machines. What the user reads and what the
  server's history says no longer match.

The user wants the app to open to its last state offline, to say honestly that it is saved state,
and to continue a cut answer where it stopped — without the turn running twice.

## Solution

Two halves that meet at one wire contract.

1. **A local history cache in the app.** The sessions list and each opened session's turns —
   including the open turn's parts and the point in its stream where the phone stopped — are
   kept in device storage (shared preferences, no new dependency) as a read model. Offline the
   app opens to that state with a visible stale/offline mark and the last-synced time; when the
   server answers, the server's truth replaces it. The cache never holds the token (which stays
   in the keystore) and is cleared by unpair.
2. **A server-side turn buffer and resume route.** A chat turn runs detached from its HTTP
   connection, its wire frames (clear text, the frames the user saw) are kept in a bounded
   per-session buffer with a monotonic per-turn `seq`, and every frame carries that `seq` as its
   SSE `id:`. The turn's opening frame names the turn. Reconnecting calls
   `GET /chat/stream/resume?session_id=…&turn_id=…&after=…`, which replays the frames after the
   cursor and, if the turn is still running, continues live to `done` or `error`. The user
   message is not resent: no duplicate turn, no duplicate tool call, and the phone receives the
   rest of the same answer.

When the turn can no longer be resumed (the buffer expired, was superseded by a new turn, or the
server restarted) the route answers `no_resumable_turn` and the app falls back to the server's
persisted history (`GET /sessions/{id}`), marks the cut turn interrupted and drops its unconfirmed
tail. The client never invents an answer it did not see, and never keeps presenting a local tail
the server does not have.

The existing `loop_events` trace store is **not** the buffer: it is opt-in per session,
pseudonymized before insert and retention-deleted — it cannot carry the text the user saw (see
Premises 2–3).

## User Stories

1. As a phone user going through a dead zone, I want the app to open to the sessions list I last
   saw, so I can still see what I was working on.
2. As a phone user with no connection, I want the session I had open to show its messages and the
   turn that was in progress, so the app does not open to a blank screen.
3. As a phone user reading saved state, I want it marked as saved/offline with its last-synced
   time, so I never mistake stale state for live truth.
4. As a phone user whose stream dropped mid-answer, I want to tap Reconnect and have the answer
   continue from the last word I saw, so I do not lose the answer.
5. As a phone user reconnecting after a cut, I want the cut turn **resumed** rather than resent, so
   the server does not run the turn twice.
6. As a phone user, I want no duplicate user message, no duplicate tool card and no duplicated
   answer after a reconnect, so what I read equals the server's history.
7. As the owner of the machines Cortex acts on, I want a reconnect to never re-issue a tool call
   that already ran, so a dropped stream cannot repeat a side effect.
8. As a phone user whose turn finished while the phone was offline, I want the tail of the turn
   — including the done metadata — delivered when I reconnect, so I see the complete answer.
9. As a phone user whose cut turn can no longer be resumed, I want the app to tell me honestly and
   show only what the server persisted, so I never see an invented answer.
10. As a phone user, I want the app to try the resume when I come back to it (app resume) or
    reopen the session, so reconnection does not depend on remembering to tap.
11. As a phone user, I want the conversation to stay readable while a turn resumes, with the
    composer disabled and a clear state, so nothing I tap can fork the turn.
12. As a phone user whose turn could not be resumed, I want the user message I already sent to stay
    visible so I can decide to send it again as an explicit new turn.
13. As a phone user, I want an `ask_user` or `consent_requested` card shown before the cut to
    survive the reconnect with its answered state, so I do not answer the same question twice.
14. As a phone user, I want Unpair to remove every cached session and message from the device.
15. As a security-conscious user, I want the bearer token to stay only in the keystore and the
    cache to contain no token and no auth header, so a cache dump cannot pair to my Cortex.
16. As a user pairing a different Cortex server, I want the previous pairing's cache never shown
    against the new one.
17. As a user with a turn running on a session, I want starting another turn to work as it does
    today, and resume to refer to the session's latest turn, so existing behaviour is not lost.
18. As a server operator, I want the turn buffer bounded in time and in size, so an idle server
    does not accumulate old turns in memory.
19. As a server operator, I want a server restart to produce a clean `no_resumable_turn` answer
    rather than a crash or a wrong replay.
20. As a developer, I want a resumed stream to carry the exact same frame names and payload fields
    as the original stream, so one reducer draws both and nothing diverges.
21. As a developer, I want the resume contract testable without a socket at the client seam and
    through the route (with a fake loop) at the server seam, so each side's tests can fail.
22. As the workflow, I want the existing turn, sessions and pairing tests to keep passing except
    where the reconnect action is deliberately re-wired from resend to resume.

## Implementation Decisions

### Server — turn buffer and resume contract (ADR-0035)

- **Turn buffer.** One per session, process-local, holding the session's **latest** turn: its
  `turn_id`, the user message it belongs to, the ordered wire frames (event name + data) from
  seq 1, whether the turn is still running or terminal, and the time it became terminal. Bounded
  in frames and in time (the exact frame cap and retention are phase-5 constants; a buffer is
  lazily expired on access — no sweeper task). A buffer that hits the frame cap keeps streaming to
  attached clients but stops being resumable.
- **Detached turn.** `POST /chat/stream` starts the loop in an `asyncio.Task` with a strong
  reference (the same pattern as `ExecutionModule._spawn_goal_task`) that drains
  `ExecutionModule.stream_chat` and appends each encoded frame to the buffer; the HTTP response
  is a reader of that buffer from the first seq. A client disconnect stops the reader, not the
  turn. Conversation persistence is unchanged: the user message at turn start and each completed
  iteration's message are still written to the session's history by the loop.
- **Wire contract.** Every SSE frame of a turn carries `id: <seq>`, seq starting at 1 and
  monotonic per turn. The turn's first frame (seq 1) is a new `turn` event carrying
  `{"turn_id": "<uuid>", "session_id": "<uuid>"}`; the event names and payload fields after it
  are exactly today's (`thinking`, `text`, `tool_start`, `tool_done`, `ask_user`,
  `consent_requested`, `done`, `error`). Clients ignore unknown event names already, so an older
  app tolerates the `turn` frame and the `id:` line.
- **Resume route.** `GET /chat/stream/resume?session_id=<id>&turn_id=<uuid>&after=<seq>`, same
  bearer auth, `text/event-stream`. It replays the buffered frames with `seq > after`, then, while
  the turn is still running, continues live until the terminal frame (`done`/`error`), which ends
  the stream. `404 {"error": "no_resumable_turn", "detail": …}` before the stream starts when the
  session has no buffer, the buffer's `turn_id` differs, the buffer is expired, or `after` is
  past the last buffered frame. An unknown session is the existing `404` `not_found`.
- **One turn per session buffer.** Starting a new turn on a session replaces the previous turn's
  buffer; the superseded turn's attached clients still receive their frames, and resuming it
  answers `no_resumable_turn`. There is no new "turn in progress" error path — the existing
  behaviour of `POST /chat/stream` is preserved.
- **The buffer is not the trace store.** `loop_events`, `TraceRecorder` and the trace settings
  keep their contract (opt-in, pseudonymized payloads, retention-deleted). The turn buffer holds
  clear-text wire frames for minutes in memory and is never written to the database; no schema
  migration.
- **Single process.** Cortex serves the API as one uvicorn process (Premise 10), so a
  process-local buffer is visible to the reconnecting request; multi-worker deployments are out of
  scope.

### Mobile — history cache and reconnect

- **Storage.** A `HistoryCache` seam (load / save / clear, like `PairingStore`) with a device
  implementation over `shared_preferences` under a `cortex.cache.` key prefix. Rationale: the
  payload is small text (the sessions list and the latest opened sessions), `shared_preferences`
  already ships and is already wired at bootstrap, and a codegen store (drift/sqlite) would add a
  plugin and a build step for a read model (`L-009`, `L-010`). Entries are versioned JSON: schema
  version, the pairing's `baseUrl`, `cachedAt`, the sessions list, and per session its turns
  (parts, status, reasoning, note, done info, and the server `turn_id` + last seen `seq`).
- **Bounds.** The sessions list (20 rows) and the most recently opened sessions up to a fixed cap
  (phase-5 constant); older cached sessions are evicted. The in-flight turn is saved as its parts
  arrive so a cold start shows the half-answer.
- **Invalidation.** `PairingController.unpair` clears the cache together with the pairing (the
  only trigger that clears it). An entry whose `baseUrl` differs from the current pairing is
  ignored and overwritten; a schema-version mismatch or malformed entry is discarded silently. A
  `401` does not clear the cache — it leaves the pairing flow to decide.
- **The token is never in the cache.** No credential or header field is serialized; the token
  stays in `flutter_secure_storage` (`cortex.token`), untouched by this feature.
- **Stale is shown as stale.** Cached state renders immediately on open with an offline banner
  carrying `cachedAt`; when a live answer arrives the server's state replaces the cached one and
  the cache is rewritten. The cache is a read model: the server's database stays the truth.
- **Reconnect resumes.** The `disconnected` banner's action calls `resumeTurn()` instead of
  `retryLast()`; `resumeTurn` calls the resume route with the cached `turn_id` and `lastSeq` and
  feeds the replayed frames into the same turn through the existing event reducer. The same
  attempt fires once on app resume and on opening a cached session whose last turn is
  `disconnected` or `streaming`; offline it simply leaves the banner.
- **New client turn state `resuming`.** While the resume stream is open before its first replayed
  frame the turn is `resuming` (composer disabled, reconnecting indication); the first replayed
  frame moves it to `streaming`, and a replay that ends immediately with `done`/`error` moves it
  directly to the terminal state. `retryLast()` stays for `incomplete`/`failed` turns (a genuine
  new turn) and is no longer wired to the `disconnected` banner.
- **Never invent.** On `no_resumable_turn` (or any non-200 answer to the resume) the app drops the
  cut turn's unconfirmed local tail, reloads `GET /sessions/{id}` and replaces the open
  conversation with the server's persisted messages; the cut turn is shown `incomplete` with a
  note that the server no longer holds it, and the user message stays visible. After every
  resumed stream ends the app refetches `GET /sessions/{id}` once and replaces the open turns
  (server truth), so a mismatched or superseded replay cannot linger.
- **No background work beyond the existing resume hook.** No websocket, no polling: the resume
  attempt rides the existing app-resume hook in `home_shell` and the session-open path.

### Documentation the implementing slice owns

- `docs/specs/mobile-app.md`: § "Errors, offline, and what the app does not do" ("no local cache
  of history", "reconnect resends the last user message", "Cortex has no resume endpoint") and
  § "Not done" — rewritten to the as-built behaviour.
- `docs/adr/0032-flutter-mobile-client.md`: its "adds no endpoint" consequence is amended by
  ADR-0035 for the resume contract; the ADR itself is append-only and is not edited.
- `docs/models/mobile-offline-resume.md`: the as-built model, generated from this spec's design
  snapshot when the implementation lands.

## Acceptance

- [ ] AC-1: Every SSE frame of a turn carries `id: <seq>` from 1 rising by exactly 1 with no gap or duplicate, and seq 1 is the `turn` frame carrying `turn_id` and `session_id`; the shipped frames after it keep their names and payload fields.
- [ ] AC-2: A turn outlives its HTTP connection: closing the response mid-turn leaves the detached turn running until its terminal frame, and the buffer holds it.
- [ ] AC-3: `GET /chat/stream/resume?session_id=&turn_id=&after=N` replays exactly the frames with `seq > N` and then continues live while the turn runs until `done` or `error`, with no gap or duplicate across the join, adding no user message and re-issuing no tool call.
- [ ] AC-4: `GET /chat/stream/resume` answers `404 no_resumable_turn` before any stream byte when the session has no buffer, the buffer is expired or superseded, the `turn_id` differs, or `after` is past the last buffered frame; an unknown session is `404 not_found` and a malformed query is 422.
- [ ] AC-5: One session holds at most one buffer, a new turn supersedes the previous one, and a buffer stops accepting frames at `MAX_FRAMES` and stops being resumable after `TURN_TTL` from its terminal frame (lazy expiry on access).
- [ ] AC-6: The turn buffer and `loop_events` never mix: an untraced session is resumable with clear-text frames and no database write, and `cortex.api` reaches the buffer only through the published `cortex.execution` door.
- [ ] AC-7: The app opens offline from its history cache: the cached sessions and the opened session's turns (including the in-flight turn's parts) render under a saved/stale banner with `cachedAt`, and a successful server answer replaces them and removes the mark.
- [ ] AC-8: The history cache is scoped to the pairing's `baseUrl` and one schema version, never contains the token or an auth header, and unpair clears every `cortex.cache.*` key.
- [ ] AC-9: Reconnect on a `disconnected` turn calls the resume route with the cached `turn_id` and `lastSeq`, never `streamChat` or `createSession`, renders one user bubble and one answer, and names the `resuming` state until the first replayed frame moves it to `streaming` or a terminal state.
- [ ] AC-10: On `no_resumable_turn` or any non-200 resume the app drops the cut turn's unconfirmed tail, reloads `GET /sessions/{id}`, keeps the user message and marks the turn incomplete; after every resumed stream it refetches the session so server truth replaces the open turns.
- [ ] AC-11: An `ask_user` or `consent_requested` card survives a resume with its answered state, the resume attempt also fires once on app resume and on opening a cached session whose last turn is `disconnected` or `streaming`, and `retryLast()` stays for `incomplete`/`failed` only.

## System Architecture

### Module map

| Module | Bounded context (`CONTEXT.md`) | Published interface | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| `execution` (`cortex.execution`) | Agentic Loop · Turn buffer | `ExecutionModule` (adds `start_turn(session_id, message, *, max_iterations, stream, trace_enabled) -> TurnStream` and `resume_turn(session_id, turn_id, after) -> TurnStream`), `TurnBuffer` (design-time, via the module door) | the turn buffer (process memory, not persisted) | `agentic` (the loop), `trace` (unchanged capture), `sessions` (through the loop) | — |
| `api` (`cortex.api`) | — (route layer) | `POST /chat/stream`, `GET /chat/stream/resume` | — | `execution` (through the door), `sessions` (unchanged), `interaction` | — |
| `sessions` (`cortex.sessions`) | — | `SessionRepository` / `GET /sessions/{id}` (unchanged) | the conversation (`messages`, `sessions`) | — | — |
| `trace` (`cortex.trace`) | Trace & Audit | unchanged (`TraceRecorder`, `PostgresTraceRepository`) | `loop_events` | — | — |
| `mobile` (Flutter app, `mobile/`) | Mobile client | consumes the HTTP API only | the history cache on the device (`cortex.cache.*`, not a server store) | `api` (over HTTP) | — |
| `loop_events` | see `trace` | — | — | — | — |

```mermaid
flowchart LR
  mobile --> api
  api --> execution
  api --> sessions
  execution --> trace
```

No new module and no new cross-module edge: `api --> execution` exists today through `ExecutionModule`,
and the new entries (`start_turn`, `resume_turn`, the turn buffer) are published through the
`cortex.execution` door. The only shape change to the fitness function is one `protected` contract
(`execution internals are private to execution`: `cortex.execution.turns` and
`cortex.execution.module` are importable only by `cortex.execution`, `cortex.main` and `cortex.cli` —
today every `api`/`interaction` reference is type-only and excluded by
`exclude_type_checking_imports`). `trace` is untouched: the turn buffer is not a trace store and
no `loop_events` row is read or written by the resume path.

### Model

The flow, sequence and state diagrams live in the spec's `## Model` (below); this section owns the
contracts they refer to and does not duplicate them.

### Endpoint contracts

```text
POST /chat/stream
  Request:  { message: string, session_id?: UUID, max_iterations?: int, stream?: bool }  (unchanged)
  Response: text/event-stream; EVERY frame carries `id: <seq>` (integer, per turn, from 1)
            seq 1: event: turn   data: { turn_id: UUID, session_id: UUID }
            then the shipped frames, names and payload fields unchanged:
              thinking | text | tool_start | tool_done | ask_user | consent_requested | done | error
  Errors:   401 — unauthorized
            404 { error: "not_found", detail: "Session not found" } — unknown session_id (before the stream)
            422 — validation error
  Behaviour: the turn runs detached from the connection (asyncio.Task in execution with a strong
             reference); a client disconnect stops the reader, not the turn. Frames are appended to
             the session's turn buffer as they are produced. Starting a turn supersedes the
             session's previous buffer (the previous turn's attached clients keep their frames).

GET /chat/stream/resume?session_id=<uuid>&turn_id=<uuid>&after=<integer>
  Response: text/event-stream; replays buffered frames with seq > after, then, while the turn is
            still running, continues live with the same frames (id: <seq>) until the terminal
            frame (done | error), which ends the stream.
  Errors:   401 — unauthorized
            404 { error: "no_resumable_turn", detail: … } — BEFORE the stream starts when the
                 session has no buffer, the buffer is expired or superseded, its turn_id differs
                 from `turn_id`, or `after` is past the last buffered frame
            404 { error: "not_found", detail: "Session not found" } — unknown session_id
            422 — missing or malformed session_id / turn_id / after

GET /sessions/{id}?limit=50   (existing, unchanged; the client's fallback truth)
  Response: { session: Session, messages: Message[] } — the server's persisted conversation
```

### Data model

**Database: no change.** No migration; `loop_events` (007) and `messages` keep their schema and
their writers. The turn buffer is process memory, not a table.

**Turn buffer (server, `cortex.execution`, in memory, per session):**

```text
TurnBuffer
  session_id : UUID
  turn_id    : UUID            generated per turn by the server; the buffer's identity
  user_message : string        the turn's user message (for diagnostics, never re-sent)
  frames     : ordered list of (seq: int from 1, event: string, data: object)
  state      : Running | Complete | Expired
  terminal_at : instant | null  when the terminal frame (done | error) was stored
Bounds (constants pinned in phase 5, not in this phase):
  MAX_FRAMES = <n>              a full buffer stops accepting frames (resumable up to the cap)
  TTL         = <duration>      after terminal_at (or after the last frame for a stuck turn)
  ONE buffer per session        a new turn supersedes the previous buffer
  expiry is lazy: checked on access (resume / new turn), no background sweeper
```

**History cache (device, `mobile/`, `shared_preferences`, versioned JSON under `cortex.cache.*`):**

```json
{
  "version": 1,
  "baseUrl": "http://192.168.1.10:8000",
  "cachedAt": "2026-12-28T14:02:11Z",
  "sessions": [ { "id": "…", "state": "active", "lastActivityAt": "…", "traceEnabled": false } ],
  "turns": {
    "<sessionId>": {
      "turnId": "turn-7",
      "serverTurnId": "<uuid | null>",
      "lastSeq": 4,
      "status": "disconnected",
      "reasoning": "…",
      "note": "The connection dropped mid-turn. …",
      "done": null,
      "parts": [ { "kind": "text", "id": "…", "text": "…" },
                 { "kind": "tool", "id": "…", "toolName": "file_read", "success": true },
                 { "kind": "ask", "id": "…", "question": "…", "options": ["…"], "answer": null },
                 { "kind": "consent", "id": "…", "toolName": "…", "answer": "approve" },
                 { "kind": "error", "id": "…", "message": "…", "code": null } ]
    }
  }
}
```

No token, no header and no credential field exists in the cache; the token stays in
`flutter_secure_storage` (`cortex.token`). An entry whose `baseUrl` differs from the current pairing,
whose `version` differs from the client's, or that fails to parse is discarded, never rendered and
never fatal. Unpair removes every `cortex.cache.*` key together with the pairing.

### System invariants

| ID | Invariant (law) | Negation → test | Verified in | Dart test |
|---|---|---|---|---|
| N-1 | It must always be true that every frame of a turn carries `id: <seq>`, that seq starts at 1 and rises by exactly 1 with no gap or duplicate, and that the turn's first frame is the `turn` frame carrying its `turn_id` and `session_id` | a frame without `id:`, a repeated or skipped seq, or a first frame that is not `turn` | `tests/unit/api/test_chat_stream_resume.py::test_frame_ids_are_monotonic_and_open_with_turn` | — |
| N-2 | It must always be true that a turn outlives its HTTP connection: after the client closes mid-turn the loop runs to its terminal frame and the buffer holds it | closing the response mid-turn leaves the buffer with no terminal frame (the turn cancelled with the reader) | `tests/unit/api/test_chat_stream_resume.py::test_disconnect_does_not_stop_the_turn` | — |
| N-3 | It must always be true that resume after `after=N` yields exactly the frames `seq > N`, then the live tail while the turn runs, with no gap and no duplicate across the join | a frame with `seq <= N` replayed, a missing frame between N and the buffer's end, or the same seq twice | `tests/unit/api/test_chat_stream_resume.py::test_resume_replays_after_cursor_then_live` | — |
| N-4 | It must always be true that `no_resumable_turn` is answered exactly when the session has no live or retained buffer for that `turn_id` (absent, expired, superseded, wrong `turn_id`, `after` past the last frame) | a 200 stream for an absent/expired/superseded/wrong turn or a cursor past the end, or a 404 for a live matching turn | `tests/unit/api/test_chat_stream_resume.py::test_no_resumable_turn_is_exact` | — |
| N-5 | It must always be true that a resume appends no user message to the session's history and re-issues no tool call: the turn's work runs once | a new `messages` row or a second tool invocation caused by a resume request | `tests/unit/api/test_chat_stream_resume.py::test_resume_does_not_restart_the_turn` | — |
| N-6 | It must always be true that a session has at most one buffer and a new turn supersedes the previous one: the superseded `turn_id` answers `no_resumable_turn` | two buffers for one session, or a superseded turn still resumable | `tests/unit/execution/test_turn_buffer.py::test_new_turn_supersedes_older_buffer` | — |
| N-7 | It must always be true that a buffer is bounded in frames and in time: no more than `MAX_FRAMES` stored, and never resumable after `TTL` from `terminal_at` (injected clock) | more stored frames than the cap, or a buffer still resumable past its TTL | `tests/unit/execution/test_turn_buffer.py::test_frame_cap_and_ttl_expire_lazily` | — |
| N-8 | It must always be true that the turn buffer and `loop_events` never mix: an untraced session is resumable, the buffer's frames are clear text, and no buffer write reaches the database | a `loop_events` row written because of a turn buffer or a resume, a resume failing on an untraced session, or a pseudonymized payload in the buffer | `tests/unit/api/test_chat_stream_resume.py::test_untraced_session_resumes_and_loop_events_stay_empty` | — |
| N-9 | It must always be true that the shipped wire contract is unchanged: every frame after `turn` keeps its event name and payload fields, and an older client that ignores the `turn` event and the `id:` field still reads the stream | any shipped frame whose name or payload keys differ from `test_chat_stream.py`'s contract | `tests/unit/api/test_chat_stream_resume.py::test_existing_frames_unchanged` | — |
| N-10 | It must always be true that `cortex.api` reaches the turn buffer only through the `cortex.execution` published door | an import of `cortex.execution.turns` or `cortex.execution.module` outside `cortex.execution`, `cortex.main` and `cortex.cli` | `tests/unit/test_module_boundaries.py::test_execution_internals_are_private_to_execution` | — |
| N-11 | It must always be true that the history cache holds no credential: no token value and no auth header appears in the serialized cache | the paired token string or a header key present anywhere in the cache payload | `tests/unit/test_mobile_offline_resume_contract.py::test_cache_never_contains_the_token` | `mobile/test/history_cache_test.dart` — "cache never contains the token" |
| N-12 | It must always be true that unpair removes the saved history with the pairing: no `cortex.cache.*` key remains afterwards | any cache key remaining after `PairingController.unpair` | `tests/unit/test_mobile_offline_resume_contract.py::test_unpair_clears_the_cache` | `mobile/test/history_cache_test.dart` — "unpair clears the cache" |
| N-13 | It must always be true that the cache is scoped to one pairing and one schema: an entry written under another `baseUrl` is never rendered, and a version mismatch or malformed payload is discarded without an error | cached turns from another `baseUrl` rendered, or a malformed/old-version entry throwing | `tests/unit/test_mobile_offline_resume_contract.py::test_other_server_cache_is_ignored_and_corrupt_is_discarded` | `mobile/test/history_cache_test.dart` — "other server cache is ignored and corrupt is discarded" |
| N-14 | It must always be true that reconnect resumes and never resends: the disconnected action calls the resume route with the cached `turn_id` and `lastSeq`, never `streamChat`/`createSession`, and the resumed turn renders one user bubble and one answer | a `streamChat` or `createSession` call on reconnect, a second user message, or a duplicated text part | `tests/unit/test_mobile_offline_resume_contract.py::test_reconnect_resumes_and_never_resends` | `mobile/test/chat_turn_test.dart` — "reconnect resumes and never resends" |
| N-15 | It must always be true that the client never invents an answer: on `no_resumable_turn` or any non-200 resume, the unconfirmed local tail is dropped and the open turns equal the server's persisted history | any text or tool part in the cut turn that is not present in `GET /sessions/{id}`'s messages | `tests/unit/test_mobile_offline_resume_contract.py::test_no_resumable_turn_reconciles_from_history` | `mobile/test/chat_turn_test.dart` — "no_resumable_turn reconciles from history" |
| N-16 | It must always be true that cached state is marked stale whenever it is rendered without a successful server answer, and that a successful server answer replaces it and removes the mark | cached turns rendered without the stale banner and `cachedAt`, or the banner remaining after reconciliation | `tests/unit/test_mobile_offline_resume_contract.py::test_stale_state_is_marked_and_reconciled` | `mobile/test/history_cache_test.dart` — "stale state is marked and reconciled" |
| N-17 | It must always be true that an intermediate turn state is named: `resuming` while the resume stream is open before its first replayed frame, `streaming` from the first replayed frame, and a terminal state on a tail that ends immediately | a resumed turn never passing through `resuming`, or remaining `resuming` after a terminal frame | `tests/unit/test_mobile_offline_resume_contract.py::test_resuming_moves_on_the_first_replayed_frame` | `mobile/test/chat_turn_test.dart` — "resuming moves on the first replayed frame" |

### Architecture notes

- **Why the buffer lives in `execution`.** The loop's events are produced inside
  `ExecutionModule.stream_chat`; the buffer is the tail of that same stream, so the module that
  owns the loop owns the buffer and publishes the two calls `api` needs (`start_turn`,
  `resume_turn`). The route encodes frames; it never touches a buffer internal.
- **Detached turn.** `start_turn` spawns an `asyncio.Task` with a strong reference (the
  `_spawn_goal_task` pattern) that drains the loop, appends each encoded frame to the buffer and
  marks the buffer complete on the terminal frame; the HTTP response is a reader. The trace
  wiring (`trace_enabled and recorder is not None`) stays inside `stream_chat` and is unchanged.
- **Rejected alternatives** live in ADR-0035 (using `loop_events` as the resume log, client-side
  replay only, a Postgres `turn_events` table, reusing `POST /sessions/{id}/resume`).
- **Single process.** One uvicorn process (measured: no `workers` anywhere), so a reconnect
  request sees the same in-memory buffer; a server restart loses buffers and answers
  `no_resumable_turn`, which the app reconciles from `GET /sessions/{id}`. Multi-worker is out of
  scope.
- **Constants deferred to phase 5:** `MAX_FRAMES`, `TTL`, the cache session cap, the request of
  the resume stream (already fixed here: `session_id`, `turn_id`, `after`).
- **Phase-6 test files this section names** (`tests/unit/api/test_chat_stream_resume.py`,
  `tests/unit/execution/test_turn_buffer.py`, `mobile/test/history_cache_test.dart`, and the new
  "reconnect resumes and never resends" / "no_resumable_turn reconciles from history" /
  "resuming moves on the first replayed frame" cases in `mobile/test/chat_turn_test.dart`)
  are written in the implementation loop, before the code they pin; the `pyproject.toml` contract
  in the module-law row is added there too, proven red by a control violation.

## Tickets

One tracer-bullet ticket: the feature is a single vertical slice whose two halves — the server
resume contract and the Android client's cache and reconnect — meet at one wire contract. The
tracker item is the feature's own issue; no sub-issue is opened.

- #251 — offline cache and stream resume end to end: the server turn buffer and `GET /chat/stream/resume` (with `id: <seq>` and the opening `turn` frame), the Android client's history cache and reconnect-to-resume path, and their tests. Blocked by: none.

| Piece | What lands | Pinned by |
|---|---|---|
| Server (`cortex`) | the turn buffer in `execution`, the detached turn task, `id: <seq>` on every frame plus the opening `turn` frame, `GET /chat/stream/resume` and `404 no_resumable_turn`, the `protected` import contract for `cortex.execution` internals | invariants 1–10 |
| Client (`mobile`) | the history cache over `shared_preferences` (scoped to the pairing, no token, cleared on unpair), the saved/stale banner, reconnect → resume with `TurnStatus.resuming`, reconcile-and-drop on `no_resumable_turn` | invariants 11–17 |
| Docs | `docs/specs/mobile-app.md` § "Errors, offline, and what the app does not do" and § "Not done"; the as-built model `docs/models/mobile-offline-resume.md` | `## Testing Decisions`, `## Delivery` |

The slice is done when every row of `### System invariants` has its test green and red on a
mutation, and every frame of the wire contract is unchanged outside the `id:` line and the `turn`
frame. Work the frontier: the only ticket can start immediately. If the implementer prefers two
PRs inside #251, the server resume contract lands first (its contract is what the client tests
fake) and the docs move with each slice.

## Traceability

The acceptance criteria above are pinned at the server seam by the Python tests in
`tests/unit/api/test_chat_stream_resume.py` and `tests/unit/execution/test_turn_buffer.py`, which
drive the route and the turn buffer directly. The client behaviour lives in the Dart suite under
`mobile/test/`, which the `mobile` CI job runs with `flutter test`; the workflow's
traceability guard resolves Python test nodeids only, so the resolvable check for each mobile
criterion is the Python contract test in `tests/unit/test_mobile_offline_resume_contract.py`: it
asserts that every Dart test named in the `Mobile test` column exists in the file beside it,
and that CI runs analyze, test and the release build. The `Mobile test` column is therefore
informational for readers and pinned mechanically by that contract test.

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/api/test_chat_stream_resume.py::test_frame_ids_are_monotonic_and_open_with_turn`, `tests/unit/api/test_chat_stream_resume.py::test_existing_frames_unchanged` | — | N-1, N-9 |
| AC-2 | `tests/unit/api/test_chat_stream_resume.py::test_disconnect_does_not_stop_the_turn` | — | N-2 |
| AC-3 | `tests/unit/api/test_chat_stream_resume.py::test_resume_replays_after_cursor_then_live`, `tests/unit/api/test_chat_stream_resume.py::test_resume_does_not_restart_the_turn` | — | N-3, N-5 |
| AC-4 | `tests/unit/api/test_chat_stream_resume.py::test_no_resumable_turn_is_exact` | — | N-4 |
| AC-5 | `tests/unit/execution/test_turn_buffer.py::test_new_turn_supersedes_older_buffer`, `tests/unit/execution/test_turn_buffer.py::test_frame_cap_and_ttl_expire_lazily` | — | N-6, N-7 |
| AC-6 | `tests/unit/api/test_chat_stream_resume.py::test_untraced_session_resumes_and_loop_events_stay_empty`, `tests/unit/test_module_boundaries.py::test_execution_internals_are_private_to_execution` | — | N-8, N-10 |
| AC-7 | `tests/unit/test_mobile_offline_resume_contract.py::test_stale_state_is_marked_and_reconciled` | `mobile/test/history_cache_test.dart` — "stale state is marked and reconciled"; `mobile/test/chat_turn_test.dart` — "cached turns show the saved banner until the server answers"; `mobile/test/sessions_goals_test.dart` — "cached sessions show under the saved banner when offline" | N-16 |
| AC-8 | `tests/unit/test_mobile_offline_resume_contract.py::test_cache_never_contains_the_token`, `tests/unit/test_mobile_offline_resume_contract.py::test_unpair_clears_the_cache`, `tests/unit/test_mobile_offline_resume_contract.py::test_other_server_cache_is_ignored_and_corrupt_is_discarded` | `mobile/test/history_cache_test.dart` — "cache never contains the token"; "unpair clears the cache"; "other server cache is ignored and corrupt is discarded" | N-11, N-12, N-13 |
| AC-9 | `tests/unit/test_mobile_offline_resume_contract.py::test_reconnect_resumes_and_never_resends`, `tests/unit/test_mobile_offline_resume_contract.py::test_resuming_moves_on_the_first_replayed_frame` | `mobile/test/chat_turn_test.dart` — "reconnect resumes and never resends"; "resuming moves on the first replayed frame"; `mobile/test/api_client_test.dart` — "resumeTurn hits /chat/stream/resume with the cursor and bearer auth" | N-14, N-17 |
| AC-10 | `tests/unit/test_mobile_offline_resume_contract.py::test_no_resumable_turn_reconciles_from_history` | `mobile/test/chat_turn_test.dart` — "no_resumable_turn reconciles from history"; `mobile/test/api_client_test.dart` — "resumeTurn 404 no_resumable_turn carries the code before any event" | N-15 |
| AC-11 | `tests/unit/test_mobile_offline_resume_contract.py::test_question_cards_survive_resume_and_app_resume_fires_once` | `mobile/test/chat_turn_test.dart` — "an answered ask card survives a resume"; "app resume attempts the resume once"; "app resume offline leaves the reconnect banner" | N-14, N-17 |

## Delivery

- #251 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/275 · Model: docs/models/mobile-offline-resume.md · Mutation: mobile-offline-resume-mutation

## Program Design

_CLASSIFY: feature — a new server-side execution seam (turn buffer + resume route) and a new
client-side cache seam + reconnect path; new signatures on both sides, new wire frames._

The design file is [`docs/design/mobile-offline-resume.md`](../design/mobile-offline-resume.md):
it carries the machine part (signatures, data flow, contracts with all four exits) and the prose
shapes. `python3 guards/check_design.py docs/design/mobile-offline-resume.md .` exits **0** in full
mode (16 declared functions: 1 proposed — an optional `turn_buffer` on `ExecutionModule.__init__`
— 2 compatible, 13 new).

### Call-stack tree

```diff
 POST /chat/stream
   authenticate (get_api_key)
   interaction_service.get_session / get_or_create_session
   _snapshot_rules(rule_service)
+  ExecutionModule.start_turn(session_id, user_message, max_iterations, stream, trace_enabled, on_done)
+    TurnBuffer.open(session_id, user_message)
+    asyncio.create_task(_run_turn(turn_id, ...))            # strong ref in _turn_tasks
+      ExecutionModule.stream_chat(...)                      # unchanged seam, trace capture inside
+      encode_frame(event)                                   # LoopEvent -> (wire name, payload)
+      TurnBuffer.append(turn_id, event, data)
+      on_done(ResponseDoneEvent)                            # the route's enqueue_turn
+      TurnBuffer.complete(turn_id)
+    TurnStream(turn_id, buffer.follow(session_id, turn_id, 0))
+  _sse_stream(stream.frames)
+    _sse_frame(frame)                                       # id: <seq> + event + data
   StreamingResponse(text/event-stream)

 GET /chat/stream/resume?session_id=&turn_id=&after=
   authenticate (get_api_key)
   interaction_service.get_session(session_id)               # 404 not_found when unknown
+  ExecutionModule.resume_turn(session_id, turn_id, after)
+    TurnBuffer.replay(session_id, turn_id, after)          # raises NoResumableTurn -> 404
+    TurnBuffer.follow(session_id, turn_id, after)          # replay seq > after, then live
+  _sse_stream(stream.frames)
+    _sse_frame(frame)
   StreamingResponse(text/event-stream)
```

### File-tree diff

```diff
 src/cortex/execution
+  ├── turns.py                     # NEW — WireFrame, TurnStream, NoResumableTurn, encode_frame, TurnBuffer, MAX_FRAMES=2000, TURN_TTL=10m
~  ├── module.py                    # MODIFIED — optional TurnBuffer, start_turn, resume_turn, _run_turn
~  └── __init__.py                  # MODIFIED — publish TurnBuffer, TurnStream, WireFrame, NoResumableTurn
 src/cortex/api/routes
~  └── chat.py                      # MODIFIED — chat_stream via start_turn; chat_stream_resume; _sse_frame/_sse_stream; _sse_event removed
 pyproject.toml                     # MODIFIED — protected contract: execution internals private to execution
 mobile/lib/src/api
~  ├── turn_event.dart              # MODIFIED — TurnOpenedEvent, 'turn' decode
~  └── cortex_api.dart              # MODIFIED — TurnFrame, streamChat returns Stream<TurnFrame>, resumeTurn
 mobile/lib/src/state
+  ├── history_cache.dart           # NEW — cached codec, HistoryCache seam, SharedPreferencesHistoryCache, CortexCache
~  ├── chat_state.dart              # MODIFIED — TurnStatus.resuming, Turn.serverTurnId/lastSeq, ChatState.stale/cachedAt
~  ├── chat_controller.dart         # MODIFIED — cache-first open, resumeTurn, reconcile, seq tracking, debounced persist
~  └── providers.dart               # MODIFIED — historyCacheProvider, SessionsView, unpair clears cache
 mobile/lib/src/ui
~  ├── chat/chat_screen.dart        # MODIFIED — stale banner, resuming banner, Reconnect -> resumeTurn, interrupted note
~  ├── sessions_screen.dart         # MODIFIED — saved/offline banner, SessionsView
~  └── home_shell.dart              # MODIFIED — app resume attempts resumeTurn once
 mobile/lib/main.dart               # MODIFIED — builds SharedPreferencesHistoryCache at bootstrap
 tests/unit/execution/test_turn_buffer.py       # NEW — bounds, TTL, supersession, replay, follow, encode_frame
 tests/unit/api/test_chat_stream_resume.py      # NEW — route contract (ids, turn frame, disconnect, replay, 404, resume never restarts)
 tests/unit/api/test_chat_stream.py             # MODIFIED — fake execution module on the new interface; shipped wire assertions kept
 tests/unit/api/test_chat_attribution.py        # MODIFIED — fake execution module on the new interface; on_done attribution kept
 mobile/test/history_cache_test.dart            # NEW — codec, scoping, token-free, unpair clears, stale mark
 mobile/test/chat_turn_test.dart                # MODIFIED — resume instead of resend, resuming state, reconcile, stale banner
 mobile/test/api_client_test.dart               # MODIFIED — resumeTurn URL/query/auth, TurnFrame seq, turn decode
 mobile/test/sessions_goals_test.dart           # MODIFIED — SessionsView and cached list offline
 mobile/test/support/fakes.dart                 # MODIFIED — MemoryHistoryCache, FakeCortexApi.resumeTurn, TurnFrame streams
```

### Type signatures

The contract signatures (Python, checked against the code) and the Dart shapes live in the design
file, `docs/design/mobile-offline-resume.md` § Type signatures: `TurnBuffer` (`open`, `append`,
`complete`, `replay`, `follow`, optional `max_frames`/`ttl`/`clock`), `encode_frame`,
`ExecutionModule.start_turn` / `resume_turn` / `_run_turn` (and the optional `turn_buffer` on
`__init__`), the two routes `chat_stream` / `chat_stream_resume` with `_sse_stream` /
`_sse_frame`, and on the app side `TurnFrame`, `CortexApi.resumeTurn`, `TurnOpenedEvent`,
`HistoryCache` / `SharedPreferencesHistoryCache` / `CachedHistory` / `CortexCache`, `TurnStatus`
with `resuming`, `Turn.serverTurnId` / `lastSeq`, `ChatState.stale` / `cachedAt`, `SessionsView`
and `ChatController.resumeTurn`. Constants pinned there: server `MAX_FRAMES = 2000`,
`TURN_TTL = 10 min`; app `CortexCache.schemaVersion = 1`, `maxSessions = 3`,
`writeDebounce = 250 ms`. Every contract declares all four exits (returns, absent, raises, effect)
with where each dispatchable exit is handled.

### External fixtures

No external fixtures: every test double is an in-repo seam (a fake execution module implementing
the published interface; an in-memory `HistoryCache` and a fake `CortexApi`), not a sample of a
system the repository does not own.

## Decision — server turn buffer and resume wire contract

- **Choice**: a process-local per-session turn buffer with a detached turn task, `id: <seq>` on
  every SSE frame plus an opening `turn` frame carrying `turn_id`, and
  `GET /chat/stream/resume?session_id=&turn_id=&after=` replaying `seq > after` and then the live
  tail, answering `404 no_resumable_turn` before the stream when the turn is not resumable.
  `loop_events` stays the opt-in pseudonymized trace store and is not touched.
- **Alternatives rejected**: using `loop_events` as the resume log — opt-in, pseudonymized through
  the PII sidecar and retention-deleted, so it cannot carry the text the user saw; client-side
  replay only — a cut turn is not persisted server-side; a Postgres `turn_events` table — a
  migration and a hot-path write for a minutes-long window on a single process; reusing
  `POST /sessions/{id}/resume` — that route mutates the session lifecycle.
- **Consequences**: the API gains one route and two wire additions; an older app ignores both and
  keeps today's behaviour; a server restart loses live buffers and the app reconciles from
  `GET /sessions/{id}` instead of inventing; `docs/specs/mobile-app.md` must be updated where it
  says there is no cache and no resume endpoint.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" (recorded
  verbatim in `## Design answers`; ADR-0035).

## Decision — the history cache runs on shared_preferences, scoped to the pairing

- **Choice**: one versioned JSON entry under `cortex.cache.` in `shared_preferences`, keyed by the
  pairing's `baseUrl`, holding the last 20 sessions and the turns of up to 3 opened sessions,
  written debounced (250 ms) and cleared by unpair; no token and no header field is ever
  serialized; an entry that is not the current pairing or not the current schema is ignored and
  overwritten.
- **Alternatives rejected**: sqlite/drift — a codegen plugin and build step for a read model of
  small text, against the app's no-codegen rule and `L-009`/`L-010`; in-memory only — it would not
  survive the app being closed in a dead zone; storing the token alongside the cache — a
  credential in the preferences store instead of the keystore.
- **Consequences**: the cache is best-effort and bounded to 3 opened sessions; unpair is the only
  action that clears it; a `401` surfaces as a pairing problem and does not wipe saved history;
  the server's database remains the truth.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" — the
  local cache of sessions and the open turn was the owner's chosen approach; the storage engine
  is the design's choice inside it (`L-007`).

## Decision — the turn buffer and the frame encoder live in cortex.execution

- **Choice**: `TurnBuffer`, `WireFrame`, `TurnStream`, `NoResumableTurn` and `encode_frame` live in
  `src/cortex/execution/turns.py`, published through `cortex.execution.__init__`;
  `cortex.api.routes.chat` only formats frames to SSE text and maps `NoResumableTurn` to 404.
  `pyproject.toml` gains the protected contract `execution internals are private to execution`
  (`cortex.execution.turns`, `cortex.execution.module`; allowed importers `cortex.execution`,
  `cortex.main`, `cortex.cli`).
- **Alternatives rejected**: keeping the buffer and the detached task in the `api` route — the
  turn's lifetime would depend on the route layer, which owns no server state; encoding frames in
  `api` and having `execution` call it — an upward import, forbidden by the layer contract;
  a second `stream_events` module — a new module for five types that belong to the loop's owner.
- **Consequences**: one module owns the turn's life and its replayable frames; the frame-name
  mapping moves out of the route (same names and payloads, `test_chat_stream.py` pins them); the
  new contract is proven red by a control violation in phase 6 before it is kept.
- **Owner sign-off**: 2026-12-28, owner in chat — "Cache + resume server (Recommended)" — the
  server contract was the owner's chosen direction; the module placement is the design's choice
  inside it (`L-007`).

## Testing Decisions

- **Good tests** assert external behaviour at a seam and must go red when the behaviour is
  removed. No test reimplements the parser or the reducer to compare it with itself.
- **Server seam (route-level, `tests/unit/api/`, prior art `test_chat_stream.py` with
  `build_client` and a fake execution module):**
  - every frame carries `id:` equal to its per-turn `seq`, starting at 1; the opening `turn` frame
    is first and carries the `turn_id`;
  - a client that closes mid-turn does not stop the turn: the buffer reaches its terminal frame;
  - `GET /chat/stream/resume` with `after=N` replays exactly the frames with `seq > N` and then
    continues live to `done`;
  - `404 no_resumable_turn` for an unknown `turn_id`, an expired buffer, an `after` past the last
    frame, and an empty buffer (restart);
  - a new turn on the session replaces the buffer; resuming the superseded `turn_id` is
    `no_resumable_turn`;
  - the frame-cap and TTL bounds, with an injected clock, on the buffer unit seam;
  - the frame names and payload fields of the original stream are byte-for-byte what they were
    (the `turn` frame is the only addition).
- **Client seam (`mobile/test/`, prior art `chat_turn_test.dart`, `pairing_test.dart`,
  `sessions_goals_test.dart`, an in-memory `HistoryCache` fake like the pairing fake):**
  - a fresh provider scope with the fake cache shows the cached sessions list and turns offline;
  - the stale banner appears over cached state and disappears on reconciliation;
  - Unpair empties the cache; a cache written for another `baseUrl` is not rendered; a schema
    version mismatch is discarded without a crash;
  - the serialized cache never contains the token;
  - Reconnect calls the resume route with the cached `turn_id` and `lastSeq` and does **not**
    call `streamChat` or `createSession`;
  - a replayed tail completes the cut turn with the user message rendered once and the answer
    text once (no duplicated parts);
  - `no_resumable_turn` reloads `getSession`, drops the unconfirmed tail and marks the turn
    incomplete; an `ask_user`/`consent_requested` card survives a resume with its answered state;
  - `TurnStatus.resuming` moves to `streaming` on the first replayed frame and to
    `complete`/`awaitingAnswer`/`failed` on a tail that ends immediately.
- **Prior art for cache tests**: the fake-store pattern in `pairing_test.dart` and the cold-start
  `ProviderScope(overrides:)` wiring.

## Out of Scope

- iOS.
- Offline composing and queued sending: a message sent with no connection fails honestly; it is
  not queued for later.
- Two devices resuming the same turn, or multi-writer sessions: the buffer holds the session's
  latest turn and a second device starts a new turn exactly as today.
- Multi-process / multi-worker server deployments: Cortex serves one uvicorn process.
- Persisting loop events or the turn buffer in Postgres; the trace store keeps its contract.
- Caching the Goals and Status screens (they stay live-only with their existing error states).
- Encryption of the cache beyond the platform's app sandbox; the token is not in the cache.
- Changing turn rendering, markdown, the design system, haptics or the consent vocabulary.

## Premises

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| 1 | `loop_events` stores a monotonic per-session `seq` under a unique constraint and exposes `list_events` / `max_seq`. | `grep -n "UNIQUE (session_id, seq)" migrations/007_traces.sql; grep -c "async def list_events\|async def max_seq" src/cortex/trace/repository.py` | `18:    UNIQUE (session_id, seq)`<br>`2` | Confirmed |
| 2 | Rows land in `loop_events` for every chat turn, so it can serve as the resume log. | `grep -n "if trace_enabled and recorder is not None" src/cortex/execution/module.py; grep -n "trace_enabled: bool = Field" -A 1 src/cortex/api/schemas.py; grep -n "_sendJson('POST', 'sessions')" mobile/lib/src/api/cortex_api.dart` | `162:            if trace_enabled and recorder is not None`<br>`78:    trace_enabled: bool = Field(`<br>`79-        False, description="Enable loop-trace capture for this session"`<br>`92:    trace_enabled: bool = Field(`<br>`93-        False, description="Whether loop-trace capture is enabled"`<br>`141:    final json = await _sendJson('POST', 'sessions');` | Falsified |
| 3 | `loop_events` payloads carry the text the user saw and keep it indefinitely. | `grep -n "_PII_FIELDS: dict" -A 9 src/cortex/trace/recorder.py; grep -n "retention_days: int = Field" -A 1 src/cortex/config/trace.py; grep -n "DELETE FROM loop_events" src/cortex/trace/repository.py` | `67:_PII_FIELDS: dict[type[LoopEvent], tuple[str, ...]] = {`<br>`68-    ThinkingEvent: ("message",),`<br>`69-    TextDeltaEvent: ("delta",),`<br>`70-    ToolResultEvent: ("output", "error"),`<br>`71-    ResponseDoneEvent: ("message",),`<br>`72-    AskUserEvent: ("question",),`<br>`73-    ConsentRequestedEvent: ("question",),`<br>`74-}`<br>`31:    retention_days: int = Field(`<br>`32-        default=30,`<br>`84:                "DELETE FROM loop_events WHERE created_at < $1",` | Falsified |
| 4 | The app keeps no local cache of history: `shared_preferences` holds only the base URL. | `grep -rn "prefs\.\(getString\|setString\|remove\)" mobile/lib/src/storage/pairing_store.dart` | `75:    final url = prefs.getString(urlKey);`<br>`84:    await prefs.setString(urlKey, pairing.baseUrl);`<br>`91:    await prefs.remove(urlKey);` | Confirmed |
| 5 | Offline, the app opens empty: the sessions list and the chat state are live-only providers. | `grep -n "Future<List<Session>> build" mobile/lib/src/state/providers.dart; grep -n "return const ChatState();" mobile/lib/src/state/chat_controller.dart` | `102:  Future<List<Session>> build() => ref.read(cortexApiProvider).listSessions();`<br>`37:    return const ChatState();` | Confirmed |
| 6 | Reconnect resends the last user message as a new turn. | `grep -n "Future<void> retryLast" -A 4 mobile/lib/src/state/chat_controller.dart; grep -n "onAction: ref.read(chatProvider.notifier).retryLast" mobile/lib/src/ui/chat/chat_screen.dart` | `103:  Future<void> retryLast() async {`<br>`104-    final message = state.lastUserMessage;`<br>`105-    if (message == null \|\| message.isEmpty \|\| state.streaming) return;`<br>`106-    await send(message);`<br>`107-  }`<br>`163:                onAction: ref.read(chatProvider.notifier).retryLast,` | Confirmed |
| 7 | SSE frames carry no `id:` and there is no resume route. | `sed -n 274,276p src/cortex/api/routes/chat.py; grep -c "resume" src/cortex/api/routes/chat.py` | `def _sse_event(event_type: str, data: dict[str, Any]) -> str:`<br>`    """Format data as an SSE event."""`<br>`    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"`<br>`0` | Confirmed |
| 8 | The app's SSE parser already reads an `id:` field into the frame. | `grep -n "id: _id" mobile/lib/src/api/sse.dart` | `126:          id: _id,` | Confirmed |
| 9 | A dropped connection stops the turn: the stream is iterated inline in the HTTP response and nothing detaches it. | `grep -n "async def event_generator" src/cortex/api/routes/chat.py; grep -c "create_task" src/cortex/api/routes/chat.py` | `170:    async def event_generator() -> AsyncGenerator[str, None]:`<br>`0` | Confirmed |
| 10 | A detached background task is an existing pattern in the execution module. | `grep -n "_spawn_goal_task" -A 3 src/cortex/execution/module.py \| head -6` | `216:        self._spawn_goal_task(goal)`<br>`217-`<br>`218-        return goal`<br>`219-`<br>`--`<br>`245:            self._spawn_goal_task(goal)` | Confirmed |
| 11 | Cortex serves the API in one uvicorn process, so a process-local buffer is visible to a reconnect. | `grep -c "workers" src/cortex/__main__.py Dockerfile docker-compose.yml` | `src/cortex/__main__.py:0`<br>`Dockerfile:0`<br>`docker-compose.yml:0` | Confirmed |
| 12 | The user message is persisted before the answer, so a resend duplicates the conversation history. | `sed -n 214,221p src/cortex/agentic/loop.py` | `        ))`<br>`<br>`        # Persist the user message when a repository is wired`<br>`        if self._session_repository is not None:`<br>`            await self._session_repository.add_message(`<br>`                session_id, MessageRole.USER, user_message`<br>`            )` | Confirmed |
| 13 | Unpair clears only the base URL and the token. | `grep -n "Future<void> clear" -A 5 mobile/lib/src/storage/pairing_store.dart` | `53:  Future<void> clear();`<br>`54-}`<br>`55-`<br>`56-/// Device storage: `SharedPreferences` for the URL, `FlutterSecureStorage` for`<br>`57-/// the token (Android keystore-backed).`<br>`58-class DevicePairingStore implements PairingStore {`<br>`--`<br>`89:  Future<void> clear() async {`<br>`90-    final prefs = await _prefs;`<br>`91-    await prefs.remove(urlKey);`<br>`92-    await _secure.delete(key: tokenKey);`<br>`93-  }` | Confirmed |
| 14 | The app already has an app-resume hook where a resume attempt can ride. | `grep -n "didChangeAppLifecycleState" -A 6 mobile/lib/src/ui/home_shell.dart` | `41:  void didChangeAppLifecycleState(AppLifecycleState state) {`<br>`42-    if (state != AppLifecycleState.resumed) return;`<br>`43-    ref.read(hapticsProvider).refresh();`<br>`44-    if (ref.read(pairingProvider).value != null) {`<br>`45-      ref.read(healthProvider.notifier).refresh();`<br>`46-    }` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Turn` (app, `TurnStatus`) | yes — status enum; this feature adds `resuming` and re-wires `disconnected` | required |
| `Turn buffer` (server, design-time) | yes — job lifecycle with a TTL and a cap | required |
| `History cache` (app, design-time) | yes — empty → populated → stale, cleared on unpair | required |
| `Session` | no — `active`/`idle`/`ended` unchanged by this feature | — |
| `Pairing` | no — paired/unpaired unchanged; unpair gains one more cleanup | — |
| `loop_events` | no — trace store untouched | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatController` | symbol | `ChatController` | `mobile/lib/src/state/chat_controller.dart:23` |
| `ChatState` | entity | `ChatState` | `mobile/lib/src/state/chat_state.dart:276` |
| `Turn` | entity | `Turn` | `mobile/lib/src/state/chat_state.dart:184` |
| `TurnStatus` | entity | `TurnStatus` | `mobile/lib/src/state/chat_state.dart:10` |
| `SseParser` | symbol | `SseParser` | `mobile/lib/src/api/sse.dart:30` |
| `HttpCortexApi` | symbol | `HttpCortexApi` | `mobile/lib/src/api/cortex_api.dart:82` |
| `PairingController` | symbol | `PairingController` | `mobile/lib/src/state/providers.dart:54` |
| `DevicePairingStore` | symbol | `DevicePairingStore` | `mobile/lib/src/storage/pairing_store.dart:58` |
| `HomeShell` | symbol | `HomeShell` | `mobile/lib/src/ui/home_shell.dart:25` |
| `POST /chat/stream` | route | `chat_stream` | `src/cortex/api/routes/chat.py:130` |
| `GET /sessions/{id}` | route | `get_session` | `src/cortex/api/routes/sessions.py:89` |
| `ExecutionModule` | symbol | `ExecutionModule` | `src/cortex/execution/module.py:27` |
| `ExecutionModule.stream_chat` | symbol | `ExecutionModule.stream_chat` | `src/cortex/execution/module.py:110` |
| `ExecutionModule.start_turn` | symbol | `ExecutionModule.start_turn` (design-time) | `src/cortex/execution/module.py` (not written yet) |
| `ExecutionModule.resume_turn` | symbol | `ExecutionModule.resume_turn` (design-time) | `src/cortex/execution/module.py` (not written yet) |
| `TraceRecorder` | symbol | `TraceRecorder` | `src/cortex/trace/recorder.py:77` |
| `loop_events` | entity | `loop_events` | `migrations/007_traces.sql:11` |
| `GET /chat/stream/resume` | route | `chat_stream_resume` (design-time) | `src/cortex/api/routes/chat.py` (not written yet) |
| `TurnBuffer` | entity | `TurnBuffer` (design-time) | `src/cortex/execution/turns.py` (not written yet) |
| `HistoryCache` | entity | `HistoryCache` | `mobile/lib/src/state/history_cache.dart:383` |

### Flow

#### A cut turn is resumed (happy path)

```mermaid
flowchart LR
  Phone -->|POST /chat/stream| API[cortex.api]
  API -->|start_turn| Exec[cortex.execution]
  Exec --> TurnTask[Turn task, detached]
  TurnTask --> Loop[Agent loop]
  Exec -->|seq 1: turn frame| Buffer[Turn buffer]
  Loop -->|wire frames seq 2..N| Buffer
  Buffer -->|SSE id: seq| Phone
  Phone -.->|connection drops| Buffer
  TurnTask -->|keeps filling| Buffer
  Phone -->|Reconnect: GET /chat/stream/resume with turn_id + after=N| API
  API -->|resume_turn| Exec
  Exec -->|turn_id matches| Buffer
  Buffer -->|frames seq > N, then live| Phone
  Buffer -->|done / error| Phone
  Phone -->|GET /sessions/{id}| API
  API -->|persisted turns, server truth| Phone
```

#### The app opens with no connection, then the server answers

```mermaid
flowchart LR
  Launch --> Cache[History cache]
  Cache -->|cached sessions + turns + cachedAt| Screen[Offline / stale banner]
  Screen -->|connection returns, request answered| Server[Cortex API]
  Server -->|GET /sessions, GET /sessions/{id}| Screen
  Screen -->|server truth replaces cache| Cache
```

#### No resumable turn: never invent

```mermaid
flowchart LR
  Reconnect -->|GET /chat/stream/resume with turn_id + after| API[cortex.api]
  API -->|resume_turn| Exec[cortex.execution]
  Exec -->|404 no_resumable_turn| Screen[Drops unconfirmed tail]
  Screen -->|GET /sessions/{id}| API
  API -->|persisted history| Screen2[Turn shown incomplete, server truth only]
```

### Sequence

#### A cut turn is resumed

```mermaid
sequenceDiagram
  participant Phone
  participant API as cortex.api
  participant Exec as cortex.execution
  participant Buffer as Turn buffer
  participant Loop as Agent loop

  Phone->>API: POST /chat/stream {session_id, message}
  API->>Exec: start_turn(session_id, message, stream, trace_enabled)
  Exec->>Buffer: open(session_id, turn_id) — supersedes the session's previous turn
  Exec->>Loop: stream_chat(...) in a detached asyncio.Task
  Exec->>Buffer: append seq 1 (event: turn, turn_id)
  Buffer-->>API: frame seq 1
  API-->>Phone: id: 1 event: turn {turn_id, session_id}
  Loop-->>Exec: LoopEvent (thinking, text, tool_start, tool_done, …)
  Exec->>Buffer: append seq 2..k (wire frame, clear text)
  Buffer-->>API: frames seq 2..k
  API-->>Phone: id: 2..k event/name + data
  Note over Phone,API: connection drops (lift, dead zone)
  API->>Buffer: stop reading — the turn task keeps running
  Loop-->>Exec: more LoopEvents
  Exec->>Buffer: append seq k+1..N
  Phone->>API: GET /chat/stream/resume?session_id=&turn_id=&after=k
  API->>Exec: resume_turn(session_id, turn_id, after=k)
  Exec->>Buffer: replay(turn_id, after=k)
  Buffer-->>API: frames seq k+1..N, then live tail while running
  API-->>Phone: id: k+1..N event/name + data
  Loop-->>Exec: ResponseDoneEvent
  Exec->>Buffer: append seq N (event: done), mark Complete
  Buffer-->>API: frame seq N
  API-->>Phone: id: N event: done
  Phone->>API: GET /sessions/{id}?limit=50
  API-->>Phone: persisted session + messages (server truth)
```

#### Resume answered 404 `no_resumable_turn`

```mermaid
sequenceDiagram
  participant Phone
  participant API as cortex.api
  participant Exec as cortex.execution
  participant History as sessions

  Phone->>API: GET /chat/stream/resume?session_id=&turn_id=&after=k
  API->>Exec: resume_turn(session_id, turn_id, after=k)
  Exec-->>API: NoResumableTurn (absent, expired, superseded, turn_id mismatch, after past end)
  API-->>Phone: 404 {"error": "no_resumable_turn"}
  Phone->>Phone: drop the cut turn's unconfirmed tail
  Phone->>API: GET /sessions/{id}?limit=50
  API->>History: get_conversation(session_id, limit=50)
  History-->>API: session + persisted messages
  API-->>Phone: 200 session + messages
  Phone->>Phone: replace open turns, mark the turn incomplete, rewrite cache
```

### State machines

#### Turn

```mermaid
stateDiagram-v2
  %% Turn
  [*] --> streaming
  streaming --> awaitingAnswer : ask_user / consent_requested
  streaming --> complete : done
  streaming --> incomplete : stream ends without done
  streaming --> failed : error frame
  streaming --> disconnected : transport failure
  disconnected --> resuming : reconnect / app resume +
  resuming --> streaming : first replayed frame +
  resuming --> complete : replay ends with done +
  resuming --> awaitingAnswer : replay halts on a question +
  resuming --> incomplete : no_resumable_turn +
  resuming --> failed : error frame in replay +
  awaitingAnswer --> complete : answer sent
  complete --> [*]
  incomplete --> [*]
  failed --> [*]
  disconnected --> [*] : superseded by a new turn
```

#### Turn buffer

```mermaid
stateDiagram-v2
  %% Turn buffer
  [*] --> Running : POST /chat/stream starts the turn
  Running --> Complete : terminal frame (done / error)
  Running --> Expired : TTL reached / frame cap reached (no longer resumable) / superseded by a new turn
  Complete --> Expired : TTL expires / superseded by a new turn
  Expired --> [*]
```

#### History cache

```mermaid
stateDiagram-v2
  %% History cache
  [*] --> Empty
  Empty --> Populated : save() with the pairing's baseUrl
  Populated --> Stale : rendered with the server unreachable
  Stale --> Populated : reconciled with server truth
  Populated --> Empty : unpair()
  Stale --> Empty : unpair()
```

## Design answers

| # | Question | Answer | Date |
|---|---|---|---|
| 1 | Which approach to offline cache and stream resume? | 2026-12-28, owner in chat — "Cache + resume server (Recommended)" — local cache of sessions and the open turn plus a server-side resume contract (the existing loop_events table already stores per-session seq); reconnect resumes the cut turn without resending the user message. Client must not invent an answer it did not see; unpair clears the cache; token stays in the keystore. Scope is issue #251. | 2026-12-28 |

## Further Notes

- The owner's answer names `loop_events` as the existing per-session seq store. The table and its
  seq continuity exist, but as a resume log it is falsified by Premises 2 and 3: trace rows are
  written only for trace-enabled sessions (the app creates untraced sessions), their payloads are
  pseudonymized by the rizzo-pii sidecar before insert, and rows are deleted after 30 days. The
  design therefore reuses the **numbering discipline** (monotonic seq per session/turn) and puts
  the clear-text frames of the live turn in a separate, bounded, in-memory turn buffer; the trace
  store is untouched.
- ADR-0032's "adds no endpoint" was a decision for ticket #236 (the client consumes the API as
  shipped). The server resume contract is the new decision recorded in ADR-0035; no existing ADR
  is edited.
- The tracker allows splitting into two PRs; the phase plan carries one ticket. If the
  implementation splits, the server resume contract lands first (its contract is what the client
  tests fake) and each slice keeps the other's docs aligned.
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Cache + resume server (Recommended)" | sha256:cf80ce80b4c6873f6a24a2f63fa9a310959124bfeef9d2b292a1960e02ce2828 | sig:OS5me/9uUVygnNtlUSLgeOBKPBLxd7c05VTHcCRFbSIjqBdUOV8ILWbp8NWcfmTOcdRoCNMoenQNc+SbTbR2CA== |
