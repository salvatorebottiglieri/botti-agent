---
feature: mobile-history-tool-cards
repo: salvatorebottiglieri/botti-agent
branch: feat-279-mobile-history-tool-cards
tracker: #279
---

# Tool cards in a reopened mobile session

> Tracker: issue #279. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032 (this feature
> exposes an already-stored field on the existing session read route by the owner's decision on
> #279; the ADR-0032 conflict is recorded in `## Implementation decisions` D1).

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | skip | UI bug fix: renders the existing `ToolCard` from stored history, no new screen, control or layout | — | — |
| 3 · System architecture | run | existing read schema gains `tool_call_id`; reconstructed-history contract and system invariants need one home | — | — |
| 4 · Tickets | run | one tracer-bullet ticket covering server field, client reconstruction and tests | — | — |
| 5 · Program design | run | history grouping algorithm, `ChatMessage`/`ToolCall`/`ToolPart` shapes and the load-bearing decision | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-29, owner in chat — "on reopened sessions, tool cards must be reconstructed from stored history. Server conversation messages must expose what the client needs (`tool_call_id` and tool-call fields); Android `ChatState.fromConversation` must rebuild the turns grouped per user turn, creating ToolPart cards (tool name, call id, arguments/outcome, success/error) from assistant `tool_calls` and matching them to `tool_result` messages by `tool_call_id`, then the final answer text/reasoning — no tool_result as plain text assistant bubbles, no duplicates/empty bubbles. Update docs/specs/mobile-app.md current truth and tests."

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-history-tool-cards.md`, `docs/specs/mobile-app.md`, `mobile/lib/`, `mobile/test/`, `src/cortex/api/`, `tests/unit/` |
| Stored data | no |
| Public surface | yes |
| Tickets | 1 |
| Suggested | high — read paths: docs/specs/mobile-app.md, docs/specs/mobile-history-tool-cards.md, mobile/lib/, mobile/test/, src/cortex/api/, tests/unit/; stored data: no; public surface: yes; tickets: 1; not med because public surface: yes |
| Decision | high |
| Approved | 2026-12-29, owner in chat — "on reopened sessions, tool cards must be reconstructed from stored history. Server conversation messages must expose what the client needs (`tool_call_id` and tool-call fields); Android `ChatState.fromConversation` must rebuild the turns grouped per user turn, creating ToolPart cards (tool name, call id, arguments/outcome, success/error) from assistant `tool_calls` and matching them to `tool_result` messages by `tool_call_id`, then the final answer text/reasoning — no tool_result as plain text assistant bubbles, no duplicates/empty bubbles. Update docs/specs/mobile-app.md current truth and tests." |

## Problem Statement

Reopening a stored session from **Sessions** loses the structured tool calls. While the turn
streams, the app builds a sequence of parts — text runs and tool cards — from the SSE events; when
the same session is read back from `GET /sessions/{id}`, the tool cards disappear and the stored
tool outputs render as plain assistant text bubbles.

The database already holds the structure (P3, P7, P10): a tool round is stored as one `assistant`
message with empty `content` and `tool_calls: [{"id", "name", "arguments"}]`, followed by one
`tool_result` message per call carrying the output (or `Error: <text>` on failure) and the
matching `tool_call_id`, and finally an `assistant` message with the answer. The read route
returns `tool_calls` already (P2) but drops `tool_call_id` from `MessageResponse` (P1), and the
Android model parses neither field (P5). `ChatState.fromConversation` then ignores `tool_calls`
and turns every non-user message with non-empty content — including each `tool_result` — into a
separate assistant `Turn` with an empty user message (P4). The user sees a broken conversation:
extra assistant bubbles with no user prompt, tool outputs as prose, no tool names, no call ids, no
success/error state.

The note in `mobile-app.md` and `chat_state.dart` that history carries no tool events (P9) was
falsified by the stored rows in P3.

## Solution

Two small, coordinated changes; no new endpoint, no migration and no change to how the loop
stores messages.

- **Server — expose the already-stored link on the existing read shape.** `MessageResponse` gains
  a nullable `tool_call_id`; `GET /sessions/{id}` maps it from the stored `Message.tool_call_id`.
  `tool_calls` (already exposed, P2) keeps its `id`, `name` and `arguments`. The `POST
  /sessions/{id}/messages` response carries the same field for schema consistency. The route,
  query and stored data model are unchanged.
- **Android — rebuild structured turns from that response.** `ChatMessage` parses `tool_calls`
  into `ToolCall` values (`id`, `name`, `arguments`) and `tool_call_id`. `ChatState.fromConversation`
  groups every message between one user message and the next into **one** `Turn`:
  - an assistant message with `tool_calls` appends one `ToolPart` per call, in stored order, with
    tool name, call id, arguments and a start time; the call is resolved in place when its
    `tool_result` arrives;
  - a `tool_result` matches its `ToolPart` by `tool_call_id` (with an in-order fallback for
    legacy rows whose id is null) and resolves it with `success: true` + `output`, or
    `success: false` + `error` when the stored content carries the loop's `Error: ` prefix; a
    `tool_result` never becomes a `TextPart` or an assistant bubble;
  - the final non-empty assistant message is split by `ThinkText` into reasoning and the answer
    `TextPart` on the same turn;
  - empty assistant rows are skipped, unmatched/orphan results are dropped, an unmatched call
    stays visible as an unresolved card without inventing a result, and no duplicate or empty
    turns are emitted.
- **Everything that reads history inherits it.** `fromConversation` is the single history path
  for both `openSession` and `_reconcileFromServer` (P12), so reopening a session and reconciling
  after a resume both render tool cards; `ToolPart.arguments` survives the history cache round
  trip.
- **Current truth.** `docs/specs/mobile-app.md` is updated to state that reopened history
  reconstructs tool cards, not plain tool output.

## User Stories

1. As a Cortex Android user reopening a session that used tools, I want its tool calls rendered as
   the same tool cards I saw while streaming, so that I can see which tools ran and in what order.
2. As a user reopening a session, I want each user message and its assistant response — tool
   calls, tool outcomes, final answer and reasoning — grouped into one turn, so that the
   conversation does not split into stray assistant bubbles with no prompt.
3. As a user, I want a tool result to appear inside the card of the call it answers, so that tool
   output is never shown as a plain assistant text bubble.
4. As a user, I want a successful call's card to show its output and a failed call's card to show
   its error and the failure mark, so that I can tell what happened.
5. As a user, I want the card to preserve the stored tool name, call id, arguments and outcome,
   so that the reopened card carries the full record and not a summary.
6. As a user whose turn ran several tool rounds before the answer, I want all cards in stored
   order followed by the final answer, so that the reopened turn reads like the stream did.
7. As a user, I want the model's reasoning stored inside the final answer to stay behind the
   Reasoning toggle after reopening, so that the answer text stays clean.
8. As a user with several user turns in one session, I want each turn grouped under its own user
   message, with no duplicates and no empty bubbles, so that the session is readable.
9. As a user with an older stored session whose `tool_result` rows lack `tool_call_id`, I want the
   results still paired with their calls in stored order, so that old sessions do not regress to
   plain tool output bubbles.
10. As a user opening a session whose stored tool round is partial (a call with no result), I
    want the call still visible without borrowing a success or a failure from nowhere, so that
    nothing is invented.
11. As a user reopening an offline cached session that then reconciles with server truth, I want
    the same structured tool cards in both states, so that the saved banner disappearing does not
    change the conversation shape.
12. As a user, I want read-aloud on a reopened turn to still speak only the answer text and never
    tool output or errors, so that voice stays correct after the reconstruction.
13. As a user whose server has not been upgraded yet, I want the app to keep working with the old
    message shape (no `tool_call_id`, no `tool_calls`), so that the client never crashes on a
    missing field.
14. As a maintainer, I want `GET /sessions/{id}` pinned by a route test that returns
    `tool_call_id` and the `tool_calls` fields, so that a later schema edit cannot starve the app.
15. As a maintainer, I want the reconstruction pinned by Dart tests for grouping, matching,
    success/failure, legacy fallback, orphan handling, reasoning and cache round-trip, so that a
    regression fails the suite.
16. As a developer, I want no new endpoint, no migration, no new dependency and no change to the
    loop's storage format, so that the server and database stay compatible with existing rows.

## Acceptance

- [ ] AC-1: `MessageResponse` exposes `tool_call_id` (nullable); `GET /sessions/{id}` returns it for every message (the call id on `tool_result` rows, null elsewhere) and preserves each `tool_calls` entry's `id`, `name` and `arguments`; `POST /sessions/{id}/messages` returns the same field; no new route, column or migration.
- [ ] AC-2: `ChatMessage.fromJson` parses `tool_calls` into `ToolCall(id, name, arguments)` and `tool_call_id` leniently — absent or malformed fields yield empty/null defaults and never throw.
- [ ] AC-3: `ChatState.fromConversation` groups each user message and every following non-user message into one `Turn`; no assistant-only `Turn` is emitted for tool output; no empty or duplicate turns/bubbles are produced.
- [ ] AC-4: an assistant `tool_calls` row creates one `ToolPart` per call in order (tool name, call id, arguments, start time), and the matching `tool_result` resolves that card in place by `tool_call_id` with `success: true` + `output`, or `success: false` + `error` when the stored content is the loop's `Error: <message>` form; a `tool_result` never becomes a `TextPart`.
- [ ] AC-5: legacy results without `tool_call_id` pair in stored order with the next unresolved card; an orphan result with no matching call is dropped; a call with no result stays an unresolved card and never gets an invented success or failure.
- [ ] AC-6: the final non-empty assistant text is split by `ThinkText` into `reasoning` and one `TextPart` answer on the same user turn; `answerMarkdown`/read-aloud contain only the answer text; empty assistant rows are ignored.
- [ ] AC-7: `ToolPart.arguments` round-trips through the history cache codec, and both `openSession` and `_reconcileFromServer` render the reconstructed cards with no duplicate tool cards after a resume/reconcile.
- [ ] AC-8: `docs/specs/mobile-app.md` states that reopened history reconstructs tool cards, and the Python route test plus Dart tests pin AC-1..AC-7; the existing suites, analyze and guards stay green with no new dependency.

## Premises

Measured on 2026-12-29 from the worktree root on `feat-279-mobile-history-tool-cards` (`664cc23`);
every command is read-only.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | `MessageResponse` does not expose `tool_call_id`, although `Message` and the database do; the read route serializes the stored message without it. | `grep -n "class MessageResponse" -A 7 src/cortex/api/schemas.py; grep -n "MessageResponse(" -A 8 src/cortex/api/routes/sessions.py \| head -12; grep -n "tool_call_id" src/cortex/sessions/models.py migrations/006_message_tool_call_id.sql` | `105:class MessageResponse(BaseModel):` … `111:    tool_calls: list[dict[str, Any]] \| None = None` `112:    created_at: datetime`; `118:            MessageResponse(` `119:                id=m.id,` `120:                role=m.role,` `121:                content=m.content,` `122:                tool_calls=m.tool_calls,` `123:                created_at=m.created_at,` `124:            )`; `src/cortex/sessions/models.py:34:    tool_call_id: str \| None = None  # For TOOL_RESULT messages: the call being answered`; `migrations/006_message_tool_call_id.sql:5:ALTER TABLE messages ADD COLUMN IF NOT EXISTS tool_call_id VARCHAR(255);` | Confirmed |
| P2 | `MessageResponse` already exposes `tool_calls`, and the loop stores each entry as `{id, name, arguments}`. | `grep -n "tool_calls: list\[dict" src/cortex/api/schemas.py; sed -n 555,558p src/cortex/agentic/loop.py` | `73:    tool_calls: list[dict[str, Any]] \| None = Field(None, description="Tool calls if any")`; `111:    tool_calls: list[dict[str, Any]] \| None = None`; `        tool_calls_payload: list[dict[str, Any]] = [` `            {"id": call.id, "name": call.name, "arguments": call.arguments}` `            for call, _ in executed` `        ]` | Confirmed |
| P3 | A tool round is persisted as `assistant` (empty content, `tool_calls`) followed by ordered `tool_result` rows with `tool_call_id`, content `result.output` on success and `Error: {result.error}` on failure; no success flag is stored. | `sed -n 574,601p src/cortex/agentic/loop.py` | `        for call, result in executed:` `            content = (` `                result.output or ""` `                if result.success` `                else f"Error: {result.error}"` `            )` `            if self._session_repository is not None:` `                await self._session_repository.add_message(` `                    session_id,` `                    MessageRole.TOOL_RESULT,` `                    content,` `                    tool_call_id=call.id,` `                )` … | Confirmed |
| P4 | `ChatState.fromConversation` ignores `tool_calls` and `tool_call_id`, and turns every non-empty non-user message — including each `tool_result` — into its own assistant `Turn` with an empty user message. | `grep -n "static ChatState fromConversation" -A 33 mobile/lib/src/state/chat_state.dart` | `389:  static ChatState fromConversation(SessionConversation conversation, {String? currentSessionId}) {` … `391:    for (final message in conversation.messages) {` `392:      if (message.isUser) {` … `401:      }` `402:      if (message.content.trim().isEmpty) continue;` `403:      final split = ThinkText.split(message.content);` `404:      turns.add(` `405:        Turn(` `406:          id: 'history-turn-${message.id}',` `407:          userMessage: '',` … `413:          status: TurnStatus.complete,` `414:        ),` `415:      );` `416:    }` | Confirmed |
| P5 | `ChatMessage` parses only `id`, `role`, `content` and `created_at`; `isToolResult` exists but is unused. | `grep -n "class ChatMessage" -A 27 mobile/lib/src/api/models.dart; grep -rn "isToolResult" mobile/lib mobile/test` | `123:class ChatMessage {` … `131:  factory ChatMessage.fromJson(Map<String, dynamic> json) {` `132:    return ChatMessage(` `133:      id: _str(json['id']),` `134:      role: _str(json['role'], 'assistant'),` `135:      content: _str(json['content']),` `136:      createdAt: _date(json['created_at']),` `137:    );` `138:  }` … `149:  bool get isToolResult => role == 'tool_result';`; `mobile/lib/src/api/models.dart:149:  bool get isToolResult => role == 'tool_result';` | Confirmed |
| P6 | `ToolPart` has no `arguments` field; `ToolCard` draws tool name, outcome line, duration and expandable output; live `tool_start`/`tool_done` carry no arguments. | `grep -n "final class ToolPart" -A 25 mobile/lib/src/state/chat_state.dart; grep -n "class ToolStartEvent\|class ToolDoneEvent" -A 12 mobile/lib/src/api/turn_event.dart` | `59:final class ToolPart extends TurnPart {` `60:  const ToolPart({` `61:    required super.id,` `62:    required this.toolName,` `63:    required this.toolCallId,` `64:    required this.startedAt,` `65:    this.durationMs,` `66:    this.success,` `67:    this.output,` `68:    this.error,` `69:  });` …; `41:final class ToolStartEvent extends TurnEvent {` `42:  const ToolStartEvent({required this.toolName, required this.toolCallId});` … | Confirmed |
| P7 | The Postgres repository already selects, returns and maps `tool_call_id`; only the API response drops it. | `grep -n "tool_call_id" src/cortex/sessions/repository.py` | `93:        tool_call_id: str \| None = None,` `99:                INSERT INTO messages (session_id, role, content, tool_calls, tool_call_id)` `101:                RETURNING id, session_id, role, content, tool_calls, tool_call_id, created_at` `107:                tool_call_id,` `128:                    SELECT id, session_id, role, content, tool_calls, tool_call_id, created_at` `141:                    SELECT id, session_id, role, content, tool_calls, tool_call_id, created_at` `188:            tool_call_id=row["tool_call_id"],` | Confirmed |
| P8 | No mobile test covers a stored `tool_result` row or a `ChatMessage` carrying `tool_calls`/`tool_call_id`. | `grep -rn "role: 'tool_result'" mobile/test \|\| echo 'NO MATCH: role tool_result in mobile/test'; grep -rn "ChatMessage(" -A 5 mobile/test \| grep -E "toolCalls\|toolCallId" \|\| echo 'NO MATCH: ChatMessage toolCalls/toolCallId in mobile/test'` | `NO MATCH: role tool_result in mobile/test`; `NO MATCH: ChatMessage toolCalls/toolCallId in mobile/test` | Confirmed |
| P9 | `mobile-app.md` and the `chat_state.dart` comment state that history carries no tool events and a reopened turn is its text — the current-truth statement this feature falsifies. | `grep -n "History carries no\|reopened\|tool card" docs/specs/mobile-app.md mobile/lib/src/state/chat_state.dart` | `docs/specs/mobile-app.md:173:default, breathing while it still arrives and still under reduced motion. A reopened session`; `mobile/lib/src/state/chat_state.dart:385:  /// Build the turn list from a session's stored messages. History carries no` `...` `387:  /// reopened turn is its text, with the reasoning the stored text still holds` | Confirmed |
| P10 | Migration 006 already added `messages.tool_call_id`; no schema migration is needed for this feature. | `cat migrations/006_message_tool_call_id.sql; grep -n "tool_calls" migrations/004_sessions.sql migrations/002_sessions.sql` | `-- 006_message_tool_call_id.sql` `-- Persist tool_call_id on messages ...` `ALTER TABLE messages ADD COLUMN IF NOT EXISTS tool_call_id VARCHAR(255);`; `migrations/004_sessions.sql:20:    tool_calls JSONB,` `migrations/002_sessions.sql:21:    tool_calls JSONB,` | Confirmed |
| P11 | The mobile CI job runs `flutter pub get`, `flutter analyze`, `flutter test` and `flutter build apk --release`; a Dart baseline for one touched file passes 3 tests. | `grep -n "run: flutter" .github/workflows/ci.yml; cd mobile && flutter test test/chat_reasoning_test.dart --reporter compact` | `148:        run: flutter pub get` `151:        run: flutter analyze` `154:        run: flutter test` `159:        run: flutter build apk --release`; `00:24 +3: All tests passed!` | Confirmed |
| P12 | `ChatState.fromConversation` is called by both `ChatController.openSession` and `_reconcileFromServer`, so one reconstruction covers reopen and reconcile. | `grep -n "ChatState.fromConversation" mobile/lib/src/state/chat_controller.dart` | `139:      state = ChatState.fromConversation(conversation).copyWith(`; `615:      final base = ChatState.fromConversation(conversation);` | Confirmed |
| P13 | The history cache serializes and restores `ToolPart` fields explicitly and currently omits any `arguments` field. | `grep -n "'kind': 'tool'" -A 9 mobile/lib/src/state/history_cache.dart` | `188:          'kind': 'tool',` `189-          'id': part.id,` `190-          'toolName': part.toolName,` `191-          'toolCallId': part.toolCallId,` `192-          'success': part.success,` `193-          'output': part.output,` `194-          'error': part.error,` `195-          'durationMs': part.durationMs,` `196-          'startedAt': part.startedAt.toUtc().toIso8601String(),` `197-        },` | Confirmed |
| P14 | The failure text stored by both chat and goal persistence uses the literal `Error: ` prefix (`f"Error: {result.error}"`). | `grep -n 'Error: {result.error}' src/cortex/agentic/loop.py` | `578:                else f"Error: {result.error}"`; `692:                                        else f"Error: {result.error}"` | Confirmed |
| P15 | The session route tests do not pin `tool_call_id` or a populated `tool_calls` response; the only mention is a fake with `tool_calls=None`. | `grep -rn "tool_call_id\|tool_calls" tests/unit/api/test_sessions_routes.py \|\| echo 'NO MATCH: tool_call_id/tool_calls in tests/unit/api/test_sessions_routes.py'` | `73:                tool_calls=None,` | Confirmed |
| P16 | ADR-0032 says the app consumes the API "as shipped and adds no endpoint, no field and no frame", and renders reopened turns as text because history carries no tool events — an explicit conflict with the owner's #279 decision to expose `tool_call_id`. | `grep -n "Consumes, never extends\|adds no endpoint, no field\|history carries no tool events\|renders reopened turns as their text" docs/adr/0032-flutter-mobile-client.md` | `37:consumes the API as shipped and adds no endpoint, no field and no frame. It is a **separate`; `40:- **Consumes, never extends.** The SSE contract, the session and goal shapes and the consent`; `44:  and renders reopened turns as their text — rather than asking the server to change.` | Confirmed — conflict confirmed; the owner decision on #279 overrides it for this already-stored read field and an ADR records the amendment in phase 3/5. |
| P17 | `mobile-app.md` states read-aloud speaks only `TextPart` answer text, never reasoning, tool output or errors; history `TextPart`s are currently only assistant text. | `grep -n "Read-aloud" docs/specs/mobile-app.md` | `384:\| Read-aloud \| Only `TurnStatus.complete` turns with non-empty answer text show the 48 dp `Read aloud` / `Stop reading aloud` control, including reopened history turns; nothing plays automatically. The spoken text is `markdownToPlainText(turn.answerMarkdown)` — the concatenated `TextPart` answer text with markdown markers stripped, never reasoning, tool output, errors or done metadata. ...` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `ToolPart` (app) | yes — an unresolved call card resolves to success or failure when its `tool_result` is read; live and reconstructed history share the state | required, see [ToolPart](#toolpart) |
| `Turn` (app) | no — history reconstruction emits `TurnStatus.complete` turns; the status machine is unchanged | — |
| `ChatMessage` | no — an immutable row read from `GET /sessions/{id}` | — |
| `MessageResponse` (server) | no — one existing read schema gains the nullable field already on `Message` | — |
| `Session` | no — unchanged | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `GET /sessions/{id}` | route | `src.cortex.api.routes.sessions.get_session` | `src/cortex/api/routes/sessions.py:89` |
| `MessageResponse` | entity | `src.cortex.api.schemas.MessageResponse` | `src/cortex/api/schemas.py:105` |
| `Message` | entity | `src.cortex.sessions.models.Message` | `src/cortex/sessions/models.py:29` |
| `AgentLoop._persist_round` | symbol | `src.cortex.agentic.loop.AgentLoop._persist_round` | `src/cortex/agentic/loop.py:540` |
| `ChatMessage` | external | `cortex_mobile` model | `mobile/lib/src/api/models.dart:123` |
| `SessionConversation` | external | `cortex_mobile` model | `mobile/lib/src/api/models.dart:153` |
| `ChatState.fromConversation` | external | `cortex_mobile` history reconstruction | `mobile/lib/src/state/chat_state.dart:389` |
| `ToolPart` | external | `cortex_mobile` part | `mobile/lib/src/state/chat_state.dart:59` |
| `ToolCard` | external | `cortex_mobile` tool card widget | `mobile/lib/src/ui/chat/parts.dart:72` |
| `ChatController` | external | `cortex_mobile` history open/reconcile | `mobile/lib/src/state/chat_controller.dart:27` |
| `CachedTurn` | external | `cortex_mobile` history cache codec | `mobile/lib/src/state/history_cache.dart:187` |

The Dart rows carry kind `external` on purpose: the vendored model checkers read the Python facts
adapter (`guards/model_facts_python.py`), and the repository keeps no `docs/models/facts.json`.

### Flow

```mermaid
flowchart LR
  Phone[ChatController.openSession / _reconcileFromServer] -->|GET /sessions/{id}| API[GET /sessions/{id}]
  API --> Msg[MessageResponse: role, content, tool_calls, tool_call_id]
  Msg -->|"messages in stored order"| Conv[SessionConversation.fromJson]
  Conv --> CM[ChatMessage: role, content, toolCalls, toolCallId]
  CM --> From[ChatState.fromConversation]
  From -->|"user row"| Turn[Turn for this user message]
  From -.->|"assistant tool_calls row"| Cards[ToolPart per call: name, call id, arguments]
  Cards -->|"tool_result matched by tool_call_id"| Resolved[ToolPart resolved: success + output, or failed + error]
  From -->|"assistant text row"| Text[TextPart final answer + reasoning]
  From -.->|"tool_result row"| Drop[never a plain text bubble]
  Resolved --> Turn
  Text --> Turn
  Turn --> Reopen[Reopened conversation with tool cards]
  Turn --> Reconcile[Reconcile after resume, same structure]
```

### Sequence

```mermaid
sequenceDiagram
  participant Chat as ChatController
  participant API as GET /sessions/{id}
  participant Repo as SessionRepository
  participant Conv as SessionConversation
  participant Msg as ChatMessage
  participant From as ChatState.fromConversation
  participant Turn as Turn / ToolPart / TextPart
  participant UI as ChatScreen / TurnView
  participant Cache as HistoryCache

  Chat->>API: openSession(id) / _reconcileFromServer
  API->>Repo: policy.get_conversation(id, limit)
  Repo->>Repo: SELECT id, role, content, tool_calls, tool_call_id, created_at
  Repo-->>API: Message[] in stored order
  API-->>Chat: MessageResponse[] with tool_calls + tool_call_id
  Chat->>Conv: SessionConversation.fromJson
  Conv->>Msg: ChatMessage.fromJson (toolCalls, toolCallId, lenient)
  Chat->>From: fromConversation
  From->>Turn: one user Turn; ToolPart per call; match tool_result by tool_call_id; TextPart + reasoning
  Turn-->>Chat: ChatState.turns (complete)
  Chat->>Cache: save TurnParts (ToolPart.arguments round-trips)
  Chat-->>UI: TurnView renders ToolCard(s) then the answer
```

The same reconstruction serves the cached-first open (`openSession`) and the server-truth
reconcile (`_reconcileFromServer`); a cached turn holds the same `ToolPart` fields, including the
serialized `arguments`, so the saved-banner swap does not change the card list or duplicate it.

### State machines

### ToolPart

```mermaid
stateDiagram-v2
  [*] --> Running : assistant tool_calls entry read (unresolved during the build)
  Running --> Succeeded : matching tool_result content without the Error prefix
  Running --> Failed : matching tool_result content starts with Error: 
  Succeeded --> [*]
  Failed --> [*]
```

A call with no stored result stays in `Running` (unresolved) in the reconstructed turn: the app
does not invent an outcome for a missing result. In the live stream the same transitions happen
on `tool_start` → `tool_done`; history reconstructs the terminal state from the stored pair.

## Implementation decisions

Decisions inside the owner-approved direction (L-007); alternatives are named where a shape was
not forced by existing code (L-010).

**D1 — Server change is only the read field already stored.** `MessageResponse` gains
`tool_call_id: str | None = None`; `get_session` maps `m.tool_call_id`; `create_message` also
returns `msg.tool_call_id` so both response sites agree with the schema. No new route, schema
object, query, migration or loop write change. `MessageCreate` does not gain `tool_call_id`
(the write API is out of scope; the app never writes tool results). *Conflict surfaced:*
ADR-0032 says the client "adds no endpoint, no field and no frame" and renders reopened turns as
text because history carries no tool events (P16). The owner's decision on #279 explicitly asks
the server to expose `tool_call_id` on the conversation messages read route; an ADR recorded in
phase 3/5 amends ADR-0032 for this already-stored read field, exactly as ADR-0035 amended it for
the resume route. *Alternatives:* reconstructing only from `tool_calls` without `tool_call_id`
(order pairing alone) — rejected: ambiguous when a round has partial results or multiple calls,
and `tool_call_id` is already stored; adding a new `/history` endpoint — rejected: unnecessary and
a larger wire contract.

**D2 — `ChatMessage` gains lenient `toolCalls` and `toolCallId`.** A `ToolCall` value object is
`{id, name, arguments}`; `ChatMessage.fromJson` parses a `tool_calls` list of maps, defaulting
missing/malformed entries to empty strings/arguments and never throwing; `tool_call_id` is a
string or null. `arguments` is kept as `Map<String, Object?>` (a JSON string is decoded when it
contains an object, anything else falls back to an empty map), matching the server's internal
`{id, name, arguments}` shape (P2). *Alternatives:* untyped `Object?` — rejected: harder to
serialize into the cache and to assert; parsing into a class with throwing casts — rejected:
the REST model is lenient by contract (`models.dart` reads fields with defaults) and an old
server must not crash the app.

**D3 — Landing `MessageResponse.tool_call_id` in Python and the route tests.** The Pydantic field
is optional with default `None`, so all existing JSON responses stay valid and an older client
that ignores unknown fields is unaffected. Route tests build a fake repository with stored
`Message` rows carrying `tool_calls` and `tool_call_id` and assert the JSON keys and values; an
existing `create_message` test's `MagicMock` message is updated to carry `tool_call_id=None`
(or a value) so the route can map it explicitly.

**D4 — History groups per user turn.** `ChatState.fromConversation` walks the stored messages
once, keeping an index of the current turn: a `role == "user"` row starts a new `Turn` (id
`history-<message.id>`, user message content); every following row up to the next user row is
attached to that turn. A non-user row before the first user row starts a synthetic turn with an
empty user message so content is not dropped, but a synthetic turn with no parts is never
emitted. `TurnStatus` is `complete` for history turns. *Alternatives:* keeping one turn per
assistant row and grouping later — rejected: it creates the stray bubbles and needs a second
pass; returning parts as one flat list — rejected: the UI keys and renders per turn.

**D5 — Parts are built in stored order, mirroring the stream.** In the current turn:
- an assistant row with `content` splits via `ThinkText.split`: its reasoning is appended to the
  turn reasoning (newline-separated when several rows carry one), and its non-empty answer is
  appended to the last `TextPart` when that is the previous part (the stream's "append to the
  last run when it is text, else start a new run" rule), otherwise a new `TextPart` with id
  `history-<message.id>`;
- an assistant row with non-empty `tool_calls` appends one `ToolPart` per call, in list order,
  with `id: 'history-<message.id>-tool-<call-id-or-index>'`, `toolName`, `toolCallId`,
  `arguments`, `startedAt` from the row's `created_at` (epoch when absent) and `success: null`;
- a `tool_result` row resolves its matching `ToolPart` in place (D6) and never creates a
  `TextPart`;
- an assistant row with empty content and no `tool_calls` is ignored; a tool-result row is never
  treated as answer text.
A turn whose parts and user message are both empty is not emitted; a user row with no parts still
yields its user turn (the user bubble is real). *Alternatives:* one `ToolPart` per assistant
message — rejected: a round with parallel calls has one card per call (as the stream does);
re-using the live `ToolPart.withPart` replacement order — the same in-place id replacement is
used.

**D6 — Matching and success/error from stored rows.** A `tool_result` resolves the first
unresolved `ToolPart` in the current turn with the same `toolCallId`; when the result has no
`tool_call_id` (legacy rows from before migration 006) it pairs with the next unresolved card in
stored order. A result with an id that matches no card is dropped (never a text bubble). If the
stored content begins with the loop's literal `Error: ` prefix (P3/P14), the card resolves with
`success: false`, `error` = the text after the prefix and `output: null`; otherwise `success:
true`, `output` = the content and `error: null`. An empty successful output is preserved as an
empty string, not a missing outcome. *Known storage limitation, recorded:* the loop persists no
success flag, so a successful tool whose output itself starts with `Error: ` is indistinguishable
from a failure; changing how the loop stores messages is out of scope by #279 and the owner
decision. *Alternatives:* leave every historical card unresolved — rejected: the card would look
like a live running tool and hide its outcome; add a server-side computed `success` field —
rejected: it would still read the same content prefix and extends the schema more than the
stored field the owner asked to expose.

**D7 — Arguments are part of the reconstructed card.** `ToolPart` gains an optional
`arguments` (`Map<String, Object?>?`), preserved by `resolvedWith`, written and read by the
history cache codec (`'arguments'`), and populated only from stored `tool_calls` (live
`tool_start` has none, P6). In the expanded `ToolCard`, when `arguments` is non-empty, the card
shows the arguments as a compact mono block above the existing output block, using existing
tokens/components and no new raw construction numbers. The collapsed row still shows the tool
name, outcome summary, duration and the expand control; there is no new screen, dialog, button
or copy outside that label. *Alternatives:* drop arguments — rejected: the #279 expected card
names arguments and the stored call carries them; encode arguments as a preformatted string only
in the part — rejected: a map keeps the cache and tests readable and matches the wire shape.

**D8 — One reconstruction path, no duplicate cards.** Because both `openSession` and
`_reconcileFromServer` call `fromConversation` (P12), they get the same structured turns.
`_mergeReconciledTurns` keeps its existing job — preserving local ask/consent cards and marking a
cut turn incomplete — and must not duplicate tool cards: server truth replaces the local tool
cards for the reconciled turn, and the merge adds only the ask/consent ids not already present.
A test drives open → reconnect/reconcile and asserts exactly one `ToolCard` per stored call, no
`tool_result` text bubble, and the same answer.

**D9 — UI identity and tokens.** Tool cards in history are the existing `ToolCard` keyed by their
stable `ToolPart.id`; the only visual addition is the argument block inside the existing expand
area (D7), styled with `context.cortexText.bodySmall` mono and existing `CortexSpace`/`CortexRadius`
tokens, checked at 320 dp / text scale 2.0 by the existing design-system tests. *Why phase 2 is
skipped:* this is a bug fix restoring cards with the existing component; there is no new screen or
interaction to mock up.

**D10 — Docs and tests in the same delivery.** `docs/specs/mobile-app.md` gains the reopened
history tool-card truth in the "Turning events into a turn" / "Errors, offline" sections and its
test table; the obsolete "history carries no tool events" comment in `chat_state.dart` is
replaced by the new rule. Python route tests pin the server fields; Dart model/history/widget
tests pin the reconstruction, and a Python contract test + lib demo cover the cross-language
shape and ACs for traceability (phase 6). No new dependency, no route and no migration.

**D11 — Phase 3 module boundaries (fixed here as context).** Server: `src/cortex/api/schemas.py`
(`MessageResponse`), `src/cortex/api/routes/sessions.py` (`get_session`, `create_message`), tests
under `tests/unit/api/`. Client: `mobile/lib/src/api/models.dart` (`ChatMessage`, `ToolCall`),
`mobile/lib/src/state/chat_state.dart` (`ToolPart`, `fromConversation`),
`mobile/lib/src/state/history_cache.dart` (codec), `mobile/lib/src/ui/chat/parts.dart`
(argument block), tests under `mobile/test/`. Phase 3 writes the endpoint contract, the data
model and `### System invariants`; the sequence diagram is added there by `uml-modeling`.

## System Architecture

Classification: a bug fix across one existing server read projection (`src/cortex/api`) and the
Flutter client (`mobile/lib`), no new module, no new endpoint, no migration, no new dependency.
The server keeps its existing `api` → `sessions` dependency and the client keeps its existing
layers (`api`, `state`, `ui`); no area boundary moves.

### Endpoint contracts

```text
GET /sessions/{session_id}?limit=50
  Request:  path session_id (UUID), optional limit (default 50); Authorization: Bearer ctx_...
  Response: {
    session: SessionResponse,
    messages: [{
      id: UUID, role: "user" | "assistant" | "tool_result" | ...,
      content: string,
      tool_calls: [{ id: string, name: string, arguments: object }] | null,
      tool_call_id: string | null,
      created_at: datetime
    }]
  }
  Errors:   401 unauthorized
            404 not_found
            422 invalid UUID / limit
  Additive: tool_call_id was stored on Message since migration 006 and is now projected;
            tool_calls was already exposed (P2). No field is renamed or removed.

POST /sessions/{session_id}/messages
  Request:  { role: "user" | "assistant" | "tool_result", content: string,
              tool_calls?: [{ id, name, arguments }] }   (unchanged)
  Response: MessageResponse — the same shape as a GET message, tool_call_id included
  Errors:   401 unauthorized, 404 not_found, 409 session_ended, 422 validation
  Additive: the response gains the nullable tool_call_id; the request is unchanged.
```

### Data model

No database table, column or index changes. The existing `messages` row (migrations 002/004/006)
is the source of truth; this feature only projects one already-stored column through the API.

```text
messages (existing)
  id            UUID primary key
  session_id    UUID
  role          "user" | "assistant" | "tool_result" | "system"
  content       text        (tool_result: result.output, or "Error: <result.error>")
  tool_calls    JSONB null  [{"id": "call_<hex>", "name": "file_read",
                              "arguments": {"path": "README.md"}}]
  tool_call_id  VARCHAR(255) null   (tool_result: the call id being answered)
  created_at    timestamptz
```

Client projection (Dart, `mobile/lib/src/api/models.dart` and `chat_state.dart`):

```text
ToolCall      { String id; String name; Map<String, Object?> arguments }
ChatMessage   { String id; String role; String content;
                List<ToolCall> toolCalls; String? toolCallId; DateTime? createdAt }
ToolPart      { String toolName; String toolCallId; Map<String, Object?>? arguments;
                DateTime startedAt; double? durationMs; bool? success;
                String? output; String? error }
```

`ToolCall.arguments` is a decoded JSON map (a JSON-object string is decoded, anything else is an
empty map); `ChatMessage` and `ToolCall` parse leniently (missing fields default, never throw).
`ToolPart.success`/`output`/`error` are reconstructed from the matching `tool_result` content as
decided in D6; the stored row keeps no separate success flag.

### System invariants

| ID | Invariant (law) | Negation → test | Verified in | Scope |
|---|---|---|---|---|
| N-1 | The read projection is faithful and additive: `GET /sessions/{id}` returns each message's stored `tool_call_id` (call id on `tool_result`, null elsewhere) and every `tool_calls` entry's `id`/`name`/`arguments` unchanged; no new route, column, migration or loop storage write is added. | a stored `tool_result` comes back without its `tool_call_id`, a `tool_calls` field is lost or renamed, or the diff adds a route/migration/loop write | `tests/unit/api/test_sessions_routes.py::TestSessionMessageToolFields::test_get_session_exposes_tool_call_id_and_tool_calls` | local |
| N-2 | History reconstruction groups per user turn: every message between one user row and the next belongs to that user's `Turn`; a `tool_result` never becomes a `TextPart` or an assistant bubble, and no empty or duplicate turn is emitted. | a stored `tool_result` renders as its own assistant text bubble, a tool round splits into extra turns, or an empty assistant turn is emitted | `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n2_groups_per_user_turn_without_tool_result_text` | local |
| N-3 | Tool cards match by call id: each assistant `tool_calls` entry creates one `ToolPart` in order with tool name, call id, arguments and start time; the matching `tool_result` resolves it in place to `success: true` + output, or `success: false` + error (the loop's `Error: ` prefix); a legacy id-less result pairs in order, an orphan result is dropped and an unmatched call stays unresolved without an invented outcome. | two calls swap outcomes, a failed `Error: ` result resolves as success, an id-less legacy result creates a text bubble, or an unmatched call is marked success/failed | `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n3_tool_cards_match_by_call_id_and_success_error` | local |
| N-4 | The final answer and reasoning are kept apart: an assistant text row splits by `ThinkText` into reasoning and one answer `TextPart` on the same turn; `answerMarkdown`/read-aloud contain only the answer text, never tool output or errors. | a tool output appears in `answerMarkdown`, reasoning leaks into the answer text, or the answer lands on a separate turn | `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n4_final_answer_and_reasoning_keep_tool_output_out` | local |
| N-5 | One reconstruction path and a lossless cache: `ToolPart.arguments` round-trips through the history cache codec, and the cached-first open and the server-truth reconcile both come from `ChatState.fromConversation` with no duplicate tool card after a resume. | reopening a cached session loses arguments, reconcile adds a second card per call, or a rebuild path bypasses `fromConversation` | `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n5_arguments_round_trip_and_reconcile_no_duplicates` | local |
| N-6 | Backward compatibility is lenient: an old server response without `tool_call_id` or `tool_calls`, a malformed `tool_calls` entry or a non-map `arguments` never throws and the session still opens; the feature adds no package, route or migration. | a missing/null field crashes `fromJson` or `fromConversation`, or `pubspec.yaml`/routes/migrations gain an entry | `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n6_missing_tool_fields_are_lenient` | local |

### Architecture notes

- **ADR-0036** records the amendment of ADR-0032's "adds no field" clause for this existing read
  field (the owner's #279 decision): the route, query and stored row already carry the data; only
  `MessageResponse`/its route serializer expose `tool_call_id`. The client still consumes the
  shipped API and owns no policy.
- **The error convention is storage, not wire invention.** `AgentLoop._persist_round` and
  `run_goal` write `Error: {result.error}` for failures and raw output for successes; D6 reads
  exactly that convention. Changing the loop's stored shape is out of scope.
- **Cache and reconcile share the model.** `HistoryCache` serializes `ToolPart` fields explicitly
  (P13); adding `arguments` keeps cached and server-reconstructed turns equal. `_mergeReconciledTurns`
  preserves only local ask/consent cards and uses `fromConversation` server truth for tool cards,
  so no duplicate appears.

## Tickets

One tracer-bullet ticket, matching the approved plan (`Tickets: 1`) and review level `high`: the
slice is one vertical path from the stored row through the read projection, the Dart model and
reconstruction to the existing `ToolCard`, with its tests, docs and model, and fits one fresh
context window.

- #279 — Android and server: reconstruct reopened-session tool cards end to end. Blocked by:
  none. Delivers `MessageResponse.tool_call_id` and its mapping in `get_session` /
  `create_message`, lenient `ToolCall`/`ChatMessage` parsing, `ChatState.fromConversation`
  grouping per user turn with `ToolPart` cards matched by `tool_call_id` (success/output vs the
  stored `Error: ` prefix, legacy in-order fallback, orphan drop, unresolved unmatched call),
  `ToolPart.arguments` plus the `ToolCard` argument block and history-cache round-trip, widget
  tests for reopened cards and read-aloud, the Python route test, the Python contract test and
  lib demo for traceability, `docs/specs/mobile-app.md` current truth and the as-built model
  `docs/models/mobile-history-tool-cards.md`.

| Piece | What lands | Pinned by |
|---|---|---|
| Server read projection | `MessageResponse.tool_call_id: str \| None = None`; `get_session` and `create_message` map `msg.tool_call_id`; `tool_calls` already exposed | `tests/unit/api/test_sessions_routes.py` route tests |
| Dart models | `ToolCall{id,name,arguments}`; `ChatMessage.toolCalls` and `toolCallId`, lenient parsing | `mobile/test/api_client_test.dart` model tests |
| History reconstruction | `ChatState.fromConversation` groups per user turn, builds `ToolPart`s in order, resolves by call id, keeps final answer + reasoning, never makes a `tool_result` a text bubble | `mobile/test/history_tool_cards_test.dart` and existing history tests |
| Card and cache | `ToolPart.arguments` shown in the existing expandable `ToolCard`; cache codec round-trips it; reconcile keeps one card per call | widget test and `mobile/test/history_cache_test.dart` |
| Docs and evidence | `docs/specs/mobile-app.md`; `docs/models/mobile-history-tool-cards.md`; contract test and lib demo | `tests/unit/test_mobile_history_tool_cards_contract.py`, `tests/app/demo/mobile-history-tool-cards.py` |

## Testing decisions

A good test observes the wire bytes, the reconstructed state and what the user sees; no private
helper is asserted directly.

- **Server route tests (`tests/unit/api/test_sessions_routes.py`).** `GET /sessions/{id}` returns
  `tool_call_id` on a `tool_result` message, null on a plain user/assistant message, and preserves
  `tool_calls` entries` `id`/`name`/`arguments`; `POST /sessions/{id}/messages` includes
  `tool_call_id`; an existing session response without the field still validates (default null).
- **Dart model tests (`mobile/test/api_client_test.dart` or a new focused file).**
  `ChatMessage.fromJson` parses `tool_calls`/`tool_call_id`; a missing field, a non-list
  `tool_calls`, a malformed entry and a JSON-string `arguments` are lenient and never throw.
- **Dart reconstruction tests (new `mobile/test/history_tool_cards_test.dart`).**
  - one user turn with `assistant(tool_calls)`, two `tool_result`s and the final answer becomes
    one `Turn` with two `ToolPart`s in order followed by a `TextPart`, and no `tool_result` text;
  - success content → `success: true`, `output`, `error: null`; `Error: boom` → `success: false`,
    `error: 'boom'`, `output: null`;
  - arguments are preserved, tool call id/name/start time come from the stored rows;
  - legacy `tool_result` with null `tool_call_id` pairs in order; orphan result dropped; a call
    without result stays unresolved and is not invented;
  - multiple rounds, multiple user turns, consecutive assistant texts and a session with no tool
    calls keep today's clean turns with no duplicates or empty bubbles;
  - `ThinkText` reasoning stays out of `answerMarkdown`; empty assistant rows ignored;
  - `ToolPart.arguments` round-trips through `CachedHistory` JSON; a cached open then server
    reconcile (the `ChatController` path) has one card per call and no duplicate.
- **Widget tests (`mobile/test/chat_turn_test.dart` / new history test).** A reopened session with
  stored tool calls renders `ToolCard`s (name, outcome, success/failure mark) and the answer;
  expanding a history card shows arguments and output; no plain tool-result bubble; 320 dp at
  text scale 2.0 without overflow. Read-aloud on that turn speaks only the answer.
- **Cross-language contract (phase 6).** `tests/unit/test_mobile_history_tool_cards_contract.py`
  reads the Dart tests/sources and the Python route schema so the traceability table names real
  test functions; `tests/app/demo/mobile-history-tool-cards.py` runs the lib-surface demo and
  writes its transcript outside git.
- **Regression.** `flutter analyze`, `flutter test`, `flutter build apk --release`; the Python
  session/agentic tests and the guards named by the workflow. Existing tests with stored
  `ChatMessage` rows (chat_reasoning, history_cache, offline_resume, sessions_goals) stay green.

## Out of scope

- iOS.
- Changing how the loop stores messages (no new column, no success/error field, no rewrite of
  `_persist_round`); the `Error: ` prefix remains the storage convention.
- New endpoints, new SSE event fields, or adding arguments to the live `tool_start` event.
- Reconstructing `ask_user` / `consent_requested` cards from history beyond the existing
  pending-consent read and answered-card merge.
- Tool-call editing, pagination/limit changes, other roles/system messages, or write API changes.
- A product-review mockup: this is a UI bug fix on an existing component.

## Design answers

nessuna domanda aperta — the owner's decision on #279 fixes the contract (server conversation
messages expose `tool_call_id` and the tool-call fields; Android `ChatState.fromConversation`
rebuilds turns grouped per user turn, creating `ToolPart` cards matched to `tool_result` by
`tool_call_id`, then the final answer and reasoning, with no plain `tool_result` bubbles,
duplicates or empty bubbles); the remaining choices are technical and recorded in
`## Implementation decisions` (success/error inferred from the stored `Error: ` prefix, legacy
id-less pairing, arguments on `ToolPart`, and the existing ADR-0032 conflict).

## Verification

Phase 1 is design-only: only this spec changed. The implementation phase runs:

```bash
cd mobile
flutter pub get
flutter analyze
flutter test
flutter build apk --release
```

plus the focused Python session/route tests and the workflow guards. Measured at phase 1 on
2026-12-29: `flutter test test/chat_reasoning_test.dart --reporter compact` → `+3: All tests
passed!`; the full mobile suite, server suite and guards are re-run in phase 6 after the change.
## Program Design

The program design lives in `docs/design/mobile-history-tool-cards.md` (prose plus the machine
`json design` block: call stack, file tree, signatures, exits and the load-bearing decision). It
passes `python3 guards/check_design.py docs/design/mobile-history-tool-cards.md .` in full mode
(exit 0) before this section was appended.

Its shape, in one screen:

- **Server**: `MessageResponse.tool_call_id: str | None = None`; `get_session` maps
  `m.tool_call_id`, `create_message` maps `msg.tool_call_id`; `tool_calls` already exposed; no
  route, query, migration or loop storage change.
- **Dart models**: `ToolCall{id, name, arguments}` and `ChatMessage.toolCalls`/`toolCallId`,
  parsed leniently (`arguments` decoded JSON map, malformed entries skipped).
- **Reconstruction**: `ChatState.fromConversation` groups messages per user turn, appends one
  `ToolPart` per stored call in order, resolves it by `tool_call_id` (legacy in-order fallback)
  into success/output or `Error: ` failure/error, drops orphan results, leaves unmatched calls
  unresolved, keeps the final `ThinkText` answer and reasoning on the same turn, and never emits a
  `tool_result` as a text bubble or an empty turn.
- **Card and cache**: `ToolPart.arguments` is serialized by `HistoryCache` and shown in the
  existing expanded `ToolCard`; both `openSession` and `_reconcileFromServer` use the same
  reconstruction with no duplicate card.
- **Load-bearing choice** (external wire contract): *expose the stored `tool_call_id` on the
  existing session read shape and rebuild history tool cards on the client*, with rejected
  alternatives, consequences and the owner's sign-off of 2026-12-29 recorded in the design's
  `## Decision`, matching ADR-0036.

## Traceability

The acceptance criteria `AC-1`..`AC-8` come from ticket #279. The server projection is pinned
by `tests/unit/api/test_sessions_routes.py`; the Dart behaviour is pinned by
`mobile/test/api_client_test.dart`, `mobile/test/history_tool_cards_test.dart`,
`mobile/test/history_cache_test.dart` and the demo in
`mobile/test/history_tool_cards_demo_test.dart`, all run by the `mobile` CI job with `flutter
test`. The workflow harness's `check_traceability.py` guard resolves Python test nodeids only,
so every row names the Python contract test in
`tests/unit/test_mobile_history_tool_cards_contract.py`:
`test_the_acceptance_criterion_names_a_mobile_test_that_exists` reads this table and asserts that
every Dart test named in the mobile-test column exists as a `test(...)`/`testWidgets(...)` in
the named file (allowing `-` for AC-1, whose check is the server route test), and that the
`mobile` CI job runs `flutter analyze`, `flutter test` and `flutter build apk --release`. The
six system invariants `N-1`..`N-6` are checked against the real sources by the same module.

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-1]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_server_route_tests_pin_tool_call_id_and_tool_calls`, `tests/unit/api/test_sessions_routes.py::TestSessionMessageToolFields::test_get_session_exposes_tool_call_id_and_tool_calls` | - | N-1 |
| AC-2 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-2]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n6_missing_tool_fields_are_lenient` | `mobile/test/api_client_test.dart` — "ChatMessage.fromJson parses tool_calls into ToolCall and keeps tool_call_id"; `mobile/test/api_client_test.dart` — "ChatMessage.fromJson is lenient when tool fields are missing or malformed"; `mobile/test/api_client_test.dart` — "ToolCall.fromJson decodes object-string arguments and falls back to an empty map"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-2 — ChatMessage and ToolCall parse tool fields leniently" | N-6 |
| AC-3 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-3]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n2_groups_per_user_turn_without_tool_result_text` | `mobile/test/history_tool_cards_test.dart` — "groups a user turn with tool cards, results and the answer into one turn"; `mobile/test/history_tool_cards_test.dart` — "groups several user turns and matches cards only inside their own turn"; `mobile/test/history_tool_cards_test.dart` — "ignores empty assistant rows and never emits an empty turn"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-3 — reopened history groups messages per user turn with no plain tool_result text" | N-2 |
| AC-4 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-4]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n3_tool_cards_match_by_call_id_and_success_error` | `mobile/test/history_tool_cards_test.dart` — "groups a user turn with tool cards, results and the answer into one turn"; `mobile/test/history_tool_cards_test.dart` — "infers success from content, preserves an empty output and strips only Error: "; `mobile/test/history_tool_cards_test.dart` — "preserves arguments and ids, falling back to call index and epoch time"; `mobile/test/history_tool_cards_test.dart` — "matches results to calls by tool_call_id even when results arrive out of order"; `mobile/test/history_tool_cards_test.dart` — "reopened session renders tool cards and expands arguments above output"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-4 — stored tool calls become success and failure ToolCard cards" | N-3 |
| AC-5 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-5]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n3_tool_cards_match_by_call_id_and_success_error` | `mobile/test/history_tool_cards_test.dart` — "pairs legacy results without tool_call_id with the next unresolved card in order"; `mobile/test/history_tool_cards_test.dart` — "drops an orphan result with an unknown call id and a legacy result with no card"; `mobile/test/history_tool_cards_test.dart` — "leaves an unmatched call unresolved without inventing an outcome"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-5 — legacy id-less results, orphans and unmatched calls reconstruct safely" | N-3 |
| AC-6 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-6]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n4_final_answer_and_reasoning_keep_tool_output_out` | `mobile/test/history_tool_cards_test.dart` — "splits ThinkText reasoning from the answer and keeps tool output out of it"; `mobile/test/history_tool_cards_test.dart` — "appends consecutive assistant text to one TextPart and joins reasoning with newlines"; `mobile/test/history_tool_cards_test.dart` — "ignores empty assistant rows and never emits an empty turn"; `mobile/test/history_tool_cards_test.dart` — "read aloud on a reopened tool turn speaks only the answer"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-6 — final answer and reasoning stay out of tool output on read-aloud" | N-4 |
| AC-7 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-7]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n5_arguments_round_trip_and_reconcile_no_duplicates` | `mobile/test/history_tool_cards_test.dart` — "round-trips reconstructed tool card arguments through the history cache"; `mobile/test/history_cache_test.dart` — "tool part arguments round-trip through the cache codec"; `mobile/test/history_tool_cards_test.dart` — "cached open then server truth keeps one tool card per call"; `mobile/test/history_tool_cards_test.dart` — "reconcile after a cut turn keeps one tool card per call"; `mobile/test/history_tool_cards_demo_test.dart` — "AC-7 — arguments survive the history cache and reconcile keeps one card per call" | N-5 |
| AC-8 | `tests/unit/test_mobile_history_tool_cards_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-8]`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_invariant_n6_missing_tool_fields_are_lenient`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_docs_state_reopened_history_reconstructs_tool_cards`, `tests/unit/test_mobile_history_tool_cards_contract.py::test_no_new_dependency_route_or_migration` | `mobile/test/history_tool_cards_demo_test.dart` — "AC-8 — docs state the reconstruction and the route plus contract suites exist"; `mobile/test/design_system_test.dart` — "no widget file carries a raw construction number" | N-6 |

## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-29, owner in chat — "ok fammelo firmare" | sha256:213bb957e744e4c31f942631e847d9d088285d7f03f148cae389d999a2f17320 | sig:4Fr/8jGyiE6UCshDUXBoF3aqy+yjWFthscXOLTyY4jlq7CXx1dKx/VNqmLhXVmJi9hwkmIanLqazT5bz/LysCw== |
## Delivery

- #279 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/284 · Model: docs/models/mobile-history-tool-cards.md · Mutation: mobile-history-tool-cards-mutation
