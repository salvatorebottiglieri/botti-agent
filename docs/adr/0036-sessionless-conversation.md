# ADR-0036: Sessionless conversation — one Conversation, hidden Threads and Runs, clear-text debug seam

## Status

Accepted (2026-12-29) — owner design answers on issue #281: "Accetta tutte le raccomandate (Recommended)" (Q1–Q8, Q10 option A; Q9 option B). Spec:
[`docs/specs/sessionless-conversation.md`](../specs/sessionless-conversation.md). Design:
[`docs/design/sessionless-conversation.md`](../design/sessionless-conversation.md). Tracker: #281,
delivered by #285–#288. Amends, for this delivery, ADR-0032's session-oriented client assumption:
the server now has one continuous conversation while the existing Flutter client keeps working
unchanged through the compatibility routes.

## Context

Cortex was built around **sessions** as the user-facing container: the API, Postgres schema,
agentic loop, goals, notifications and the Flutter client all created or listed sessions. The
measured premises on the sessionless branch (spec `## Premises`) are unambiguous:

- every message belongs to one session (`messages.session_id NOT NULL`), and context is read from
  one session's last 20 messages;
- turn-buffer resume and pending consent are keyed by session id; the mobile client creates
  sessions explicitly and sends `session_id` on chat and resume;
- goal execution created an anonymous session no user could see or link back to;
- the only structured process record was the opt-in, pseudonymized, retention-deleted
  `loop_events` trace store — there was no hidden thread/run model, no clear-text debug seam, no
  read-only debug API and no bounded retention tiers for debug data.

The owner's product decision (#280/#281) is one continuous conversation per installation, with
Cortex managing hidden threads/runs for topics, goals and background work, inspectable through a
debug seam. Q1/Q3 keep the existing mobile app working unchanged during the migration; Q8/Q9
choose clear-text debug events in local Postgres with separate retention tiers and `loop_events`
untouched.

## Decision

**Model.** One **Conversation** per Cortex installation is the only conversation the user
experiences. Behind it Cortex keeps hidden **Threads** stored as extended `sessions` rows (`kind`
`main`, `topic`, `goal`, `background`, `legacy`; `conversation_id`, `title`, `summary`,
`summary_through_message_id`) and **Runs** (`runs` table: `conversation_id`, `thread_id`, `kind`,
`status` `pending → running → completed|failed|cancelled`, stop reason, timing, token totals,
optional `goal_id`). Messages gain a nullable additive `run_id`. The visible conversation is a
read model (`GET /conversation`) projecting ordered turns from `main`/`topic`/`legacy` threads
only; goal and background internal transcripts stay hidden. A terminal goal/background run
appends an assistant report turn to the `main` thread (Q7/Q10).

**Migration.** One additive, idempotent migration (`migrations/014_sessionless_conversation.sql`)
creates `conversations`, `runs`, `debug_events` and the new `sessions`/`messages` columns and
indexes, inserts the deterministic default Conversation, backfills every existing session and
message to it, selects the most recently active non-ended legacy session as `main` (or creates a
fresh active `main` thread), and preserves existing `sessions`, `messages`, `goals`, `loop_events`
and all existing rows. No table is renamed or dropped; the existing pre-migration backup path runs
first.

**Compatibility.** Every existing `/sessions*`, `/chat`, `/chat/stream`,
`/chat/stream/resume` and `/sessions/{id}/pending-consent` route keeps its status code, shape and
payload fields. A legacy session is a hidden `kind='legacy'` thread linked to the Conversation;
its turn buffer/resume contract (#251, ADR-0035) and consent/pending-consent path are unchanged.
New `POST /chat`/`POST /chat/stream` accept an omitted `session_id` and route through the
deterministic-first + injected topic router; the `turn` SSE frame and `ChatResponse` gain additive
`conversation_id`/`thread_id`/`run_id` fields; `GET /chat/stream/resume` resolves `turn_id` without
`session_id`. Old clients ignore additive fields and keep working.

**Debug seam and debug API.** A new `observability` module (group 3 consumer, beside `trace`) owns
`runs` and `debug_events`. Every chat/goal/background Run records a clear-text structured event
stream through the agentic-side `DebugSink` protocol (injected by the composition root, no upward
`agentic → observability` edge): `run_started`, `thread_routed`, `context_assembled` (bounded blocks
+ truncation manifest), `prompt`, `model_response` (decision/text/reasoning, token usage, latency,
model, stop info), `tool_start`/`tool_done` (name, call id, arguments, output/error, duration),
`consent_requested`/`consent_resolved`, `thread_summary_updated`, `error` and `run_finished`. Each
event carries the conversation/thread/run ids and a per-run `seq` starting at 1, gap-free and
monotonic; a failed insert logs a warning without consuming a sequence number. The recorder is
fail-open: a sink or storage failure never alters SSE frames, message persistence, tool execution
or consent. `loop_events` stays the separate opt-in pseudonymized trace store and is never written
or read by the debug seam. Read-only endpoints (`GET /debug/threads`,
`GET /debug/threads/{thread_id}`, `GET /debug/runs/{run_id}`,
`GET /debug/runs/{run_id}/events`) search/filter hidden threads (including goal/background
transcripts), expose runs and ordered events, require the existing bearer token, return no data
without it and accept no mutating method.

**Retention (Q8/Q9 option B).** Visible conversation turns and thread summaries stay until owner
deletion. Hidden `goal`/`background` raw transcript messages default to 30 days; structured
`debug_events` default to 7 days. Both windows are configurable (`observability.*` settings,
`OBSERVABILITY_*` env vars) and are deleted by an idempotent CLI job (`cortex debug:cleanup`,
strict `created_at < cutoff`) that never touches visible turns, thread rows or summaries. No API
route mutates or deletes debug data.

**Boundaries.** `observability` is in group 3 with a `protected` contract
(`cortex.observability.service`, `cortex.observability.repository`), is in the `cortex.shared`
forbidden list, is covered by `DOOR_MODULES` and is proven by a control violation test; the debug
API imports only the observability/sessions doors. Tests, docs and the ADR move with the code; an
API demo (`tests/app/demo/sessionless-conversation.py`) proves AC-1..AC-11 in order.

## Alternatives considered

- **Reuse `loop_events` as the debug store.** Rejected: it is opt-in per session, pseudonymized
  before insert, retained/deleted separately and assumes the PII sidecar; it cannot show the real
  context, prompt, tool arguments or outputs the debug panel needs.
- **Pseudonymize debug payloads, or store only ids/tokens/timings.** Rejected: the owner chose
  clear-text local debug data (Q8=A) precisely so the debug panel can diagnose context and tool
  failures; metadata-only events cannot explain a bad prompt or tool output.
- **Keep sessions as the user-facing container, add debug metadata only.** Rejected: it leaves one
  continuous relationship split across arbitrary session rows and keeps goal/background work
  anonymous; the owner's product model is one Conversation per install.
- **Collapse existing sessions into one canonical row or remove legacy routes.** Rejected: both
  break existing clients or lose per-thread history; additive hidden threads plus compatibility
  routes keep the old app working while new clients use the single Conversation.
- **LLM topic routing for every message, or no automatic topic threads.** Rejected: per-message
  routing adds latency/cost; no topic threads leaves the cross-thread model empty. The chosen
  deterministic-first policy plus a small injected router balances both (Q5=A).
- **Cleanup through an API route.** Rejected: debug/conversation routes stay read-only; retention
  is an operator CLI job following the existing `traces:cleanup` convention.

## Consequences

- One Conversation persists across clients/devices and tokens; `/conversation` is the only
  user-facing read model. Session rows become hidden threads; existing DB rows survive unchanged
  and link to the default Conversation through the additive migration.
- Old clients continue to use `/sessions`, `/chat*`, resume and per-session pending consent without
  changes; new clients can chat without `session_id`, resume by `turn_id` and read the conversation
  or the debug seam.
- Goals and background runs are auditable through hidden threads/runs; terminal reports surface in
  the main conversation and the existing Goals API/UX stays functional.
- Debug storage grows in local Postgres under the existing bearer token; the cleanup job bounds
  debug events (7 days default) and hidden raw transcripts (30 days default), while visible turns
  and summaries remain until owner deletion. A failed debug recorder never breaks a turn.
- `loop_events` keeps its opt-in pseudonymized trace contract and retention untouched; the two
  stores are never mixed.
- The module map gains `observability` in group 3 with a protected door, the shared-kernel
  forbidden list and a control violation test; `architecture.md`, `agentic-loop.md`, `CONTEXT.md`,
  `sessions.md` and this ADR record the new model, migration, compatibility and debug seam.
