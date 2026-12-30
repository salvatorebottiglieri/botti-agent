# Program design — Cortex web console (#290)

> Not a source of truth: the behaviour is specified by issue #290, `docs/specs/web-console.md`
> (D1–D18, System Architecture, System invariants N-1..N-20, Model) and the owner answers Q1–Q6 of
> 2026-12-30. This file owns only the shapes for the change — call stacks, signatures, exits and
> the frontier — and expires when the implementation lands.

Feature: `web-console` · Tracker: #290 · Branch: `feat-290-web-console` · Tickets: #291 (shell,
serving, token gate, history, voice slot), #292 (streaming turns, cards, resume, markdown),
#293 (debug panel), #294 (delivery, contract tests, demo, docs).

## Why

The sessionless conversation API and the read-only debug API are shipped, but the only web
surface is the legacy `/ui` chat page, which still creates sessions and knows nothing about
`/conversation`, consent cards, resume or the debug seam. This feature delivers the desktop-first
web console: a dedicated SPA served by the existing FastAPI app at `/console`, authenticated by the
existing bearer token, over one continuous conversation and a full read-only debug panel, with a
reserved voice entry point. The owner answered Q1–Q6 on 2026-12-30 with option A for each and
approved the `high` review level and the phase plan.

The shape in one paragraph: `cortex.api` gains one internal helper module (`static_console.py`)
that mounts a CSP-protected static bundle at `/console` with an SPA fallback, and `main.py` calls
`mount_console` after the existing `/ui` mount. The client is a separate non-Python package `web/`
(Vite + TypeScript + React, no UI kit) whose source lives under `web/src/` and whose built bundle
is committed under `src/cortex/api/static/console/`. The client speaks only the documented HTTP
routes of `api` (conversation read model, pending consent, chat stream/resume, four debug GETs),
stores `cortex.console.token` and `cortex.console.theme` in `localStorage`, renders untrusted
content only through text nodes, mirrors `mobile/lib/design/tokens.dart`, and exposes a disabled
echo of the future voice feature. No database table, no migration, no new Python module edge.

## Call stack

Server (Python, `src/cortex/api/`):

```diff
 create_api_app(settings)
   include routers (unchanged)
   mount /ui (unchanged, NoCacheStaticFiles)
+  mount_console(app, static_dir)
+    app.mount("/console", ConsoleStaticFiles(directory=static_dir / "console", html=True))
 GET /console (ConsoleStaticFiles.get_response)
+  console_asset_path(asset_dir, path)
+    no extension + Accept text/html  -> index.html (SPA fallback)
+    existing file under asset_dir   -> file response + CSP + Cache-Control: no-cache
+    missing / traversal / wrong type -> 404
 GET /console/<asset>
~  ConsoleStaticFiles.get_response (existing StaticFiles path, CSP header added)
```

GET `/conversation`, `/conversation/pending-consent`, `POST /chat/stream`,
`GET /chat/stream/resume`, `GET /debug/threads*`, `GET /debug/runs*` are **unchanged** reference
context: the console consumes them; no route, schema, table or migration changes.

Client (TypeScript, `web/src/`):

```diff
 main.tsx
   readToken()                                   # cortex.console.token
   readTheme()                                   # cortex.console.theme, missing -> "dark"
   parseRoute(pathname, search)                  # /console, /console/debug/..., /console/voice
   App
+    TokenGate (unpaired / 401)
+    Shell (top bar, rail, VoiceSlot, token menu, status)
+      ConversationView
+        useConversation -> createClient(token).getConversation(limit, before)
+        usePendingConsent -> getPendingConsent()          # 404 -> no card
+        Composer.submit -> streamChat(message)            # POST /chat/stream, no session_id
+          readSseStream(response.body, onFrame)
+          applyFrame(turn, frame)                         # parts reducer
+            tool_done -> resolve ToolPart by tool_call_id
+            consent_requested -> ConsentPart (exact labels, frozen after click)
+            ask_user -> AskUserPart (chips + composer free text)
+            error -> ErrorPart (explicit Retry)
+            done -> close turn, refetch conversation
+        Reconnect -> resumeStream(turn_id, after)         # GET /chat/stream/resume, never re-POST
+          applyFrame(turn, frame) for seq > after
+        MarkdownText -> parseMarkdown(text)               # shipped subset, DOM text nodes
+      DebugPanel
+        ThreadsList -> createClient(token).listThreads(q, kind, state, limit, before)
+        ThreadDetail -> getThread(id, limit, before)
+        RunDetail -> getRun(id) + listRunEvents(id, after_seq, limit)
+          EventTimeline -> formatEvent(event)             # all 12 DebugEventType kinds
+          PayloadViewer -> JSON.stringify + copy
+          useLiveTail(run.status)                         # poll after_seq only while running
+      VoicePlaceholder                                # /console/voice coming-soon
```

## File-tree diff

```diff
 src/cortex/api
+├── static_console.py        # NEW — CSP, ConsoleStaticFiles, console_asset_path, mount_console
~├── main.py                  # MODIFIED — mount_console(app, static_dir) after /ui
 └── static
+    └── console/             # NEW — committed Vite build bundle (index.html + hashed assets)
+        ├── index.html
+        └── assets/          # built JS/CSS (no inline script/style; CSP-compatible)
 web/                         # NEW — non-Python client package (not a cortex.* module)
+├── package.json             # scripts: dev, build, typecheck, test, check:bundle
+├── package-lock.json
+├── tsconfig.json
+├── vite.config.ts           # build.outDir -> src/cortex/api/static/console, emptyOutDir true
+├── index.html               # Vite entry -> /console/assets/*
+├── scripts/check-bundle.mjs # rebuild and diff against committed src/cortex/api/static/console
+└── src/
+    ├── main.tsx
+    ├── App.tsx              # route switch + token gate + shell
+    ├── api/
+    │   ├── types.ts         # wire types mirroring src/cortex/api/schemas.py
+    │   ├── client.ts        # createClient: bearer header, 401 surfacing, debug/conversation calls
+    │   └── sse.ts           # readSseStream: id/event/data frame parser + cursor
+    ├── auth/
+    │   └── token.ts         # readToken/writeToken/clearToken on cortex.console.token
+    ├── design/
+    │   ├── tokens.css       # CSS custom properties mirrored from mobile/lib/design/tokens.dart
+    │   └── theme.ts         # readTheme/writeTheme on cortex.console.theme; reduced-motion hook
+    ├── state/
+    │   ├── turn.ts          # parts model + applyFrame + resumeCursor
+    │   └── conversation.ts  # history page merge/grouping helpers
+    ├── lib/
+    │   ├── markdown.ts      # parseMarkdown AST + safe link scheme filter
+    │   ├── routes.ts        # parseRoute(/console, /console/debug/..., /console/voice)
+    │   └── format.ts        # timestamps, tokens, durations
+    └── views/
+        ├── TokenGate.tsx
+        ├── Shell.tsx
+        ├── ConversationView.tsx
+        ├── TurnView.tsx
+        ├── ToolCard.tsx
+        ├── ConsentCard.tsx
+        ├── AskUserCard.tsx
+        ├── ErrorPart.tsx
+        ├── VoiceSlot.tsx
+        ├── VoicePlaceholder.tsx
+        ├── DebugPanel.tsx   # threads list / thread detail / run detail orchestration
+        ├── DebugThreadsList.tsx
+        ├── DebugThreadDetail.tsx
+        ├── DebugRunDetail.tsx
+        ├── EventTimeline.tsx
+        ├── PayloadViewer.tsx
+        └── *.tsx tests      # co-located Vitest/RTL tests per traceability
 tests/
+├── unit/api/test_web_console_contract.py   # NEW — shell/CSP/token/consent/tokens/no-policy/debug GET/no migration
+└── app/demo/
+    ├── web-console-server.py               # NEW — real app + fake pool/scripted reasoner
+    └── web-console.mjs                     # NEW — dependency-free CDP demo AC-1..AC-18
 .github/workflows/ci.yml                    # MODIFIED — new `web` job (Node 22)
 docs/
+├── adr/0037-web-console.md                 # NEW — delivery ADR
+└── models/web-console.md                   # NEW (phase 6) — as-built feature model
~├── specs/architecture.md                   # MODIFIED — /console surface + packaging
~└── ../CONTEXT.md                          # MODIFIED — Web console, Debug panel, Turn view terms
```

## Premises

All premises are the measured rows of `docs/specs/web-console.md` § Premises (P1–P18, measured
read-only on this worktree at `a87165a`), re-checked against the current code:

- **Premise**: no frontend toolchain exists today — no `package.json`, no `web/`, no Node/npm step
  in CI; Node 22.22.1/npm 9.2.0 are available on the dev host. **verdict**: confirmed. **evidence**:
  spec P1, P2, P18.
- **Premise**: the `/ui` and `/admin` self-contained pages use the cool `#0b0e13`/`#5eead4`
  palette while `mobile/lib/design/tokens.dart` defines the warm `#12100F`/`#E0867B` dark ramp plus
  a light ramp and is enforced by `mobile/test/design_system_test.dart`. **verdict**: confirmed.
  **evidence**: spec P3, P5, P6.
- **Premise**: auth is a single bearer token in the `Authorization` header (`src/cortex/api/auth.py`
  `get_api_key`), no cookie exists in the API, and CORS is `allow_origins=["*"]` with credentials.
  **verdict**: confirmed. **evidence**: spec P7, P8 (measured `grep -rn "cookie" src/cortex/api` → 0).
- **Premise**: the sessionless conversation routes, pending-consent route, SSE contract with the
  additive `turn` frame, `turn_id`/`after` resume, and four read-only debug GETs already exist and
  must stay unchanged. **verdict**: confirmed. **evidence**: spec P9–P11, P15.
- **Premise**: consent labels are fixed in `src/cortex/shared/access.py`
  (`CONSENT_OPTIONS`), read from the Python module at test time by the mobile Dart test. **verdict**:
  confirmed. **evidence**: spec P12; `mobile/test/consent_options_test.dart`.
- **Premise**: the image ships whatever is under `src/` and the Python package root is `src/cortex`,
  so committing the built bundle under `src/cortex/api/static/console/` needs no Docker change.
  **verdict**: confirmed. **evidence**: spec P17.
- **Premise**: a dependency-free headless-Chromium demo precedent exists
  (`tests/app/demo/admin-panel.mjs`, Node built-ins only) and no WebSocket/voice server route
  exists. **verdict**: confirmed. **evidence**: spec P16, P18.
- **Premise**: `guards/check_design.py` only checks Python `signatures`/nodes against the repo's
  `.py` files; TypeScript signatures are carried for the implementer and the review axes.
  **verdict**: confirmed. **evidence**: `guards/check_design.py:declared_defs` filters non-python
  entries.

## Signatures

Server (Python):

```python
# src/cortex/api/static_console.py (new module, internal to cortex.api)
CONSOLE_CSP: str = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)

class ConsoleStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response: ...

def console_asset_path(asset_dir: Path, path: str) -> Path | None: ...

def mount_console(app: FastAPI, static_dir: Path) -> None: ...

# src/cortex/api/main.py (existing, signature unchanged)
def create_api_app(settings: Settings) -> FastAPI: ...
```

`ConsoleStaticFiles.get_response` delegates to `console_asset_path` (traversal-safe resolve: a
path with a file extension must exist and stay under `asset_dir`; an extension-less HTML request
falls back to `index.html`; anything else is 404), then returns a `FileResponse` with
`Cache-Control: no-cache` and the pinned `Content-Security-Policy`. `mount_console` is a no-op
when `static_dir / "console"` is missing, so the API works without a built bundle in tests and
bare checkouts. `create_api_app` keeps its signature and calls `mount_console(app, static_dir)`
after the `/ui` mount.

Client (TypeScript, `web/src/`):

```ts
// src/api/types.ts — wire shapes mirroring src/cortex/api/schemas.py and execution/turns.py
export interface ConversationTurn {
  thread_id: string;
  run_id: string | null;
  thread_kind: "main" | "topic" | "legacy";
  started_at: string;
  messages: ConversationMessage[];
}
export interface PendingConsent {
  conversation_id: string;
  thread_id: string;
  session_id: string;
  run_id: string | null;
  tool_name: string;
  tool_call_id: string;
  question: string;
  options: string[];
}
export type SseEventName =
  | "turn" | "thinking" | "text" | "tool_start" | "tool_done"
  | "ask_user" | "consent_requested" | "done" | "error";
export interface SseFrame {
  id: number;
  event: SseEventName;
  data: Record<string, unknown>;
}

// src/api/client.ts
export function createClient(token: string): CortexClient;
export interface CortexClient {
  getConversation(limit?: number, before?: string): Promise<ConversationPage>;
  getPendingConsent(): Promise<PendingConsent | null>; // 404 -> null, 401 -> throws UnauthorizedError
  streamChat(message: string, onFrame: (f: SseFrame) => void): Promise<void>;
  resumeStream(turnId: string, after: number, onFrame: (f: SseFrame) => void): Promise<void>;
  listThreads(params: DebugThreadParams): Promise<DebugThreadPage>;
  getThread(threadId: string, limit?: number, before?: string): Promise<DebugThreadDetail>;
  getRun(runId: string): Promise<DebugRun>;
  listRunEvents(runId: string, afterSeq: number, limit?: number): Promise<DebugEventPage>;
}

// src/api/sse.ts
export async function readSseStream(
  body: ReadableStream<Uint8Array>,
  onFrame: (frame: SseFrame) => void,
): Promise<void>;

// src/state/turn.ts
export interface TurnState {
  id: string | null;             // turn_id from the opening `turn` frame
  turnId: string | null;
  threadId: string | null;
  conversationId: string | null;
  runId: string | null;
  lastSeq: number;
  status: "idle" | "streaming" | "disconnected" | "resuming" | "complete" | "error";
  parts: TurnPart[];
}
export function emptyTurn(): TurnState;
export function applyFrame(turn: TurnState, frame: SseFrame): TurnState;
export function resumeCursor(turn: TurnState): { turnId: string; after: number } | null;

// src/lib/markdown.ts
export type MarkdownBlock =
  | { type: "paragraph"; text: string }
  | { type: "heading"; level: 1 | 2 | 3; text: string }
  | { type: "list"; ordered: boolean; items: string[] }
  | { type: "quote"; text: string }
  | { type: "code"; language: string; code: string };
export function parseMarkdown(source: string): MarkdownBlock[];
export function safeLinkTarget(raw: string): string | null; // http/https/mailto only

// src/lib/routes.ts
export type ConsoleRoute =
  | { name: "conversation" }
  | { name: "debug"; threadId?: string; runId?: string }
  | { name: "voice" };
export function parseRoute(pathname: string, search: string): ConsoleRoute;

// src/auth/token.ts
export const TOKEN_KEY = "cortex.console.token";
export function readToken(): string | null;
export function writeToken(token: string): void;
export function clearToken(): void;

// src/design/theme.ts
export const THEME_KEY = "cortex.console.theme";
export function readTheme(): "dark" | "light";
export function writeTheme(theme: "dark" | "light"): void;

// src/views/DebugPanel.tsx and views — component props stay local; tests drive them with a fake
// CortexClient and real route props.
```

The view components (`TokenGate`, `Shell`, `ConversationView`, `TurnView`, `ToolCard`,
`ConsentCard`, `AskUserCard`, `ErrorPart`, `VoiceSlot`, `VoicePlaceholder`, `DebugPanel`,
`DebugThreadsList`, `DebugThreadDetail`, `DebugRunDetail`, `EventTimeline`, `PayloadViewer`)
receive the `CortexClient` (or explicit callbacks) as props, so tests inject a fake client and
never touch the network.

## Contracts and exits

The machine contracts below cover the server mount edge; every client exit is the implementer's
test list:

- `create_api_app → mount_console`: returns `None`, absent when `static/console` is missing (no-op),
  raises `PermissionError`/`OSError` when the directory check fails (caught inside `mount_console`
  and logged, mount skipped), effect is registering the `/console` route on `app`.
- `ConsoleStaticFiles.get_response → console_asset_path`: returns `Path` (file response + CSP),
  absent `None` (404), raises `OSError` (caught and mapped to 404 + log), effect is reading a file
  from the bundle.
- Client `createClient.getConversation/listThreads/getThread/getRun/listRunEvents`: `401` →
  `TokenGate` without wiping loaded state; `404` (thread/run/pending consent) → explicit empty or
  "not found" state; `422`/`5xx`/network → inline error with explicit Retry; never auto-retried.
- Client `streamChat`: `turn` frame sets ids; `thinking`/`text`/`tool_start`/`tool_done` update
  parts in place; `ask_user`/`consent_requested` attach cards; `error` is terminal; `done` closes
  the turn and triggers a conversation refetch; transport cut marks `disconnected` and offers
  Reconnect only.
- Client `resumeStream`: calls `GET /chat/stream/resume?turn_id&after`, applies only frames with
  `seq > after`, never re-POSTs, stops on `done`/`error`, refetches the conversation after
  settlement.
- Client `applyFrame`: `tool_done` resolves by `tool_call_id` (orphan dropped, unmatched stays
  running); consent card freezes after one click and sends the clicked exact label as the next
  message; `done.final_message` never duplicates an already-rendered ask_user question.
- Client `useLiveTail`: polls `/events` with `after_seq=next_after_seq` only while `run.status ===
  "running"` and `document.visibilityState === "visible"`, stops on any terminal status.
- Client `parseMarkdown`: accepts every prefix; unknown/unclosed constructs stay literal; links
  only `http`/`https`/`mailto`; output built from text nodes.

Declared exits are the implementer's test list and match `docs/specs/web-console.md` § Traceability
(AC-1..AC-18, invariants N-1..N-20).

## Decision — dedicated Vite + TypeScript + React SPA served by FastAPI at `/console`

- **Choice**: a dedicated SPA (`web/`, Vite + TypeScript + React, no UI kit) whose built bundle is
  committed under `src/cortex/api/static/console/` and served by the existing FastAPI app at
  `/console` with a pinned CSP and SPA fallback; `/ui` and `/admin` untouched.
- **Alternatives rejected**: Flutter web reusing `mobile/` widgets — heavy runtime, poor DOM
  accessibility/text selection/keyboard behavior for a debug panel over JSON and tables; a
  no-build vanilla ES-module page — no fast unit/component feedback for streaming + debug state.
- **Consequences**: a new Node toolchain (`web` CI job) and a second token mirror pinned by a
  contract test; the Docker image stays Python-only because the bundle is committed and shipped by
  `COPY src/ ./src/`; no new `cortex.*` module or import-linter edge.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q1=A, Q2=A).

## Decision — bearer token in `localStorage`, no cookie session in v1

- **Choice**: the console enters the existing bearer API token once, stores it under
  `localStorage["cortex.console.token"]` (distinct from `/ui` and `/admin` keys) and sends
  `Authorization: Bearer` on every call; a 401 returns to the token gate without clearing loaded
  state; "Forget token" clears only that key. No cookie or CSRF surface is added.
- **Alternatives rejected**: a new `POST /auth/session` cookie exchange with logout and CSRF —
  a new auth surface and server change not needed for a single-owner local console; a separate
  static host/origin — new deployment and CORS-tightening work.
- **Consequences**: XSS is mitigated by the pinned CSP, text-node rendering (no untrusted
  `innerHTML`) and the no-policy rule; the cookie session remains the documented upgrade path when
  the console is exposed beyond loopback/LAN.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q2=A).

## Decision — warm Cortex palette dark-first with tokens mirrored from `tokens.dart`

- **Choice**: adopt the warm Cortex palette from `mobile/lib/design/tokens.dart` as the single
  identity for the console — dark default, light theme from the same roles, CSS custom properties
  mirrored from the Dart tokens and pinned by a contract test; motion from `CortexMotion`,
  disabled under `prefers-reduced-motion`.
- **Alternatives rejected**: keeping the cool `#0b0e13`/`#5eead4` palette of `/ui`/`/admin` —
  splits the product identity; a new console-only palette — more drift and a later mobile
  migration.
- **Consequences**: two representations of one token table (Dart and CSS) kept equal by a Python
  contract test; `/ui` and `/admin` are not recoloured by this feature (out of scope); text
  contrast >= 4.5:1 is asserted in both themes.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q3=A).

## Decision — separate read-only `/console/debug` route, chat clean by default

- **Choice**: the debug panel lives at `/console/debug` with deep links
  `/console/debug/threads/:threadId?run=:runId`, reached from the left rail and a small inspect
  affordance on turns; chat shows only non-main provenance badges and a subtle hidden-activity
  chip. The panel reads the four shipped debug GETs only, with a live tail on
  `after_seq`/`next_after_seq` only while a run is `running`.
- **Alternatives rejected**: a dockable right-side drawer — splits attention and shrinks the
  reading column; an always-visible debug strip in chat — noise on every turn.
- **Consequences**: no new debug API route, filter or mutation; retention notice (7 d debug
  events / 30 d hidden transcripts) shown; 401/404/empty/loading states explicit.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q4=A).

## Decision — Vitest + RTL, committed bundle, `web` CI job and dependency-free CDP demo

- **Choice**: unit/component tests with Vitest + Testing Library (jsdom), `tsc --noEmit`, the built
  bundle committed under `src/cortex/api/static/console/`, a new CI job `web` (Node 22: install,
  typecheck, tests, build, `git diff --exit-code` via `web/scripts/check-bundle.mjs`), Python
  contract tests, and the dependency-free headless-Chromium demo `tests/app/demo/web-console.mjs`.
- **Alternatives rejected**: no Node in CI (vanilla ES modules) — brittle streaming/debug state and
  no component tests; multi-stage Node build in Docker — image build complexity and no committed
  bundle to diff.
- **Consequences**: one more CI job and lockfile; the served bundle cannot drift from source
  without a red CI; the demo is runnable locally with the existing Node/Chromium precedent.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q5=A).

## Decision — visible disabled voice entry point placeholder

- **Choice**: a visible but disabled call button (`VoiceSlot`) in the top bar with the accessible
  label "Voice call — coming with the voice workstream", plus an unlinked client-side
  `/console/voice` coming-soon placeholder; no microphone permission, no STT/TTS and no network
  call in this feature.
- **Alternatives rejected**: hiding it behind a flag — the shell would need a later layout change;
  no UI hint — the entry point would be forgotten.
- **Consequences**: the voice workstream has a named seam (`VoiceSlot`, `/console/voice`) without
  adding a server route, permission or dependency; contract tests pin the disabled state and the
  absence of network calls.
- **Owner sign-off**: 2026-12-30 — "Accetta tutte le raccomandate (Recommended)" (Q6=A).

## External fixtures

None — the tests use in-process fake pools, a scripted reasoner and contract fixtures derived from
the repository's own `mobile/lib/design/tokens.dart` and `src/cortex/shared/access.py`; no captured
third-party payload or external schema is stored.

```json design
{
  "feature": "web-console",
  "call_stack": {
    "name": "GET /console / GET /conversation / POST /chat/stream / GET /debug/*",
    "children": [
      {
        "name": "create_api_app",
        "note": "existing signature; mounts the console static surface after /ui",
        "children": [
          {
            "name": "mount_console",
            "note": "mount ConsoleStaticFiles at /console when static/console exists; no-op otherwise",
            "children": [
              {
                "name": "ConsoleStaticFiles.get_response",
                "note": "CSP + no-cache headers; delegates path resolution and SPA fallback",
                "children": [
                  {"name": "console_asset_path", "note": "traversal-safe asset resolve; extension-less HTML -> index.html; else None (404)"}
                ]
              }
            ]
          }
        ]
      },
      {
        "name": "web/src/api/client.createClient",
        "note": "Authorization Bearer from cortex.console.token; 401 surfaces UnauthorizedError",
        "children": [
          {"name": "web/src/api/sse.readSseStream", "note": "parse id/event/data frames in order"},
          {"name": "web/src/state/turn.applyFrame", "note": "parts reducer; tool_done by tool_call_id; consent freeze and exact label"},
          {"name": "web/src/lib/markdown.parseMarkdown", "note": "shipped subset AST, safe link schemes, text-node rendering"}
        ]
      }
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/api/static_console.py", "note": "CONSOLE_CSP, ConsoleStaticFiles, console_asset_path, mount_console"},
    {"kind": "mod", "path": "src/cortex/api/main.py", "note": "create_api_app calls mount_console after /ui"},
    {"kind": "add", "path": "src/cortex/api/static/console/index.html", "note": "committed Vite build bundle"},
    {"kind": "add", "path": "web/package.json", "note": "Vite + TS + React, scripts dev/build/typecheck/test/check:bundle"},
    {"kind": "add", "path": "web/package-lock.json", "note": "pinned frontend dependencies"},
    {"kind": "add", "path": "web/tsconfig.json", "note": "strict TypeScript config"},
    {"kind": "add", "path": "web/vite.config.ts", "note": "build outDir src/cortex/api/static/console"},
    {"kind": "add", "path": "web/index.html", "note": "SPA entry loaded under /console"},
    {"kind": "add", "path": "web/scripts/check-bundle.mjs", "note": "build + diff against committed bundle"},
    {"kind": "add", "path": "web/src/main.tsx", "note": "bootstrap, token gate, route switch"},
    {"kind": "add", "path": "web/src/App.tsx", "note": "shell composition"},
    {"kind": "add", "path": "web/src/api/types.ts", "note": "wire types mirroring src/cortex/api/schemas.py"},
    {"kind": "add", "path": "web/src/api/client.ts", "note": "CortexClient over the documented HTTP routes"},
    {"kind": "add", "path": "web/src/api/sse.ts", "note": "readSseStream frame parser"},
    {"kind": "add", "path": "web/src/auth/token.ts", "note": "cortex.console.token storage"},
    {"kind": "add", "path": "web/src/design/tokens.css", "note": "CSS custom properties mirrored from tokens.dart"},
    {"kind": "add", "path": "web/src/design/theme.ts", "note": "cortex.console.theme + reduced motion"},
    {"kind": "add", "path": "web/src/state/turn.ts", "note": "turn parts model and applyFrame"},
    {"kind": "add", "path": "web/src/lib/markdown.ts", "note": "markdown subset parser and safe links"},
    {"kind": "add", "path": "web/src/lib/routes.ts", "note": "client route parser"},
    {"kind": "add", "path": "web/src/views/TokenGate.tsx", "note": "token gate"},
    {"kind": "add", "path": "web/src/views/Shell.tsx", "note": "top bar, rail, voice slot"},
    {"kind": "add", "path": "web/src/views/ConversationView.tsx", "note": "history, turns, composer"},
    {"kind": "add", "path": "web/src/views/ConsentCard.tsx", "note": "exact consent labels, frozen after one answer"},
    {"kind": "add", "path": "web/src/views/DebugPanel.tsx", "note": "read-only debug views"},
    {"kind": "add", "path": "web/src/views/VoiceSlot.tsx", "note": "disabled voice placeholder"},
    {"kind": "add", "path": "tests/unit/api/test_web_console_contract.py", "note": "server and mirror contract tests"},
    {"kind": "add", "path": "tests/app/demo/web-console-server.py", "note": "real app + fake pool/scripted reasoner"},
    {"kind": "add", "path": "tests/app/demo/web-console.mjs", "note": "dependency-free CDP demo AC-1..AC-18"},
    {"kind": "mod", "path": ".github/workflows/ci.yml", "note": "new web job (Node 22)"},
    {"kind": "add", "path": "docs/adr/0037-web-console.md", "note": "delivery ADR"},
    {"kind": "mod", "path": "docs/specs/architecture.md", "note": "/console surface and packaging"},
    {"kind": "mod", "path": "CONTEXT.md", "note": "Web console, Debug panel, Turn view terms"},
    {"kind": "add", "path": "docs/models/web-console.md", "note": "as-built feature model (phase 6)"}
  ],
  "signatures": [
    {
      "module": "src/cortex/api/static_console.py",
      "language": "python",
      "code": "CONSOLE_CSP: str = \"...\"\n\nclass ConsoleStaticFiles(StaticFiles):\n    async def get_response(self, path: str, scope: Scope) -> Response: ...\n\ndef console_asset_path(asset_dir: Path, path: str) -> Path | None: ...\n\ndef mount_console(app: FastAPI, static_dir: Path) -> None: ..."
    },
    {
      "module": "src/cortex/api/main.py",
      "language": "python",
      "code": "def create_api_app(settings: Settings) -> FastAPI: ..."
    },
    {
      "module": "web/src/api/client.ts",
      "language": "typescript",
      "code": "export function createClient(token: string): CortexClient;\nexport interface CortexClient {\n  getConversation(limit?: number, before?: string): Promise<ConversationPage>;\n  getPendingConsent(): Promise<PendingConsent | null>;\n  streamChat(message: string, onFrame: (f: SseFrame) => void): Promise<void>;\n  resumeStream(turnId: string, after: number, onFrame: (f: SseFrame) => void): Promise<void>;\n  listThreads(params: DebugThreadParams): Promise<DebugThreadPage>;\n  getThread(threadId: string, limit?: number, before?: string): Promise<DebugThreadDetail>;\n  getRun(runId: string): Promise<DebugRun>;\n  listRunEvents(runId: string, afterSeq: number, limit?: number): Promise<DebugEventPage>;\n}"
    },
    {
      "module": "web/src/api/sse.ts",
      "language": "typescript",
      "code": "export async function readSseStream(body: ReadableStream<Uint8Array>, onFrame: (frame: SseFrame) => void): Promise<void>;"
    },
    {
      "module": "web/src/state/turn.ts",
      "language": "typescript",
      "code": "export function emptyTurn(): TurnState;\nexport function applyFrame(turn: TurnState, frame: SseFrame): TurnState;\nexport function resumeCursor(turn: TurnState): { turnId: string; after: number } | null;"
    },
    {
      "module": "web/src/lib/markdown.ts",
      "language": "typescript",
      "code": "export function parseMarkdown(source: string): MarkdownBlock[];\nexport function safeLinkTarget(raw: string): string | null;"
    },
    {
      "module": "web/src/lib/routes.ts",
      "language": "typescript",
      "code": "export function parseRoute(pathname: string, search: string): ConsoleRoute;"
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "create_api_app", "module": "src/cortex/api/main.py", "kind": "mod"},
      {"id": "mount_console", "module": "src/cortex/api/static_console.py", "kind": "add"},
      {"id": "ConsoleStaticFiles.get_response", "module": "src/cortex/api/static_console.py", "kind": "add"},
      {"id": "console_asset_path", "module": "src/cortex/api/static_console.py", "kind": "add"}
    ],
    "edges": [
      {"from": "create_api_app", "to": "mount_console"},
      {"from": "ConsoleStaticFiles.get_response", "to": "console_asset_path"}
    ]
  },
  "contracts": [
    {
      "site": "create_api_app",
      "callee": "mount_console",
      "exits": [
        {"kind": "returns", "type": "None", "handled_at": "src/cortex/api/main.py:create_api_app"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/static_console.py:mount_console_noop_when_console_dir_missing"},
        {"kind": "raises", "type": "OSError", "handled_at": "src/cortex/api/static_console.py:mount_console_guards_directory_check"},
        {"kind": "effect", "type": "registers /console mount on the FastAPI app", "handled_at": null}
      ]
    },
    {
      "site": "ConsoleStaticFiles.get_response",
      "callee": "console_asset_path",
      "exits": [
        {"kind": "returns", "type": "Path", "handled_at": "src/cortex/api/static_console.py:ConsoleStaticFiles.get_response"},
        {"kind": "absent", "type": "None", "handled_at": "src/cortex/api/static_console.py:ConsoleStaticFiles.get_response_404"},
        {"kind": "raises", "type": "OSError", "handled_at": "src/cortex/api/static_console.py:ConsoleStaticFiles.get_response_404_on_read_error"},
        {"kind": "effect", "type": "reads a file from the committed console bundle", "handled_at": null}
      ]
    }
  ]
}
```
