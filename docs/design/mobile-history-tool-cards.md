# Program design — tool cards in a reopened mobile session

> Not a source of truth: the behaviour is specified by issue #279 and
> `docs/specs/mobile-history-tool-cards.md` (D1–D11, System Architecture, System invariants,
> Model). This file owns only the shapes for the change — call stacks, signatures, exits and the
> frontier — and expires when the implementation lands.

Feature: `mobile-history-tool-cards` · Tracker: #279 · Branch:
`feat-279-mobile-history-tool-cards` · Ticket: #279.

## Why

A stored tool round is persisted as an `assistant` row (`content=""`, `tool_calls:[{id,name,
arguments}]`) followed by `tool_result` rows (`content` = output or `Error: <error>`,
`tool_call_id` = call id) and the final `assistant` answer. The Android client loses that
structure on reopen: `MessageResponse` drops the already-stored `tool_call_id`, `ChatMessage`
parses neither field, and `ChatState.fromConversation` turns every non-user message with content
into its own assistant `Turn`, so tool outputs render as plain text bubbles and no `ToolCard` is
built. One vertical ticket (#279) fixes the read projection and the client reconstruction with
its tests, docs and model.

## Premises

All premises are measured in the spec (`docs/specs/mobile-history-tool-cards.md` P1–P17):

- **Premise**: `MessageResponse` lacks `tool_call_id` while `Message` and Postgres already carry
  it; `tool_calls` is already on the response schema and repository selects `tool_call_id`.
  - verdict: confirmed — spec P1, P2, P7, P10.
- **Premise**: `ChatState.fromConversation` ignores `tool_calls` and makes a separate assistant
  `Turn` per non-empty non-user message (including each `tool_result`).
  - verdict: confirmed — spec P4, P5.
- **Premise**: `fromConversation` is the only history path, called by `openSession` and
  `_reconcileFromServer`; the history cache serializes `ToolPart` fields explicitly.
  - verdict: confirmed — spec P12, P13.
- **Premise**: the loop stores failures as the literal `Error: ` prefix and no success flag;
  the loop storage shape is out of scope by #279.
  - verdict: confirmed — spec P3, P14, D6.
- **Premise**: `ToolPart` has no `arguments`, and `ToolCard` renders name/outcome/duration/
  expandable output from `ToolPart`; the live SSE carries no arguments.
  - verdict: confirmed — spec P6, D7.
- **Premise**: the route tests do not pin `tool_call_id` or populated `tool_calls`; no mobile test
  covers a stored `tool_result` row.
  - verdict: confirmed — spec P8, P15.

## Shape

- **Server: one additive read field.** `MessageResponse` gains `tool_call_id: str | None = None`.
  `get_session` maps `m.tool_call_id` and `create_message` maps `msg.tool_call_id`; no route,
  query, migration or loop write changes and `MessageCreate` stays unchanged (D1).
- **Dart models: lenient.** `ToolCall{id, name, arguments}` and `ChatMessage.toolCalls`/`toolCallId`
  parse missing/malformed fields with defaults and never throw; `arguments` is a decoded
  `Map<String, Object?>` (a JSON-object string is decoded; other shapes become `{}`) (D2).
- **History reconstruction: one Turn per user message.** `ChatState.fromConversation` walks the
  messages once: a user row starts a turn; following non-user rows attach to it. An assistant row
  with `tool_calls` appends one `ToolPart` per call in order (id
  `history-<message.id>-tool-<call-id-or-index>`, `startedAt` from `created_at` or epoch); a
  `tool_result` resolves the matching card by `tool_call_id` (or the next unresolved card when the
  legacy id is null) into `success: true`+output or, when content starts with `Error: `,
  `success: false`+error after the prefix; an orphan result is dropped; an unmatched call stays
  unresolved; a `tool_result` never creates a `TextPart`. Assistant text is split by
  `ThinkText.split`, reasoning appended to the turn, answer appended to the last `TextPart` when
  it is the previous part else a new `TextPart` (D4–D6).
- **Card and cache: arguments preserved.** `ToolPart` gains optional `Map<String, Object?>?
  arguments`, kept by `resolvedWith`, serialized/read by `HistoryCache` under `'arguments'`, and
  rendered as a compact mono block in the existing expanded `ToolCard` above output when non-empty
  (D7).
- **Reconcile: no duplicates.** Both `openSession` and `_reconcileFromServer` call
  `fromConversation`; `_mergeReconciledTurns` keeps only local ask/consent cards, server truth
  supplies the tool cards (D8).
- **Docs and evidence.** `docs/specs/mobile-app.md` updated; `docs/models/mobile-history-tool-cards.md`
  as-built; Python route test + contract test + lib demo for traceability (D10).

## Call stack

Server (Python):

```diff
src/cortex/api/schemas.py
  class MessageResponse(BaseModel):
      id: UUID
      role: str
      content: str
      tool_calls: list[dict[str, Any]] | None = None
+     tool_call_id: str | None = None
      created_at: datetime

src/cortex/api/routes/sessions.py
  get_session(...)
      messages=[
          MessageResponse(
              id=m.id, role=m.role, content=m.content,
              tool_calls=m.tool_calls,
+             tool_call_id=m.tool_call_id,
              created_at=m.created_at,
          )
          for m in result.messages
      ]

  create_message(...)
      return MessageResponse(
          id=msg.id, role=msg.role, content=msg.content,
          tool_calls=msg.tool_calls,
+         tool_call_id=msg.tool_call_id,
          created_at=msg.created_at,
      )
```

Client (Dart):

```diff
mobile/lib/src/api/models.dart
+ class ToolCall { id; name; arguments; factory ToolCall.fromJson }
  class ChatMessage:
+     this.toolCalls = const <ToolCall>[],
+     this.toolCallId,
      factory ChatMessage.fromJson:
+         toolCalls: _parseToolCalls(json['tool_calls']),
+         toolCallId: _strOrNull(json['tool_call_id']),

mobile/lib/src/state/chat_state.dart
  final class ToolPart:
+     this.arguments,
      final Map<String, Object?>? arguments;
      resolvedWith(...) -> preserves arguments

  ChatState.fromConversation(conversation)
~     group stored rows per user turn; build ToolPart per call; resolve by tool_call_id;
      append final TextPart/reasoning; never emit a tool_result TextPart or empty turn

mobile/lib/src/state/history_cache.dart
~     ToolPart toJson/fromJson: add 'arguments'

mobile/lib/src/ui/chat/parts.dart
  ToolCard.build
~     when expanded and arguments non-empty: compact mono Arguments block above output
```

## Signatures

Python (existing functions, body-only changes):

```python
async def get_session(
    session_id: UUID,
    key: str = Depends(get_api_key),
    session_repo: SessionRepository = Depends(get_session_repository),
    limit: int = 50,
) -> SessionWithMessages: ...

async def create_message(
    session_id: UUID,
    message: MessageCreate,
    key: str = Depends(get_api_key),
    session_repo: SessionRepository = Depends(get_session_repository),
) -> MessageResponse: ...
```

Dart:

```dart
class ToolCall {
  const ToolCall({required this.id, required this.name, this.arguments = const <String, Object?>{}});
  final String id;
  final String name;
  final Map<String, Object?> arguments;
  factory ToolCall.fromJson(Map<String, dynamic> json);
}

class ChatMessage {
  const ChatMessage({required this.id, required this.role, required this.content,
    this.toolCalls = const <ToolCall>[], this.toolCallId, this.createdAt});
  final List<ToolCall> toolCalls;
  final String? toolCallId;
  factory ChatMessage.fromJson(Map<String, dynamic> json);
}

final class ToolPart extends TurnPart {
  const ToolPart({required super.id, required this.toolName, required this.toolCallId,
    required this.startedAt, this.durationMs, this.success, this.output, this.error,
    this.arguments});
  final Map<String, Object?>? arguments;
  ToolPart resolvedWith({required bool success, String? output, String? error,
    double? executionTimeMs, required double fallbackDurationMs});
}

static ChatState fromConversation(SessionConversation conversation, {String? currentSessionId});
```

## Contracts and exits (the implementer's test list)

`guards/check_design.py` indexes Python defs only; the Dart contracts and exits are declared here
and in the ticket, and the Python route contract is pinned by AST-resolvable tests.

| Site → call | returns (handled at) | absent (handled at) | raises (handled at) | effect |
|---|---|---|---|---|
| `GET /sessions/{id}` → `MessageResponse` | 200 session + messages, each carrying stored `tool_call_id` and `tool_calls` (route test) | `m.tool_call_id is None` serializes as `null` (field default; test asserts user/assistant null) | 401/404/422 caught by FastAPI dependencies/handler (existing behaviour, route test) | none |
| `POST /sessions/{id}/messages` → `MessageResponse` | 200 MessageResponse with mapped `msg.tool_call_id` (route test) | null field when the stored message has no call id (existing test updated) | 401/404/409/422 handled by existing route checks | persists a message (unchanged) |
| `ChatMessage.fromJson` | `ChatMessage` with `toolCalls` + `toolCallId` parsed (model test) | missing/null `tool_calls`/`tool_call_id` → empty list / null; malformed entries skipped (model test) | never — all reads use type checks/defaults (model test) | none (pure) |
| `ToolCall.fromJson` | `ToolCall` with string id/name and map arguments (model test) | non-map entry skipped by `_toolCalls` in the `ChatMessage` parser; missing id/name default `''`; non-map arguments fall back to `{}` or decode JSON object (model test) | never — lenient decode (model test) | none (pure) |
| `ChatState.fromConversation` | one complete `Turn` per user message with ToolParts in order, final TextPart + reasoning (history tests) | empty assistant row ignored; orphan tool_result dropped; unmatched call left unresolved; no empty turn (history tests) | never — pure over parsed model (history tests) | none (pure) |
| `ToolCard.build` | renders name, outcome, duration, expandable output, and Arguments block when present (widget test) | no arguments → no Arguments block; no output → no output block (widget test) | never — widget over parsed part | expand toggle state |
| `HistoryCache` codec | `ToolPart.arguments` round-trips through JSON (cache test) | absent arguments → null (cache test) | malformed cache payload → entry discarded (existing cache tests) | writes/reads `cortex.cache.*` (unchanged) |

## Decision — expose the stored `tool_call_id` on the existing session read shape and rebuild history tool cards on the client

- **Choice**: add the nullable `tool_call_id` field to `MessageResponse` and map it from the
  already-stored `Message` in `GET /sessions/{id}` (and `POST /sessions/{id}/messages`); keep
  `tool_calls` exposed; on Android, parse both leniently and have `ChatState.fromConversation`
  group stored messages per user turn, create `ToolPart` cards matched by `tool_call_id` (legacy
  in-order fallback), infer success/output vs failure/error from the stored `Error: ` prefix, and
  keep the final answer and reasoning on the same turn. No new endpoint, no migration and no
  change to how the loop stores messages.
- **Alternatives rejected**: order-only pairing without `tool_call_id` — ambiguous for partial
  rounds and parallel calls, and the field is already stored; a new `/history` endpoint or new SSE
  fields — a bigger wire contract for a missing projection; adding a stored success flag or
  changing the loop storage format — out of #279's scope and a migration; leaving historical
  cards unresolved — hides outcomes and looks like live running tools.
- **Consequences**: ADR-0032's "adds no field" is amended for this read field and recorded in
  ADR-0036; an older server without the field still works via lenient parsing and in-order
  pairing; a successful output beginning with `Error: ` is indistinguishable from a failure
  because no success flag is stored (documented limitation); `docs/specs/mobile-app.md` gains the
  new current truth in the implementing slice.
- **Owner sign-off**: 2026-12-29, owner in chat — "on reopened sessions, tool cards must be
  reconstructed from stored history. Server conversation messages must expose what the client
  needs (`tool_call_id` and tool-call fields); Android `ChatState.fromConversation` must rebuild
  the turns grouped per user turn, creating ToolPart cards (tool name, call id,
  arguments/outcome, success/error) from assistant `tool_calls` and matching them to
  `tool_result` messages by `tool_call_id`, then the final answer text/reasoning — no tool_result
  as plain text assistant bubbles, no duplicates/empty bubbles. Update docs/specs/mobile-app.md
  current truth and tests."

## External fixtures

None. No external system's response or file is captured: the route test uses the repository's
in-memory fake repository (the existing pattern in `tests/unit/api/test_sessions_routes.py`), and
the Dart tests use the repository's own `FakeCortexApi` and in-memory history cache. No external
fixture exists, so no provenance row is owed.

## Tests (the exits above are the list)

- Server: `tests/unit/api/test_sessions_routes.py` — GET exposes `tool_call_id` and preserves
  `tool_calls` fields (`test_get_session_exposes_tool_call_id_and_tool_calls`), create response
  maps it, existing message test updated.
- Dart model: `mobile/test/api_client_test.dart` — `ChatMessage.fromJson` parses `tool_calls` /
  `tool_call_id`, lenient missing/malformed fields and JSON-string arguments.
- Dart history: `mobile/test/history_tool_cards_test.dart` — grouping per user turn, multiple
  calls/results in order, success/output vs `Error: ` failure/error, arguments, legacy id-less
  pairing, orphan drop, unmatched unresolved, multi-turn, consecutive text, ThinkText reasoning,
  `answerMarkdown` excludes tool output, cache round-trip and reconcile no duplicate.
- Widget: reopened session renders `ToolCard`s with name/outcome/success mark, expanding shows
  arguments and output, no plain tool-result bubble, 320 dp / text scale 2.0 no overflow,
  read-aloud speaks only the answer.
- Cross-language and demo: `tests/unit/test_mobile_history_tool_cards_contract.py` and
  `tests/app/demo/mobile-history-tool-cards.py` + `mobile/test/history_tool_cards_demo_test.dart`.

```json design
{
  "feature": "mobile-history-tool-cards",
  "call_stack": {
    "name": "ChatController.openSession / _reconcileFromServer -> ChatState.fromConversation -> TurnView",
    "children": [
      {"name": "HttpCortexApi.getSession", "note": "GET sessions/{id}?limit=50", "children": []},
      {"name": "SessionConversation.fromJson", "note": "messages: ChatMessage.fromJson (toolCalls, toolCallId)", "children": []},
      {"name": "ChatState.fromConversation", "note": "group per user turn; ToolPart per call; match by tool_call_id; final TextPart + reasoning", "children": []},
      {"name": "HistoryCache.save", "note": "ToolPart.arguments json field", "children": []},
      {"name": "TurnView / ToolCard", "note": "existing tool card, expanded Arguments block", "children": []}
    ]
  },
  "file_tree": [
    {"kind": "mod", "path": "src/cortex/api/schemas.py", "note": "MessageResponse.tool_call_id"},
    {"kind": "mod", "path": "src/cortex/api/routes/sessions.py", "note": "map tool_call_id in get_session and create_message"},
    {"kind": "mod", "path": "tests/unit/api/test_sessions_routes.py", "note": "route tests for tool_call_id and tool_calls"},
    {"kind": "mod", "path": "mobile/lib/src/api/models.dart", "note": "ToolCall, ChatMessage.toolCalls/toolCallId"},
    {"kind": "mod", "path": "mobile/lib/src/state/chat_state.dart", "note": "ToolPart.arguments, fromConversation reconstruction"},
    {"kind": "mod", "path": "mobile/lib/src/state/history_cache.dart", "note": "ToolPart arguments codec"},
    {"kind": "mod", "path": "mobile/lib/src/ui/chat/parts.dart", "note": "ToolCard arguments block"},
    {"kind": "mod", "path": "mobile/test/api_client_test.dart", "note": "lenient ChatMessage/ToolCall parsing tests"},
    {"kind": "add", "path": "mobile/test/history_tool_cards_test.dart", "note": "reconstruction and widget tests"},
    {"kind": "mod", "path": "mobile/test/history_cache_test.dart", "note": "ToolPart.arguments round-trip"},
    {"kind": "add", "path": "mobile/test/history_tool_cards_demo_test.dart", "note": "lib-surface demo"},
    {"kind": "add", "path": "tests/app/demo/mobile-history-tool-cards.py", "note": "lib-surface demo script"},
    {"kind": "add", "path": "tests/unit/test_mobile_history_tool_cards_contract.py", "note": "traceability and invariant pins"},
    {"kind": "mod", "path": "docs/specs/mobile-app.md", "note": "current truth and test table"},
    {"kind": "add", "path": "docs/models/mobile-history-tool-cards.md", "note": "as-built model (phase 6)"}
  ],
  "signatures": [
    {
      "module": "src/cortex/api/routes/sessions.py",
      "language": "python",
      "code": "async def get_session(session_id: UUID, key: str = ..., session_repo: SessionRepository = ..., limit: int = 50) -> SessionWithMessages:\n    ...\n\nasync def create_message(session_id: UUID, message: MessageCreate, key: str = ..., session_repo: SessionRepository = ...) -> MessageResponse:\n    ..."
    },
    {
      "module": "mobile/lib/src/api/models.dart",
      "language": "dart",
      "code": "class ToolCall {\n  const ToolCall({required this.id, required this.name, this.arguments = const <String, Object?>{}});\n  final String id;\n  final String name;\n  final Map<String, Object?> arguments;\n  factory ToolCall.fromJson(Map<String, dynamic> json);\n}\n\nclass ChatMessage {\n  const ChatMessage({required this.id, required this.role, required this.content, this.toolCalls = const <ToolCall>[], this.toolCallId, this.createdAt});\n  final List<ToolCall> toolCalls;\n  final String? toolCallId;\n  factory ChatMessage.fromJson(Map<String, dynamic> json);\n}"
    },
    {
      "module": "mobile/lib/src/state/chat_state.dart",
      "language": "dart",
      "code": "final class ToolPart extends TurnPart {\n  const ToolPart({required super.id, required this.toolName, required this.toolCallId, required this.startedAt, this.durationMs, this.success, this.output, this.error, this.arguments});\n  final Map<String, Object?>? arguments;\n  ToolPart resolvedWith({required bool success, String? output, String? error, double? executionTimeMs, required double fallbackDurationMs});\n}\n\nclass ChatState {\n  static ChatState fromConversation(SessionConversation conversation, {String? currentSessionId});\n}"
    }
  ],
  "data_flow": {
    "nodes": [],
    "edges": [],
    "contracts": []
  }
}
```
