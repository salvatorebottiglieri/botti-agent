---
feature: mobile-history-tool-cards
area: mobile
entities: [ToolPart, ChatMessage, ToolCall, MessageResponse]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/279
---

# Model: mobile-history-tool-cards

Reopened mobile sessions rebuild their tool cards from stored assistant `tool_calls` rows and
matching `tool_result` rows instead of rendering tool output as plain text bubbles. The feature
is #279; this model is the as-built snapshot of the design model in
[`docs/specs/mobile-history-tool-cards.md`](../specs/mobile-history-tool-cards.md) § `## Model`.
Spec: [`docs/specs/mobile-history-tool-cards.md`](../specs/mobile-history-tool-cards.md); design:
[`docs/design/mobile-history-tool-cards.md`](../design/mobile-history-tool-cards.md); decisions:
[ADR-0032](../adr/0032-flutter-mobile-client.md) (amended for this read field by ADR-0036).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `ToolPart` (app) | yes — a reconstructed call card is unresolved while the turn is built and resolves in place to success or failure when its matching `tool_result` is read; live and history cards share the state | required, see [ToolPart](#toolpart) |
| `ChatMessage` | no — an immutable row parsed from `GET /sessions/{id}` | — |
| `ToolCall` | no — the immutable `{id, name, arguments}` stored on an assistant row | — |
| `MessageResponse` (server) | no — one existing read schema gains the nullable `tool_call_id` already stored on `Message` | — |
| `Turn` (app) | no — history reconstruction emits `TurnStatus.complete` turns; the stream status machine is unchanged | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `GET /sessions/{id}` | route | `src.cortex.api.routes.sessions.get_session` | `src/cortex/api/routes/sessions.py:92` |
| `POST /sessions/{id}/messages` | route | `src.cortex.api.routes.sessions.create_message` | `src/cortex/api/routes/sessions.py:136` |
| `MessageResponse` | entity | `src.cortex.api.schemas.MessageResponse` | `src/cortex/api/schemas.py:105` |
| `Message` | entity | `src.cortex.sessions.models.Message` | `src/cortex/sessions/models.py:27` |
| `AgentLoop._persist_round` | symbol | `src.cortex.agentic.loop.AgentLoop._persist_round` | `src/cortex/agentic/loop.py:540` |
| `ToolCall` | external | `mobile/lib/src/api/models.dart` | `mobile/lib/src/api/models.dart:159` |
| `ChatMessage` | external | `mobile/lib/src/api/models.dart` | `mobile/lib/src/api/models.dart:180` |
| `SessionConversation` | external | `mobile/lib/src/api/models.dart` | `mobile/lib/src/api/models.dart:220` |
| `ThinkText` | external | `mobile/lib/src/api/think.dart` | `mobile/lib/src/api/think.dart:36` |
| `ToolPart` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:63` |
| `ChatState.fromConversation` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:400` |
| `ChatController` | external | `mobile/lib/src/state/chat_controller.dart` | `mobile/lib/src/state/chat_controller.dart:32` |
| `CachedTurn` | external | `mobile/lib/src/state/history_cache.dart` | `mobile/lib/src/state/history_cache.dart:30` |
| `ToolCard` | external | `mobile/lib/src/ui/chat/parts.dart` | `mobile/lib/src/ui/chat/parts.dart:74` |

The Dart rows carry kind `external` on purpose: the vendored model checkers read the **Python**
facts adapter (`guards/model_facts_python.py`), and the repository keeps no
`docs/models/facts.json`. `Code` names the real file so `guards/check_model.py --gate` verifies
it exists, and `Source` is the usual `path:line` of the entry point; `guards/system_map.py`
therefore lists this feature with the server modules it touches and no Dart module, which is
the truth — the Flutter client is not a module of the server's import graph.

## Flow

```mermaid
flowchart LR
  Phone[ChatController.openSession / _reconcileFromServer] -->|"GET /sessions/{id}"| API["GET /sessions/{id}"]
  Phone -.->|"POST /sessions/{id}/messages response shares the shape"| Post["POST /sessions/{id}/messages"]
  Loop[AgentLoop._persist_round] -->|"stores assistant tool_calls and tool_result rows"| Msg[Message]
  API -->|"projects the stored row"| Resp[MessageResponse: role, content, tool_calls, tool_call_id]
  Post --> Resp
  Resp -->|"messages in stored order"| Conv[SessionConversation.fromJson]
  Conv -->|"lenient decode"| CM[ChatMessage: role, content, toolCalls, toolCallId]
  CM --> Call[ToolCall: id, name, arguments]
  CM --> From[ChatState.fromConversation]
  From -->|"user row starts one Turn"| Turn[Turn for this user message]
  From -.->|"assistant tool_calls row"| Cards[ToolPart per call: name, call id, arguments]
  Cards -->|"tool_result matched by tool_call_id"| Resolved[ToolPart resolved: success + output, or failed + error]
  From -->|"assistant text row split by ThinkText"| Text[TextPart final answer + reasoning]
  From -.->|"tool_result row"| Drop[never a plain text bubble]
  Resolved --> Turn
  Text --> Turn
  Turn --> Reopen[Reopened conversation with tool cards]
  Turn --> Reconcile[Reconcile after resume, same structure]
  Turn --> Cache[CachedTurn in the history cache]
  Turn --> UI[ToolCard renders the card and expands arguments]
```

## Sequence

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
  participant Card as ToolCard
  participant Cache as HistoryCache (CachedTurn)

  Chat->>API: openSession(id) / _reconcileFromServer
  API->>Repo: policy.get_conversation(id, limit)
  Repo-->>API: Message[] in stored order (tool_calls, tool_call_id)
  API-->>Chat: MessageResponse[] with tool_call_id and tool_calls
  Chat->>Conv: SessionConversation.fromJson
  Conv->>Msg: ChatMessage.fromJson (toolCalls, toolCallId, lenient)
  Msg->>Msg: ToolCall.fromJson (id, name, arguments)
  Chat->>From: fromConversation
  From->>From: group per user row; assistant tool_calls become ToolPart in order
  From->>From: tool_result resolves by tool_call_id (legacy id-less pairs in order); ThinkText splits the answer
  From-->>Chat: ChatState.turns (complete)
  Chat->>Cache: save TurnParts (ToolPart.arguments round-trips)
  Chat-->>UI: TurnView renders ToolPart cards, then the answer TextPart
  UI->>Card: ToolCard name, outcome, expandable arguments and output
```

The same reconstruction serves the cached-first open (`openSession`) and the server-truth
reconcile (`_reconcileFromServer`); a cached turn holds the same `ToolPart` fields, including the
serialized `arguments`, so the saved-banner swap does not change the card list or duplicate it.

## State machines

### ToolPart

```mermaid
stateDiagram-v2
  %% ToolPart
  [*] --> Running : assistant tool_calls entry read (unresolved during the build)
  Running --> Succeeded : matching tool_result content without the Error: prefix
  Running --> Failed : matching tool_result content starts with Error: 
  Succeeded --> [*]
  Failed --> [*]
```

A call with no stored result stays in `Running` (unresolved) in the reconstructed turn: the app
does not invent an outcome for a missing result. In the live stream the same transitions happen
on `tool_start` → `tool_done`; history reconstructs the terminal state from the stored pair.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | Reopened history rendering, `ToolPart`, `ToolCall` | ~ | #279 reconstructs reopened history as `ToolPart` cards built from stored assistant `tool_calls` and matching `tool_result` rows, with `ToolCall` carrying id/name/arguments and `ToolPart` the resolved outcome, so a reopened session renders the same turn shape as the stream; owner decision 2026-12-29: "on reopened sessions, tool cards must be reconstructed from stored history. Server conversation messages must expose what the client needs (`tool_call_id` and tool-call fields); Android `ChatState.fromConversation` must rebuild the turns grouped per user turn, creating ToolPart cards (tool name, call id, arguments/outcome, success/error) from assistant `tool_calls` and matching them to `tool_result` messages by `tool_call_id`, then the final answer text/reasoning — no tool_result as plain text assistant bubbles, no duplicates/empty bubbles. Update docs/specs/mobile-app.md current truth and tests." | https://github.com/salvatorebottiglieri/botti-agent/issues/279 |

Beyond that row, there is no semantic delta from the `## Model` of
`docs/specs/mobile-history-tool-cards.md`: the lifecycle inventory, elements, flow, sequence and
`ToolPart` state machine match the specified model. The as-built differences are mechanical: the
model lives in this file, the Dart elements are marked `external` for the Python-only facts
checker, and the server element lines name the implemented route/schema entries.

## Notes

- **Server change is additive and already stored.** `MessageResponse` gains the nullable
  `tool_call_id` field already present on `Message` since migration 006; `get_session` projects
  `m.tool_call_id` and `create_message` maps `msg.tool_call_id`; `tool_calls` was already exposed.
  No new route, column, migration or loop storage write.
- **One reconstruction path.** `ChatState.fromConversation` is called by both `openSession` and
  `_reconcileFromServer`, grouping rows per user turn, creating one `ToolPart` per call and
  resolving it by `tool_call_id` (legacy rows pair in order), dropping orphan results and leaving
  an unmatched call unresolved.
- **Outcome convention is storage, not invented wire state.** A stored `tool_result` starting
  with the loop's literal `Error: ` prefix resolves as `success: false` with the text after the
  prefix as `error`; otherwise it resolves as `success: true` with the content as `output`. No
  success flag is stored, so an output that itself begins with `Error: ` is indistinguishable
  from a failure (recorded limitation).
- **Answer and reasoning stay apart.** The final assistant text is split by `ThinkText` into the
  turn's `reasoning` and its answer `TextPart` on the same turn; `answerMarkdown` and read-aloud
  only read `TextPart`s, never tool output or errors.
- **Dart-only checks.** Behaviour is pinned by `mobile/test/history_tool_cards_test.dart`,
  `mobile/test/api_client_test.dart`, `mobile/test/history_cache_test.dart`,
  `mobile/test/history_tool_cards_demo_test.dart`, the Python route tests in
  `tests/unit/api/test_sessions_routes.py` and the traceability contract in
  `tests/unit/test_mobile_history_tool_cards_contract.py`.
