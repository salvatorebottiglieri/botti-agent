# Sessions, hidden threads and the single conversation

> **Current truth** for conversation/thread storage, the `/sessions` compatibility
> surface, runs and the debug read model. Decisions: [ADR-0036](../adr/0036-sessionless-conversation.md)
> and [ADR-0035](../adr/0035-turn-resume-contract.md); feature spec:
> [`sessionless-conversation.md`](sessionless-conversation.md). Terminology:
> `CONTEXT.md` (Conversation, Thread, Legacy session, Run, Thread summary,
> Debug event).

## Sources of truth

- `src/cortex/sessions/` — `PostgresSessionRepository` (legacy session contract),
  `PostgresThreadRepository` (Conversation/Thread read model, hidden messages,
  hidden transcript retention), `models.py`, `interfaces.py`, `policy.py`.
- `src/cortex/execution/` — routing, hidden goal/background thread creation and
  the per-thread turn buffer.
- `src/cortex/observability/` — `runs`, `debug_events`, `ObservabilityService`.
- `migrations/014_sessionless_conversation.sql` — additive, idempotent schema.
- `src/cortex/api/routes/{sessions,conversation,debug}.py` — HTTP surface.

## Model

- **Conversation** — one deterministic row in `conversations`
  (`00000000-0000-0000-0000-000000000001`) shared by every client and bearer
  token. `GET /conversation` returns its identity and visible turns.
- **Thread** — a `sessions` row extended with `conversation_id`, `kind`
  (`main`, `topic`, `goal`, `background`, `legacy`), `title`, `summary` and
  `summary_through_message_id`. Exactly one `main` thread exists per
  Conversation (partial unique index). Only `main`, `topic` and `legacy` threads
  are visible in the Conversation projection; `goal` and `background` internal
  transcripts stay hidden and inspectable through the debug seam.
- **Legacy session** — an existing session row with `kind='legacy'` linked to
  the default Conversation. `POST /sessions`, `GET /sessions*`,
  `POST /sessions/{id}/messages`, `/end`, `/resume` and
  `/sessions/{id}/pending-consent` keep their existing shapes and status codes;
  a legacy chat turn runs against that thread with the existing TurnBuffer and
  pending-consent semantics.
- **Message** — one row in `messages` linked to a thread (`session_id`), with
  nullable additive `run_id` naming the Run that produced it. Hidden goal and
  background threads persist their own raw transcript here.
- **Thread summary** — bounded text stored on the Thread with a
  `summary_through_message_id` watermark; sibling summaries are bounded (≤5,
  ≤2000 chars each) in cross-thread context and visible summaries stay until
  owner deletion.
- **Run** — one execution of a thread (`runs` table): `id`, `conversation_id`,
  `thread_id`, `kind` (`chat`, `goal`, `background`), `status` (`pending` →
  `running` → `completed`/`failed`/`cancelled`), `stop_reason`, optional
  `goal_id`, timing, token totals, error and metadata. Every sessionless chat
  turn, goal run and background run creates one; terminal goal/background runs
  append an assistant report turn to the `main` thread while the internal
  transcript remains hidden.
- **Debug event** — an append-only `debug_events` row scoped to a Run with a
  per-run `seq` starting at 1 (gap-free, monotonic), event type, payload and the
  conversation/thread/run ids. The clear-text seam is separate from the opt-in
  pseudonymized `loop_events` trace store.

## HTTP surface

| Route | Contract |
|---|---|
| `GET /conversation?limit=&before=` | the one Conversation and its visible turns across `main`/`topic`/`legacy` threads, grouped by `(thread, run)`, oldest first; `limit` 50 default / 200 max |
| `GET /conversation/pending-consent` | answerable pending consent across interactive threads, or 404 |
| `GET /debug/threads?q=&kind=&state=&limit=&before=` | searchable/filterable hidden threads (`q` searches title, summary and message content); `DebugThreadSummary` carries `message_count` and `run_count` |
| `GET /debug/threads/{thread_id}?limit=&before=` | thread summary, newest-first runs and paginated hidden-thread messages (including goal/background internal transcript) |
| `GET /debug/runs/{run_id}` | one Run record; 404 when missing |
| `GET /debug/runs/{run_id}/events?after_seq=&limit=` | ordered debug events with `next_after_seq`; 404 when the run is missing |
| `POST/GET /sessions…`, `POST /chat*`, `GET /chat/stream/resume`, `GET /sessions/{id}/pending-consent` | unchanged legacy/current contracts |

All `/conversation` and `/debug/*` routes require the existing bearer token
(401 without it). The `/debug/*` routes are read-only: only `GET` is mounted and
a mutating method receives 405; no debug route mutates stored data.

## Retention and cleanup

| Tier | Default | Cleanup |
|---|---|---|
| Visible conversation turns and thread summaries | until owner deletion | never deleted by the cleanup job |
| Hidden `goal`/`background` raw transcript messages | 30 days (`observability.hidden_transcript_retention_days`) | `cortex debug:cleanup` |
| Structured `debug_events` (and their debug-only inspection) | 7 days (`observability.debug_event_retention_days`) | `cortex debug:cleanup` |

`debug:cleanup` uses strict `created_at < cutoff`, is safe on an empty database
and idempotent, and touches only `debug_events` and hidden-thread `messages`
rows (never visible turns, thread rows or summaries). `runs` rows are not
deleted by this job. Both windows are configurable via YAML
(`observability:` section) or environment
(`OBSERVABILITY_HIDDEN_TRANSCRIPT_RETENTION_DAYS`,
`OBSERVABILITY_DEBUG_EVENT_RETENTION_DAYS`) and CLI flags
(`--transcript-days`, `--debug-days`).

## Module and boundary contracts

`sessions` owns `conversations`, `sessions` and `messages`; `observability`
owns `runs` and `debug_events`; cross-module references are bare UUIDs. The
agentic loop receives the structural `DebugSink` protocol defined in
`cortex.agentic` and never imports `observability`; `observability` is in group
3 with a protected contract, is forbidden from `cortex.shared`, and is covered
by `DOOR_MODULES` in `tests/unit/test_module_boundaries.py`.

## Testing

- `tests/unit/sessions/`, `tests/unit/test_migrations_sessionless.py` — model,
  repository and migration invariants.
- `tests/unit/api/test_conversation_routes.py`, `test_conversation_consent.py`,
  `test_chat_sessionless.py`, `test_debug_routes.py` — read models, routing,
  compatibility and read-only authenticated debug API.
- `tests/unit/execution/test_sessionless_turn.py`, `test_goal_thread.py`,
  `test_thread_routing.py` — sessionless turns, hidden goal/background threads,
  report turns and routing decisions.
- `tests/unit/observability/test_debug_seam.py`,
  `test_no_loop_events_mix.py`, `test_retention.py`, `test_run_recorder.py` —
  event coverage, fail-open, trace separation, lifecycle/seq and retention tiers.
- `tests/app/demo/sessionless-conversation.py` — API demo covering AC-1..AC-11.
