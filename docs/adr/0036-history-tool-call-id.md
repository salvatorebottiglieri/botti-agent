# ADR-0036: Expose the stored `tool_call_id` and tool-call fields to rebuild history tool cards

## Status

Accepted (2026-12-29) — owner decision on issue #279: "on reopened sessions, tool cards must be
reconstructed from stored history. Server conversation messages must expose what the client needs
(`tool_call_id` and tool-call fields); Android `ChatState.fromConversation` must rebuild the turns
grouped per user turn, creating ToolPart cards (tool name, call id, arguments/outcome,
success/error) from assistant `tool_calls` and matching them to `tool_result` messages by
`tool_call_id`, then the final answer text/reasoning — no tool_result as plain text assistant
bubbles, no duplicates/empty bubbles." Spec:
[`docs/specs/mobile-history-tool-cards.md`](../specs/mobile-history-tool-cards.md). Tracker: issue
#279. Amends, for this read field only, ADR-0032's consequence that the client "adds no field":
the server already stores the field on every message row and the route only projects it.
Supersedes, for this feature, ADR-0032's "renders reopened turns as their text" clause, which
rested on the premise that history carried no tool events.

## Context

ADR-0032 built the Android client to consume the API as shipped and render a reopened session as
its stored text, because `mobile-app.md` stated that history carried no tool events. That premise
was false: `messages` stores `tool_calls` JSONB and, since migration 006, `tool_call_id` on every
`tool_result` row, and the read route already exposed `tool_calls` (premises P1–P3, P7, P10 of the
spec). Only `MessageResponse` omitted `tool_call_id`, and the client's `ChatMessage` parsed neither
field, so a reopened session rendered each stored `tool_result` as a separate plain assistant text
bubble with no tool card, tool name, call id or outcome.

## Decision

Expose the already-stored link on the existing read shape and reconstruct structured turns on the
client:

- **Server:** `MessageResponse` gains a nullable `tool_call_id`; `GET /sessions/{id}` (and
  `POST /sessions/{id}/messages`) map it from the stored `Message`; `tool_calls` keeps its
  `{id, name, arguments}` entries. No new route, query, migration or change to how the loop stores
  messages; `MessageCreate` is unchanged.
- **Client:** `ChatMessage` parses `tool_calls` into `ToolCall(id, name, arguments)` and
  `tool_call_id` leniently; `ChatState.fromConversation` groups messages per user turn, creates
  one `ToolPart` per call, matches `tool_result` rows by `tool_call_id` (in-order fallback for
  legacy id-less rows), resolves success/output or the stored `Error: ` prefix into
  failure/error, and appends the final answer `TextPart` and reasoning on the same turn. A
  `tool_result` never becomes a text bubble; unmatched calls stay unresolved and orphan results
  are dropped.

## Alternatives considered

- **Keep the server untouched and pair calls and results by order alone.** Rejected: `tool_call_id`
  is already stored and pairing by position is ambiguous for partial rounds or parallel calls; the
  issue's expected contract names matching by `tool_call_id`.
- **Add a new `/history` endpoint or new SSE tool fields.** Rejected: the failure is a missing
  projection on the existing `GET /sessions/{id}`, not a missing surface; a new endpoint would
  enlarge the wire contract for a field the database already stores.
- **Persist a success flag or change the loop's storage format.** Rejected by the issue scope
  ("out of scope: changing how the loop stores messages"); the existing `Error: ` prefix is the
  storage convention and the limitation is recorded in the spec (D6).
- **Reconstruct only client-side with a separate parser and leave the server schema alone.**
  Rejected: without `tool_call_id` the client cannot reliably match results to calls, and the
  stored `tool_calls` alone carry no result outcome link.

## Consequences

- ADR-0032's "Consumes, never extends" still describes the client's role; this one read field is
  the server contract amended for the reason above, recorded here like ADR-0035's resume route.
- An older server that omits `tool_call_id` still works: the client's parser is lenient and pairs
  legacy results in order; an older client that ignores unknown fields keeps working.
- A successful tool output that itself starts with `Error: ` is indistinguishable from a failure
  in history, because the loop stores no success flag; the limitation is documented in the spec
  and changing loop storage remains out of scope.
- `docs/specs/mobile-app.md` must state the new current truth (reopened history reconstructs tool
  cards) in the implementing slice.
