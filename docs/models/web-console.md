---
feature: web-console
area: api
entities: [ConsoleSession, Turn, ConsentCard, DebugInspection]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/290
---

# Model: web-console

The as-built model of the desktop-first Cortex web console delivered through #291–#294: a
Vite + TypeScript + React SPA served by the existing FastAPI app at `/console` over the
sessionless conversation and read-only debug APIs, with a browser token gate, one continuous
conversation, streaming turn parts, exact-label consent cards, reconnect/resume, safe markdown,
a read-only debug panel and a reserved disabled voice slot. Spec:
[`docs/specs/web-console.md`](../specs/web-console.md); design:
[`docs/design/web-console.md`](../design/web-console.md); decision:
[ADR-0037](../adr/0037-web-console.md). The sessionless server lifecycles (`Conversation`,
`Thread`, `Run`, `DebugEvent`, `PendingConsent`) are unchanged and owned by
[`sessionless-conversation.md`](sessionless-conversation.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `ConsoleSession` (browser: token gate → validating → authenticated, 401 back to the gate) | yes — starts unpaired, authenticates, can be cleared or rejected | required, see [ConsoleSession](#consolesession) |
| `Turn` (client view of one streamed chat turn) | yes — idle → streaming/resuming → complete or error, with consent/ask_user halts | required, see [Turn](#turn) |
| `ConsentCard` (client view of one consent request) | yes — pending → answered, or closed when a pending consent expires | required, see [ConsentCard](#consentcard) |
| `DebugInspection` (thread list → thread detail → run timeline → live tail) | yes — selection, filters and polling change over time | required, see [DebugInspection](#debuginspection) |
| `VoiceEntryPoint` | no — static disabled control with a reserved seam | — |
| `Conversation`, `Thread`, `Run`, `DebugEvent`, `PendingConsent` (server) | no — existing lifecycles unchanged by this feature | owned by `docs/specs/sessionless-conversation.md` |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| CreateApiApp | symbol | src.cortex.api.main.create_api_app | `src/cortex/api/main.py:66` |
| MountConsole | symbol | src.cortex.api.static_console.mount_console | `src/cortex/api/static_console.py:129` |
| ConsoleStaticFiles | symbol | src.cortex.api.static_console.ConsoleStaticFiles | `src/cortex/api/static_console.py:84` |
| ConsoleGetResponse | symbol | src.cortex.api.static_console.ConsoleStaticFiles.get_response | `src/cortex/api/static_console.py:87` |
| ConsoleAssetPath | symbol | src.cortex.api.static_console.console_asset_path | `src/cortex/api/static_console.py:49` |
| ReadConversation | route | src.cortex.api.routes.conversation.read_conversation | `src/cortex/api/routes/conversation.py:41` |
| ReadPendingConsent | route | src.cortex.api.routes.conversation.read_conversation_pending_consent | `src/cortex/api/routes/conversation.py:204` |
| ChatStream | route | src.cortex.api.routes.chat.chat_stream | `src/cortex/api/routes/chat.py:190` |
| ChatStreamResume | route | src.cortex.api.routes.chat.chat_stream_resume | `src/cortex/api/routes/chat.py:301` |
| ListDebugThreads | route | src.cortex.api.routes.debug.list_debug_threads | `src/cortex/api/routes/debug.py:188` |
| GetDebugThread | route | src.cortex.api.routes.debug.get_debug_thread | `src/cortex/api/routes/debug.py:230` |
| GetDebugRun | route | src.cortex.api.routes.debug.get_debug_run | `src/cortex/api/routes/debug.py:291` |
| GetDebugRunEvents | route | src.cortex.api.routes.debug.get_debug_run_events | `src/cortex/api/routes/debug.py:325` |
| DebugEventType | entity | src.cortex.observability.models.DebugEventType | `src/cortex/observability/models.py:38` |
| ConsentOptions | external | src/cortex/shared/access.py | `src/cortex/shared/access.py:209` |
| TokensDart | external | mobile/lib/design/tokens.dart | `mobile/lib/design/tokens.dart` |
| TokenGate | external | web/src/views/TokenGate.tsx | `web/src/views/TokenGate.tsx` |
| Shell | external | web/src/views/Shell.tsx | `web/src/views/Shell.tsx` |
| ConversationView | external | web/src/views/ConversationView.tsx | `web/src/views/ConversationView.tsx` |
| TurnView | external | web/src/views/TurnView.tsx | `web/src/views/TurnView.tsx` |
| ToolCard | external | web/src/views/ToolCard.tsx | `web/src/views/ToolCard.tsx` |
| ConsentCard | external | web/src/views/ConsentCard.tsx | `web/src/views/ConsentCard.tsx` |
| AskUserCard | external | web/src/views/AskUserCard.tsx | `web/src/views/AskUserCard.tsx` |
| ErrorPart | external | web/src/views/ErrorPart.tsx | `web/src/views/ErrorPart.tsx` |
| MarkdownText | external | web/src/views/MarkdownText.tsx | `web/src/views/MarkdownText.tsx` |
| DebugPanel | external | web/src/views/DebugPanel.tsx | `web/src/views/DebugPanel.tsx` |
| DebugThreadsList | external | web/src/views/DebugThreadsList.tsx | `web/src/views/DebugThreadsList.tsx` |
| DebugThreadDetail | external | web/src/views/DebugThreadDetail.tsx | `web/src/views/DebugThreadDetail.tsx` |
| DebugRunDetail | external | web/src/views/DebugRunDetail.tsx | `web/src/views/DebugRunDetail.tsx` |
| EventTimeline | external | web/src/views/EventTimeline.tsx | `web/src/views/EventTimeline.tsx` |
| PayloadViewer | external | web/src/views/PayloadViewer.tsx | `web/src/views/PayloadViewer.tsx` |
| VoiceSlot | external | web/src/views/VoiceSlot.tsx | `web/src/views/VoiceSlot.tsx` |
| VoicePlaceholder | external | web/src/views/VoicePlaceholder.tsx | `web/src/views/VoicePlaceholder.tsx` |
| WebClient | external | web/src/api/client.ts | `web/src/api/client.ts` |
| SseReader | external | web/src/api/sse.ts | `web/src/api/sse.ts` |
| TurnState | external | web/src/state/turn.ts | `web/src/state/turn.ts` |
| TokensCss | external | web/src/design/tokens.css | `web/src/design/tokens.css` |
| Routes | external | web/src/lib/routes.ts | `web/src/lib/routes.ts` |
| ConsoleBundle | external | src/cortex/api/static/console/index.html | `src/cortex/api/static/console/index.html` |
| DemoServer | external | tests/app/demo/web-console-server.py | `tests/app/demo/web-console-server.py` |
| DemoScript | external | tests/app/demo/web-console.mjs | `tests/app/demo/web-console.mjs` |
| ContractTests | external | tests/unit/api/test_web_console_contract.py | `tests/unit/api/test_web_console_contract.py` |
| CiWorkflow | external | .github/workflows/ci.yml | `.github/workflows/ci.yml` |
| Adr0037 | external | docs/adr/0037-web-console.md | `docs/adr/0037-web-console.md` |
| ArchitectureDoc | external | docs/specs/architecture.md | `docs/specs/architecture.md` |
| ContextDoc | external | CONTEXT.md | `CONTEXT.md` |

## Flow

Serving, the single conversation, the read-only debug panel and the delivery checks:

```mermaid
flowchart LR
  subgraph Serve["Static serving (api)"]
    CreateApiApp --> MountConsole
    MountConsole --> ConsoleStaticFiles
    ConsoleStaticFiles --> ConsoleGetResponse
    ConsoleGetResponse --> ConsoleAssetPath
    ConsoleGetResponse --> ConsoleBundle
  end

  subgraph Client["web/ SPA (HTTP only)"]
    TokenGate --> Shell
    Shell --> ConversationView
    Shell --> VoiceSlot
    Shell --> Routes
    Routes --> VoicePlaceholder
    ConversationView --> TurnView
    TurnView --> ToolCard
    TurnView --> ConsentCard
    TurnView --> AskUserCard
    TurnView --> ErrorPart
    TurnView --> MarkdownText
    ConversationView --> WebClient
    WebClient --> SseReader
    WebClient --> TurnState
    ConversationView --> TurnState
    Shell --> WebClient
    Shell --> DebugPanel
    DebugPanel --> DebugThreadsList
    DebugPanel --> DebugThreadDetail
    DebugPanel --> DebugRunDetail
    DebugRunDetail --> EventTimeline
    EventTimeline --> PayloadViewer
    DebugRunDetail --> PayloadViewer
    TokensDart --> TokensCss
    TokensCss --> Shell
    ConsentOptions --> ConsentCard
    ConsentOptions --> TurnState
  end

  subgraph API["Existing HTTP API (unchanged)"]
    WebClient -->|GET /conversation| ReadConversation
    WebClient -->|GET /conversation/pending-consent| ReadPendingConsent
    WebClient -->|POST /chat/stream no session_id| ChatStream
    WebClient -->|GET /chat/stream/resume turn_id+after| ChatStreamResume
    WebClient -->|GET /debug/threads| ListDebugThreads
    WebClient -->|GET /debug/threads/id| GetDebugThread
    WebClient -->|GET /debug/runs/id| GetDebugRun
    WebClient -->|GET /debug/runs/id/events| GetDebugRunEvents
    GetDebugRunEvents --> DebugEventType
  end

  subgraph Delivery["Delivery evidence"]
    DemoServer --> CreateApiApp
    DemoScript --> DemoServer
    DemoScript --> CiWorkflow
    ContractTests --> ConsoleBundle
    ContractTests --> TokensDart
    ContractTests --> ConsentOptions
    Adr0037 --> ArchitectureDoc
    Adr0037 --> ContextDoc
  end
```

## Sequence

Authenticated turn, consent, transport cut with resume, and debug inspection:

```mermaid
sequenceDiagram
  autonumber
  participant U as Owner (browser)
  participant TG as TokenGate
  participant Shell as Shell / ConversationView
  participant C as WebClient
  participant API as FastAPI
  participant D as DebugPanel
  participant R as ChatStreamResume

  U->>API: GET /console
  API-->>Shell: index.html + pinned CSP (no data, no token)
  U->>TG: enter bearer token
  TG->>C: writeToken cortex.console.token
  C->>API: GET /conversation (Authorization: Bearer)
  alt token rejected
    API-->>C: 401 unauthorized
    C-->>TG: gate overlay, loaded conversation kept
  else token accepted
    API-->>Shell: conversation + turns + next_before
    C->>API: GET /conversation/pending-consent
    API-->>Shell: pending consent or 404
  end
  U->>Shell: send message
  Shell->>C: streamChat(message)
  C->>API: POST /chat/stream {message} (no session_id)
  API-->>C: SSE turn frame ids (seq 1)
  API-->>Shell: thinking / text / tool_start / tool_done
  alt consent_requested
    API-->>Shell: consent_requested exact CONSENT_OPTIONS
    U->>Shell: click one exact label
    Shell->>C: streamChat(label verbatim)
  else transport cut
    C->>R: GET /chat/stream/resume?turn_id=&after=lastSeq
    R-->>Shell: replay seq > after, then live to done
  else terminal error
    API-->>Shell: error {error, code}
    U->>Shell: explicit Retry click
  else normal completion
    API-->>Shell: done {final_message, tool_calls, iterations}
  end
  Shell->>C: refetch GET /conversation after settlement
  U->>D: open /console/debug
  D->>API: GET /debug/threads?q=&kind=&state=&limit=&before=
  D->>API: GET /debug/threads/{id}
  D->>API: GET /debug/runs/{id}
  D->>API: GET /debug/runs/{id}/events?after_seq=&limit=
  API-->>D: ordered DebugEventType rows; next_after_seq while running
```

## State machines

### ConsoleSession

```mermaid
stateDiagram-v2
  %% ConsoleSession
  [*] --> TokenGate : open console, no stored token
  TokenGate --> Validating : submit token
  Validating --> TokenGate : 401 / network error, explicit message
  Validating --> Authenticated : GET /conversation 200
  Authenticated --> TokenGate : Forget token clears cortex.console.token
  Authenticated --> TokenGate : 401 from any API call (conversation kept)
  Authenticated --> Authenticated : reconnect / resume
```

### Turn

```mermaid
stateDiagram-v2
  %% Turn
  [*] --> Idle : conversation loaded
  Idle --> Streaming : POST /chat/stream opening turn frame
  Streaming --> Streaming : thinking | text | tool_start | tool_done
  Streaming --> ConsentPending : consent_requested
  Streaming --> AskUserPending : ask_user
  Streaming --> Complete : done
  Streaming --> Errored : error frame or HTTP failure
  Streaming --> Disconnected : transport cut
  Disconnected --> Resuming : Reconnect clicked (GET resume after cursor)
  Resuming --> Streaming : replay frames seq > after
  Resuming --> Complete : terminal done in replay
  Resuming --> Errored : terminal error or 404 no_resumable_turn
  ConsentPending --> Answered : exact label sent verbatim as next message
  AskUserPending --> Answered : option chip or free-text sent
  Errored --> [*] : Retry only on explicit click
  Complete --> [*]
  Answered --> [*]
```

### ConsentCard

```mermaid
stateDiagram-v2
  %% ConsentCard
  [*] --> Pending : consent_requested frame or pending-consent on load
  Pending --> Answered : owner clicks one exact CONSENT_OPTIONS label
  Pending --> Closed : pending consent 404 on recheck
  Answered --> Answered : frozen, taps ignored
  Closed --> [*]
  Answered --> [*]
```

### DebugInspection

```mermaid
stateDiagram-v2
  %% DebugInspection
  [*] --> ThreadsList : open /console/debug
  ThreadsList --> ThreadsList : search q / filter kind+state / load older
  ThreadsList --> ThreadDetail : select thread
  ThreadDetail --> RunDetail : select run
  RunDetail --> RunDetail : filter event type/text, copy payload
  RunDetail --> RunTail : run status running, poll after_seq
  RunTail --> RunDetail : run terminal, tail stops
  RunDetail --> ThreadDetail : back
  ThreadDetail --> ThreadsList : back
  RunDetail --> Missing : 404 thread or run
  ThreadsList --> Error : 401 -> TokenGate, other error inline
  Missing --> ThreadDetail : back
```

## Model changes

None — this is the as-built model of the web console delivered through #291–#294. The feature
adds the `/console` static serving surface (`cortex.api.static_console`), the non-Python `web/`
client package and the browser-side `ConsoleSession`, `Turn`, `ConsentCard` and
`DebugInspection` lifecycles; the sessionless server model in
[`sessionless-conversation.md`](sessionless-conversation.md) is unchanged.

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

## Notes

- **Serving stays inside `api`.** `create_api_app` calls `mount_console` after the `/ui` mount;
  `ConsoleStaticFiles.get_response` resolves paths through `console_asset_path` (traversal-safe,
  extension-less HTML → `index.html`, missing assets → 404) and attaches the pinned CSP and
  `Cache-Control: no-cache`. `/ui` and `/admin` are untouched.
- **Client owns presentation, not truth or policy.** `web/` speaks only HTTP to the documented
  routes (conversation, pending consent, chat stream/resume, four read-only debug GETs), stores
  `cortex.console.token` and `cortex.console.theme` in `localStorage`, mirrors
  `mobile/lib/design/tokens.dart` in `tokens.css` and `CONSENT_OPTIONS` in `lib/consent.ts`.
  It never evaluates permissions, routes threads or mutates debug data (ADR-0032).
- **Untrusted content is text.** Markdown and debug payloads are rendered through DOM text nodes
  (`MarkdownText`, `PayloadViewer`); links are limited to `http`/`https`/`mailto`.
- **Read-only debug and disabled voice.** `DebugPanel` issues only the four debug GETs, tails
  only while a run is `running` and visible, states the 7-day/30-day retention windows, and
  exposes no replay/edit/delete control. `VoiceSlot` is a disabled control with the accessible
  label "Voice call — coming with the voice workstream"; `/console/voice` is an unlinked
  coming-soon placeholder with no microphone or network call.
- **Evidence.** `tests/unit/api/test_web_console_contract.py` pins N-1..N-20 and the traceability
  web-test names; `tests/app/demo/web-console.mjs` + `web-console-server.py` walk AC-1..AC-27 in
  order against the real FastAPI app in headless Chromium; `web/` runs Vitest + Testing Library
  and `web/scripts/check-bundle.mjs` diffs the committed bundle in the `web` CI job.
