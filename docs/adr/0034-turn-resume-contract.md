# ADR-0034: A server-side turn buffer and resume contract for a cut stream

## Status

Accepted (2026-12-28) — owner design answer on issue #251: "Cache + resume server
(Recommended)". Spec: [`docs/specs/mobile-offline-resume.md`](../specs/mobile-offline-resume.md).
Tracker: issue #251. Amends, for this ticket only, ADR-0032's consequence that the client "adds
no endpoint": the resume contract is a server change and its own decision, recorded here.

## Context

ADR-0032 built the Android client to consume the API as shipped, and `docs/specs/mobile-app.md`
states the consequence honestly: "Cortex has no resume endpoint, and the app does not pretend
otherwise." On a phone the network drops mid-answer, and the only recovery today is *Reconnect*,
which resends the last user message as a new turn: a duplicate user message in the session, a
second model run, and potentially repeated tool side effects (the loop persists the user message
at turn start; the stream is iterated inline in the HTTP response, so the turn dies with the
connection).

Issue #251 names the existing `loop_events` table as the place a resume contract might stand on.
Measured on this branch (premises 2 and 3 of the spec), that is false as a resume log:

- rows are written only when the session has `trace_enabled` **and** a recorder is injected; the
  app creates sessions without the trace flag, so an ordinary mobile session has no rows;
- the payload is pseudonymized through the rizzo-pii sidecar before insert (`_PII_FIELDS`:
  text deltas, done message, tool output/error, questions) — the resumed answer would show
  placeholders instead of what the user was reading;
- rows older than `TRACE_RETENTION_DAYS` (30) are deleted, and capture is fail-closed (a down
  sidecar drops the rest of the turn).

## Decision

Add a **turn buffer** and a **resume route** to the API, and keep the trace store untouched.

- **Turn buffer.** Per session, process-local, holding the session's latest turn: its `turn_id`,
  user message, the ordered clear-text wire frames from seq 1, the terminal status, and when it
  became terminal. Bounded in frames and time, lazily expired. One turn per session buffer: a new
  turn supersedes the old buffer.
- **Detached turn.** `POST /chat/stream` runs the loop in an `asyncio.Task` with a strong
  reference (the `_spawn_goal_task` pattern) that appends encoded frames to the buffer; the HTTP
  response tails the buffer. A disconnect stops the reader, not the turn.
- **Wire contract.** Every frame carries `id: <seq>` (monotonic per turn from 1); the turn opens
  with a `turn` frame carrying `{"turn_id", "session_id"}` at seq 1. The existing frame names and
  payload fields are unchanged.
- **Resume route.** `GET /chat/stream/resume?session_id=<id>&turn_id=<uuid>&after=<seq>` replays
  buffered frames with `seq > after` and then, if the turn is still running, continues live to
  `done`/`error`. `404 no_resumable_turn` when the buffer is absent, expired, superseded, or its
  `turn_id` differs; the client then reconciles from `GET /sessions/{id}` and drops the
  unconfirmed tail — it never invents an answer.

## Alternatives considered

- **Use `loop_events` as the resume log.** Rejected on the measurements above: opt-in per session
  (off for the app), pseudonymized payloads (not what the user saw), retention-deleted, and it
  depends on the PII sidecar being up. Turning capture on for every mobile session would make
  the privacy sidecar a hard dependency of every chat turn and still store placeholders, not the
  answer.
- **Client-side replay only** (refetch `GET /sessions/{id}` and show what the server persisted).
  Rejected: the loop persists an assistant message only at the end of a completed iteration, so a
  turn cut mid-iteration has nothing to replay; it cannot resume a cut turn, which is what the
  owner asked for.
- **Persist the turn frames in Postgres** (a new table `turn_events`). Rejected for now: the
  resume window is minutes and the server is one process; an in-memory bounded buffer adds no
  migration, no write amplification on the hot stream path and no retention job. A multi-worker
  deployment is out of scope and would reopen this.
- **Reuse the `POST /sessions/{id}/resume` route** for stream resume. Rejected: that route owns
  the session lifecycle (`idle` → `active`); a stream resume is about a turn and must not mutate
  session state.

## Consequences

- The API gains one route and the `id:` field plus one `turn` frame on an existing stream.
  ADR-0032's "consumes, never extends" still describes the client's role; the server contract is
  this ADR's.
- An older app tolerates the new frame (unknown event names and `id:` are already ignored) but
  cannot resume; it keeps today's resend behaviour.
- A server restart loses live buffers: the app answers `no_resumable_turn`, reconciles from the
  persisted history and shows the turn interrupted. That is an honest, documented gap, not a
  silent wrong answer.
- `docs/specs/mobile-app.md` must be updated where it states there is no local cache and no
  resume endpoint, in the implementing slice.
