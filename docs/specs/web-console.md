---
feature: web-console
repo: salvatorebottiglieri/botti-agent
branch: feat-290-web-console
tracker: #290
---

# Cortex web console — desktop-first conversation with a read-only debug panel

> Tracker: issue #290, epic #280. Phase 1 design. The owner answered Q1–Q6 and approved the
> phase plan and the `high` review level on 2026-12-30 (`Accetta tutte le raccomandate
> (Recommended)`, option A for each question); the `Design answers` gate signature in
> `## Approvals` is applied by the owner's password through the signing tool. Epic decisions
> already taken (#280, 2026-12-29): one continuous conversation, hidden threads/runs,
> desktop-first web app + Flutter mobile, debug panel, later voice/project tools.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, measured premises, model and the owner's answers Q1–Q6 | — | — |
| 2 · Product review | run | new desktop UI surface: chat shell, visual identity, debug panel and the voice slot need a real standalone mockup (`.scratch/product-review/web-console/index.html`) reviewed before architecture | — | — |
| 3 · System architecture | run | new served SPA surface, browser auth decision, frontend module/state layout, token contract and system invariants need one home | — | — |
| 4 · Tickets | run | split into shell/auth, chat streaming/cards/resume, debug panel and delivery/CI/demo slices | — | — |
| 5 · Program design | run | frontend routes/components/state shapes, token CSS contract, voice seam and any server mount/auth change; `docs/design/web-console.md` under the `Design` gate | — | — |
| 6 · Implement-loop | run | — | — | ui |

Approved: 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/web-console.md`, `docs/design/web-console.md`, `.scratch/product-review/web-console/`, `src/cortex/api/static/`, `src/cortex/api/`, `web/`, `tests/`, `.github/workflows/ci.yml`, `mobile/lib/design/tokens.dart` |
| Stored data | no |
| Public surface | yes |
| Tickets | 4 |
| Suggested | high — read paths: .github/workflows/ci.yml, .scratch/product-review/web-console/, docs/design/web-console.md, docs/specs/web-console.md, mobile/lib/design/tokens.dart, src/cortex/api/, src/cortex/api/static/, tests/, web/; stored data: no; public surface: yes; tickets: 4; not med because public surface: yes |
| Decision | high |
| Approved | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" |

## Product review

Decision: **run** — the feature adds a new desktop UI surface (chat shell, debug panel, voice
slot), so the visual states and wording need a review before architecture and code. Phase 2 is not
an owner-signed gate in this repository's configuration.

Mockup: `.scratch/product-review/web-console/index.html` — standalone, self-contained HTML
(75 521 characters, 1 569 lines, zero `<script>`/`<img>`/`<svg>`/`<link>` tags, no external
URLs, balanced tags). Palette and scales from `mobile/lib/design/tokens.dart` (dark ramp
`#12100F` / `#1B1817` / `#E0867B`, light ramp from the same roles); Q3/Q4/Q6 decisions shown
literally: warm dark-first identity, `/console/debug` separate route, disabled visible voice slot.

- **Section A — problem card:** the sessionless core and debug API exist, but there is no desktop
  web console, no shared web/mobile visual identity, no inspectable debug picture and no reserved
  voice slot.
- **Section B — success criteria:** grouped by every persona in the user stories (owner at a
  desktop browser, owner inspecting runs / developer, future voice user) plus accessibility and
  visual direction. Edge states are covered explicitly: empty conversation and empty debug list,
  loading skeletons for history/threads, 401 token rejection and network/stream errors with
  Retry, 404 thread/run not found, long markdown/code and long debug payloads, tablet 768 px
  layout, reduced motion, keyboard focus, and the disabled voice placeholder.
- **Section C — wireframes (8 panels):** 1 token gate (unpaired + rejected 401); 2 conversation
  empty + loading; 3 populated conversation with streaming thinking, tool cards (running /
  success / error), consent card with exact labels `approve`, `approve for this session`, `deny`
  plus a frozen answered card, `ask_user` card, error card with Retry, goal provenance badge and
  reconnect banner; 4 resume/replay state and long content/markdown; 5 debug threads list with
  q/kind/state filters, pagination, retention notice and loading/empty/401/404 states; 6 thread
  detail, newest-first runs, hidden internal transcript and the 12-type run timeline with
  context manifest table, event filters and raw JSON payload viewer; 7 shell details (voice slot
  disabled, light theme, tablet 768 px); 8 edge-state strip (network/stream errors, 404, empty/
  loading, long payload, voice placeholder, small-viewport empty state).

Preview: served read-only with `python3 -m http.server --bind 127.0.0.1` from the mockup
directory; `GET /index.html` answered `HTTP 200 bytes=76953`. The mockup is the visual reference
for phase 3, the phase-5 `Design` gate and phase-6 tickets; nothing is tracked by git.

## Problem Statement

Epic #280 replaces the session-list UX with one continuous conversation. The core shipped on
`develop` (#281, PR #289 at `a87165a`): the sessionless `GET /conversation`,
`GET /conversation/pending-consent`, `POST /chat` / `POST /chat/stream` without `session_id`,
`turn_id` resume, hidden threads/runs and the read-only debug API (`GET /debug/threads`,
`/debug/threads/{id}`, `/debug/runs/{id}`, `/debug/runs/{id}/events`). There is still **no desktop
web console**:

- The only web surfaces are the legacy `/ui` chat page (`src/cortex/api/static/index.html`,
  635 lines) and the `/admin` page (`admin.html`, 1311 lines). `/ui` still lists/creates sessions
  (`index.html:533-534`), calls `/sessions` and `/chat/stream` with a `session_id`, has no
  `/conversation`, no consent card, no `ask_user` card answered as the next message on a
  sessionless conversation, no resume, no hidden-thread awareness and no debug surface.
- The Flutter client is Android-only and still session-oriented; there is no desktop experience at
  all.
- The debug data (threads, runs, ordered events with context manifests, prompts, model responses,
  tool arguments/outputs, tokens, timings, errors) exists in Postgres and in the read-only API, but
  is reachable only as raw JSON — there is no inspectable timeline, search or payload viewer.
- The two web pages use a cool palette (`--bg: #0b0e13`, `--accent: #5eead4`) that differs from
  the mobile Cortex design tokens (`canvas #12100F`, `accent #E0867B`), so the product has no
  single visual identity.
- There is no frontend toolchain: no `package.json`, no `web/` directory, no Node/npm step in CI;
  the browser demo precedent (`tests/app/demo/admin-panel.mjs`) uses Node built-ins only.
- Auth is a single bearer API token in the `Authorization` header, with no cookie session; CORS
  is `allow_origins=["*"]` with `allow_credentials=True`. Debug events expire after 7 days by
  default and hidden raw transcripts after 30 days — the panel must state that, not fail silently.

Without a web console, the owner cannot use Cortex from a desktop browser with one continuous
conversation, cannot answer a consent request from the browser, and cannot inspect what Cortex did
behind a response.

## Solution

A **desktop-first web console** served by the existing FastAPI app, over the shipped conversation
and debug APIs, adding no database table, no migration and no policy in the client:

- **One conversation, no session list.** The console opens on the single conversation from
  `GET /conversation?limit=&before=`; history scrolls paginated by `next_before`; there is no
  "New session" and no sessions screen. Turns keep their `(thread_id, run_id)` grouping and
  `thread_kind` provenance.
- **Streaming turns.** `POST /chat/stream` without `session_id` over `fetch` + a streaming SSE
  reader (an `EventSource` cannot POST nor set `Authorization`): the opening `turn` frame captures
  `turn_id`, `session_id`, `thread_id`, `conversation_id`, `run_id`; the shipped frames
  `thinking`, `text`, `tool_start`, `tool_done`, `ask_user`, `consent_requested`, `done`, `error`
  drive the turn view unchanged (wire contract owned by `docs/specs/agentic-loop.md` and
  ADR-0035).
- **Turn parts.** The same part model as the mobile client: reasoning block, text runs rendered as
  markdown, tool cards (name, running/success/error, duration, expandable output/error),
  `ask_user` cards (exact suggested options as chips, composer stays active for a free-text
  answer), consent cards and inline error parts; immutable parts updated in place by id.
- **Consent cards.** Exact labels from `CONSENT_OPTIONS` (`approve`, `approve for this session`,
  `deny`), never auto-approved, never prettified or reordered; the answer is sent verbatim as the
  next chat message (the server routes it to the owning thread); the card freezes and marks
  itself answered; a pending consent found on load via `GET /conversation/pending-consent` is
  rehydrated as a card.
- **Errors and retry.** A terminal `error` frame or HTTP failure renders an inline error part
  with code and message; Retry is explicit and never fires automatically.
- **Reconnect and resume.** A transport cut keeps the rendered turn, marks it disconnected and
  shows a Reconnect banner; reconnecting calls `GET /chat/stream/resume?turn_id=<turn>&after=<lastSeq>`
  (never a new POST, never a resend), replays then tails the same turn, and refetches
  `GET /conversation` after the turn settles.
- **Markdown.** The same subset as the shipped web/mobile renderers (paragraphs, single newline as
  break, `#`–`###` headings, `-`/`*`/`1.` lists, blockquote, fenced code with language label,
  inline code, bold/italic, `http`/`https`/`mailto` links only), stream-safe and built with DOM
  text nodes — never `innerHTML` of model or debug content.
- **Wow-but-professional identity.** Warm dark-first Cortex palette from
  `mobile/lib/design/tokens.dart` (pending Q3), dark default with light from the same token roles,
  the mascot/breathing presence, surface contrast instead of glows, a restrained type scale,
  motion durations/curves from the tokens and full `prefers-reduced-motion` respect; responsive
  down to tablet widths (≥ 768 px); keyboard-first and contrast-checked.
- **Agent status.** Clear thinking/running-tool/error state from the live stream; hidden
  thread/run activity surfaced subtly (provenance badge on non-main turns and a read-only
  "hidden activity" chip sourced from `GET /debug/threads?state=active`, no new endpoint) —
  never a second conversation or a session list.
- **Debug panel (read-only).** A dedicated route with deep links (pending Q4) over the four debug
  endpoints: searchable/filterable hidden threads of every kind (`main`, `topic`, `goal`,
  `background`, `legacy`), thread detail with newest-first runs and the hidden internal transcript,
  run detail with the ordered timeline for all twelve `DebugEventType` kinds (context manifest with
  truncations, prompt, model response with model/usage/latency, tool start/done with
  arguments/output/error/duration, consent request/resolve, routing decision, summary update,
  error, run start/finish), a raw JSON payload viewer, event-type and text filters, a live tail
  only while a run is `running` (via `after_seq`/`next_after_seq`), a retention notice and honest
  401/404/empty states. No mutating request or control exists in the panel.
- **Voice entry point reserved.** A disabled call control in the shell (pending Q6) with an
  accessible "coming with the voice workstream" label, a code seam and a reserved route; no
  microphone permission, no STT/TTS, no network call in this feature.
- **Delivery.** The built SPA is served by FastAPI at `/console` from
  `src/cortex/api/static/console/` (pending Q2), authenticated with the existing bearer token
  (pending Q2), packaged by the existing `COPY src/ ./src/` image step; `/ui` and `/admin` stay
  untouched. Frontend source lives in `web/` (pending Q1); tests are unit/component tests, Python
  contract tests and a dependency-free headless-Chromium demo in `tests/app/demo/` (pending Q5);
  an ADR, `docs/design/web-console.md`, `docs/specs/architecture.md` and the `CONTEXT.md` glossary
  move with the code.

## User Stories

1. As the owner at a desktop browser, I want to open the console, enter my API token once and land
   in the one continuous conversation, so that I never pick or manage a session.
2. As the owner, I want to read my full conversation history with older turns loading as I scroll
   up, so that the relationship continues across reloads and devices.
3. As the owner, I want to send a message and watch the answer stream in with a clear thinking
   state, so that a slow turn never looks stuck.
4. As the owner, I want tool calls shown as cards with name, outcome, duration and expandable
   output, so that I can see what Cortex did without opening logs.
5. As the owner, I want a consent request shown as a card with the exact labels `approve`,
   `approve for this session` and `deny`, never auto-approved, and answered with one click, so
   that host-access safety stays intact in the browser.
6. As the owner, I want a pending consent that is still waiting when I reload to come back as an
   answerable card, so that a halted turn is never lost or wrongly answered.
7. As the owner, I want an `ask_user` question with its suggested options as chips and the
   composer still usable, so that I can answer either with a chip or in my own words.
8. As the owner, I want errors shown inline with an explicit Retry, and a cut connection to
   reconnect and resume the same turn without duplicates or gaps, so that a flaky network never
   loses work or re-runs a tool.
9. As the owner, I want answers and code blocks rendered as safe markdown with copyable, scrollable
   code, so that technical answers read cleanly and cannot inject script.
10. As the owner, I want a dark-first, professional, distinctive interface with the Cortex identity,
    restrained motion that respects reduced-motion, and a layout that still works on a tablet, so
    that the product feels deliberate and remains usable.
11. As the owner, I want clear agent status and a subtle hint when hidden threads/runs are active,
    so that background work is visible without polluting the single conversation.
12. As the owner, I want a full read-only debug panel listing every hidden thread (`main`, `topic`,
    `goal`, `background`, `legacy`), searchable and filterable, so that I can see the internal
    structure behind the conversation.
13. As the owner, I want a thread detail with its runs and internal transcript (including hidden
    goal/background work), so that I can inspect why a thread exists and what it said.
14. As the owner, I want a run timeline with context manifest, prompts, model responses, tool
    calls/arguments/outputs, token usage, timings and errors, plus a raw payload viewer and
    filters, so that I can answer "what happened in this run?" without SQL or logs.
15. As the owner, I want deep links into a thread/run inspection, so that I can keep or share a
    pointer to a specific run on my own machine.
16. As the owner, I want a visible but clearly disabled voice-call entry point, so that the shell
    reserves the place for the separate voice workstream without pretending it works.
17. As a security-conscious owner, I want the console and the debug panel authenticated by the
    existing bearer token, read-only where the API is read-only, and no policy in the client
    (ADR-0032), so that the trust boundary does not move.
18. As a developer, I want the web design tokens mirrored from `mobile/lib/design/tokens.dart` and
    pinned by a contract test, so that the two clients cannot drift in colour, spacing or motion.
19. As a developer, I want unit/component tests, server contract tests and a scriptable browser
    demo that walks every acceptance criterion, so that the console is verified like the rest of
    the repo.
20. As the workflow, I want every invariant of the console pinned by a test that can fail, so that
    a later change cannot silently drop the single-conversation, consent or read-only promises.

## Acceptance

- [ ] PC-1: `GET /console` serves the web console shell (static assets packaged under `src/cortex/api/static/console/`), unauthenticated like `/ui` and `/admin`; no data and no token is embedded in the shell; `/ui` and `/admin` keep their current behaviour.
- [ ] PC-2: The console has a token gate: an empty/invalid token shows an explicit error, a valid token persists under `cortex.console.token` and every API call carries `Authorization: Bearer <token>`; a 401 anywhere returns to the gate without wiping the loaded conversation; "Forget token" clears the stored token.
- [ ] PC-3: The console shows the single conversation from `GET /conversation` with no session list and no session-creating request; turns are grouped by `(thread_id, run_id)`, non-main `thread_kind` is visibly badged, `before`/`next_before` pagination loads older turns on scroll without jumping.
- [ ] PC-4: The interface is dark-first with the Cortex palette and tokens mirrored from `mobile/lib/design/tokens.dart`, a light theme from the same roles, contrast ≥ 4.5:1, motion durations/curves from the tokens, and `prefers-reduced-motion` disables breathing/caret/transitions; layout stays usable at ≥ 768 px and keyboard navigation reaches gate, composer, cards, rail and debug controls.
- [ ] PC-5: The shell reserves a voice entry point (disabled call control with an accessible "coming with the voice workstream" label, a `VoiceSlot` seam and a reserved unlinked placeholder route) with no microphone permission, no STT/TTS and no network call.
- [ ] PC-6: Sending a message calls `POST /chat/stream` without `session_id` via a streaming `fetch` reader; the opening `turn` frame captures `turn_id`/`session_id`/`thread_id`/`conversation_id`/`run_id`; frames `thinking`, `text`, `tool_start`, `tool_done`, `ask_user`, `consent_requested`, `done` and `error` render the turn in order, and an `ask_user` question is not duplicated by the `done` frame's `final_message`.
- [ ] PC-7: Tool cards show tool name, running/success/error state, duration and expandable output/error; a `tool_done` resolves the matching card by `tool_call_id` without recreating other parts; an orphan result is dropped and an unmatched call stays unresolved.
- [ ] PC-8: Consent cards render the exact `CONSENT_OPTIONS` labels in order (`approve`, `approve for this session`, `deny`), never approve automatically, freeze after one answer, send the clicked label verbatim as the next chat message, and a pending consent on load (`GET /conversation/pending-consent`) is rehydrated as an answerable card (404 = no card, 401 = gate).
- [ ] PC-9: An `ask_user` card shows its options as chips and leaves the composer usable for a free-text answer; an answered card is marked and no longer accepts taps.
- [ ] PC-10: A terminal `error` frame or HTTP failure renders an inline error part with the code and message and an explicit Retry; no request is retried automatically.
- [ ] PC-11: A transport cut keeps the partial turn, marks it disconnected and offers Reconnect, which calls `GET /chat/stream/resume?turn_id=<turn>&after=<lastSeq>` (never re-POSTs and never resends the user message), replays then tails the same turn with monotonic `seq`, and refetches the conversation after settlement.
- [ ] PC-12: Answers render the shipped markdown subset (paragraphs, single-newline breaks, `#`–`###` headings, lists, blockquote, fenced code with language label, inline code, bold/italic, `http`/`https`/`mailto` links only) through DOM text nodes — no untrusted `innerHTML`; an unterminated fence or emphasis stays literal; code blocks scroll horizontally and can be copied.
- [ ] PC-13: Agent status shows thinking/running tool/error clearly; hidden activity is surfaced subtly (provenance badge on non-main turns and an optional read-only active-thread chip from `GET /debug/threads?state=active`), failing silently when the debug API is unavailable.
- [ ] PC-14: The client contains no policy (ADR-0032): it sends exactly the owner's clicked consent label, never decides permissions, never auto-approves and never mutates debug data.
- [ ] PC-15: The debug panel lists hidden threads from `GET /debug/threads` with `q`/`kind`/`state` filters and `limit`/`before` pagination; every `kind` (`main`, `topic`, `goal`, `background`, `legacy`) and `state` is filterable; search covers title, summary and message content as the server provides; 401/404/empty/loading/error states are explicit.
- [ ] PC-16: A thread detail (`GET /debug/threads/{id}`) shows summary, metadata, newest-first runs and the paginated internal transcript, including hidden `goal`/`background` transcripts, with links to each run.
- [ ] PC-17: A run detail (`GET /debug/runs/{id}`, `GET /debug/runs/{id}/events`) shows run status, stop reason, tokens, latency and error, and an ordered timeline for every `DebugEventType` (context manifest with truncation drop reasons, prompt, model response, tool start/done with args/output/error/duration, consent requested/resolved, thread routed, thread summary updated, error, run started/finished), a raw JSON payload viewer with copy, client-side event-type/text filters, and a live tail via `after_seq`/`next_after_seq` only while the run is `running`; deep links address thread and run; the retention window is stated; no control or request mutates data.
- [ ] PC-18: Tests and docs move with the code: frontend unit/component tests, Python contract tests (served route/assets, token keys, consent labels mirrored from `access.py`, token values mirrored from `tokens.dart`, no untrusted `innerHTML`, voice placeholder, read-only debug), the browser demo `tests/app/demo/web-console.mjs` + server walking AC-1..AC-18, the `web` CI job (per Q5), an ADR, `docs/design/web-console.md`, `docs/specs/architecture.md` and `CONTEXT.md` terms.

## Premises

Measured on 2026-12-30 from this worktree (`feat-290-web-console` at `a87165a`, after PR #289);
every command is read-only.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | There is no frontend toolchain or web source directory in the repo or CI. | `ls package.json; ls web 2>&1; grep -c "node\|npm" .github/workflows/ci.yml` | `ls: cannot access 'package.json': No such file or directory`; `ls: cannot access 'web': No such file or directory`; `0` | Confirmed |
| P2 | CI runs eight jobs and none is a web/frontend job. | `grep -n "name: .*(" .github/workflows/ci.yml` | `14:Tests (pytest)`, `31:Lint (ruff)`, `48:Typecheck (mypy)`, `65:Coverage (pytest-cov)`, `82:Boundaries (import-linter)`, `99:Guards (map, design, model, compose)`, `124:Mobile (analyze, test, apk)`, `168:build` (name lines) | Confirmed |
| P3 | Existing web assets are two self-contained HTML pages mounted at `/ui`, no build step. | `wc -l src/cortex/api/static/index.html src/cortex/api/static/admin.html; grep -n "static_dir\|app.mount" src/cortex/api/main.py` | `635 index.html`; `1311 admin.html`; `129:static_dir = Path(__file__).resolve().parent / "static"`; `131:app.mount("/ui", NoCacheStaticFiles(directory=static_dir, html=True), name="ui")` | Confirmed |
| P4 | The legacy `/ui` page still creates/uses sessions and has no conversation, resume or consent handling. | `grep -n "sessions\|conversation\|resume\|consent" src/cortex/api/static/index.html` | `533: ... api("/sessions/" + LS.session)`; `534: const res = await api("/sessions", { method: "POST" })`; `604: ... api("/sessions/" + LS.session)` — no `conversation`, `resume` or `consent` match | Confirmed |
| P5 | The two web pages use a cool palette different from the mobile warm design tokens. | `grep -n "\-\-bg:\|\-\-accent:" src/cortex/api/static/index.html src/cortex/api/static/admin.html; grep -n "canvas: Color\|accent: Color" mobile/lib/design/tokens.dart \| head -4` | `index.html:9 --bg: #0b0e13`, `:14 --accent: #5eead4`; `admin.html:9 --bg: #0b0e13`, `:15 --accent: #5eead4`; `tokens.dart:62 canvas: Color(0xFF12100F)`, `:69 accent: Color(0xFFE0867B)` | Confirmed |
| P6 | Mobile design tokens define dark and light ramps, spacing, radii, type, elevation and motion, enforced by a design-system test. | `grep -n "class CortexColors\|class CortexSpace\|class CortexRadius\|class CortexType\|class CortexMotion" mobile/lib/design/tokens.dart; grep -n "no-magic-numbers\|contrast in both themes" docs/specs/mobile-app.md \| head -3` | `class CortexColors`, `CortexSpace`, `CortexRadius`, `CortexElevation`, `CortexMotion`, `CortexType` at their declarations; `mobile-app.md:472 design_system_test.dart ... contrast in both themes, token ordering, the no-magic-numbers scan` | Confirmed |
| P7 | Auth is a single bearer API token from the `Authorization` header; no cookie exists anywhere in the API. | `grep -n "TOKEN_HEADER" src/cortex/api/auth.py; grep -rn "cookie" src/cortex/api \| wc -l` | `17:TOKEN_HEADER = APIKeyHeader(name="Authorization", auto_error=False)`; `0` | Confirmed |
| P8 | CORS is open to every origin with credentials enabled. | `grep -n "allow_origins\|allow_credentials" src/cortex/api/main.py` | `86: allow_origins=["*"],  # Configure appropriately for production`; `87: allow_credentials=True` | Confirmed |
| P9 | The sessionless read model and pending-consent route exist. | `grep -n '"/conversation' src/cortex/api/routes/conversation.py` | `32:"/conversation",`; `195:"/conversation/pending-consent",` | Confirmed |
| P10 | The read-only debug API exposes four GET routes with bearer auth and no mutating method. | `grep -n '@router.get' -A 1 src/cortex/api/routes/debug.py \| grep '"/'; grep -c "def test_" tests/unit/api/test_debug_routes.py` | `180:"/threads",`; `222:"/threads/{thread_id}",`; `286:"/runs/{run_id}",`; `317:"/runs/{run_id}/events",`; `10` tests | Confirmed |
| P11 | The SSE wire contract emits eight event names plus the opening `turn` frame with additive ids; resume is `GET /chat/stream/resume` with `turn_id` and `after`. | `grep -n 'return "thinking"\|return "text"\|return "tool_start"\|return "tool_done"\|return "ask_user"\|return "consent_requested"\|return "done"\|return "error"' src/cortex/execution/turns.py; grep -n "turn_id\|conversation_id\|thread_id\|run_id" src/cortex/execution/turns.py \| sed -n 1,6p` | `79 thinking`, `81 text`, `83 tool_start`, `88 tool_done`, `97 ask_user`, `102 consent_requested`, `109 done`, `115 error`; `59:turn_id`, `62:conversation_id`, `63:thread_id`, `64:run_id` | Confirmed |
| P12 | Consent labels are fixed in Python, mirrored in mobile, and pinned by a Dart test that reads the Python module. | `sed -n 209,213p src/cortex/shared/access.py; grep -n "access.py" mobile/test/consent_options_test.dart \| head -2` | `CONSENT_OPTIONS: tuple[str, ...] = (` `"approve",` `"approve for this session",` `"deny",` `)`; `25: final python = File('../src/cortex/shared/access.py');` | Confirmed |
| P13 | The mobile client already defines the turn-part, markdown, consent-label and resume behaviour the web console must match. | `grep -n "GET /chat/stream/resume\|the same subset\|consentOptions" docs/specs/mobile-app.md mobile/lib/src/ui/chat/parts.dart \| head -6` | `mobile-app.md:25 GET /chat/stream/resume contract`; `:192 the same subset the web client renders (renderMarkdown in src/cortex/api/static/index.html)`; `parts.dart:351 /// them; [consentOptions] is only the fallback...`; `:397 for (final option in part.options.isEmpty ? consentOptions : part.options)` | Confirmed |
| P14 | The markdown renderer shared with the mobile subset lives in the legacy web page. | `grep -n "function renderMarkdown\|renderMarkdown(" src/cortex/api/static/index.html` | `245:function renderMarkdown(text) {`; `361: curTextEl.innerHTML = renderMarkdown(clean);`; `447: el.innerHTML = renderMarkdown(m.content);` | Confirmed |
| P15 | Debug events use twelve fixed event types and default retention of 7 days (debug) and 30 days (hidden transcripts). | `grep -n "RUN_STARTED\|RUN_FINISHED\|CONTEXT_ASSEMBLED\|PROMPT = \|MODEL_RESPONSE" src/cortex/observability/models.py; grep -n "default=" src/cortex/config/observability.py` | `models.py:41 RUN_STARTED`, `:44 PROMPT`, `:45 MODEL_RESPONSE`, `:52 RUN_FINISHED`; `observability.py:23 default=30,` (hidden transcript), `:29 default=7,` (debug events) | Confirmed |
| P16 | No server-side voice or websocket surface exists; voice is device-only in the mobile app. | `grep -rn "WebSocket\|websocket\|/voice" src/cortex/api src/cortex/execution \| wc -l`; `grep -n "no server route" docs/specs/mobile-app.md \| head -2` | `0`; `mobile-app.md:397 ... no Dart package and no server route, schema or SSE frame changes` | Confirmed |
| P17 | The image ships whatever is under `src/` and the package root is `src/cortex`, so committed static assets need no new build step in Docker. | `grep -n "COPY src\|packages =" Dockerfile pyproject.toml` | `Dockerfile:29:COPY src/ ./src/`; `pyproject.toml:47:packages = ["src/cortex"]` | Confirmed |
| P18 | A dependency-free headless-Chromium demo precedent exists (Node built-ins only) and Node 22 / npm 9 exist on the dev host. | `grep -n "^import" tests/app/demo/admin-panel.mjs; node --version; npm --version` | `node:assert/strict, node:child_process, node:crypto, node:fs, node:net, node:os, node:path, node:url`; `v22.22.1`; `9.2.0` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Console session` (browser: token gate → authenticated → token rejected) | yes — starts empty, authenticates, can be cleared or rejected | required, see [Console session](#console-session) |
| `Turn` (client view of one streamed chat turn) | yes — from send through streaming/resuming to a terminal or halting state | required, see [Turn](#turn) |
| `Consent card` (client view of one consent request) | yes — pending → answered, or closed when expired/absent | required, see [Consent card](#consent-card) |
| `Debug inspection` (thread list → thread detail → run timeline → live tail) | yes — selection and polling change over time | required, see [Debug inspection](#debug-inspection) |
| `Conversation`, `Thread`, `Run`, `Debug event`, `Pending consent` (server) | existing lifecycles, unchanged by this feature | owned by `docs/specs/sessionless-conversation.md`, referenced only |
| `Voice entry point` | no — static disabled control with a reserved seam | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `GET /console` | route | design-time — static SPA mount + fallback in `cortex.api.main` | planned phase 6 |
| `GET /conversation` | route | `cortex.api.routes.conversation.read_conversation` | `src/cortex/api/routes/conversation.py:31` |
| `GET /conversation/pending-consent` | route | `cortex.api.routes.conversation.read_conversation_pending_consent` | `src/cortex/api/routes/conversation.py:194` |
| `POST /chat/stream` | route | `cortex.api.routes.chat.chat_stream` | `src/cortex/api/routes/chat.py` |
| `GET /chat/stream/resume` | route | `cortex.api.routes.chat.chat_stream_resume` | `src/cortex/api/routes/chat.py:204` |
| `GET /debug/threads` | route | `cortex.api.routes.debug.list_debug_threads` | `src/cortex/api/routes/debug.py:179` |
| `GET /debug/threads/{thread_id}` | route | `cortex.api.routes.debug.get_debug_thread` | `src/cortex/api/routes/debug.py:221` |
| `GET /debug/runs/{run_id}` | route | `cortex.api.routes.debug.get_debug_run` | `src/cortex/api/routes/debug.py:285` |
| `GET /debug/runs/{run_id}/events` | route | `cortex.api.routes.debug.get_debug_run_events` | `src/cortex/api/routes/debug.py:316` |
| `Web console shell` | component | design-time — `web/` app shell + token gate + rail + voice slot | planned phase 6 |
| `Conversation view` | component | design-time — history pager, turn list, composer | planned phase 6 |
| `Turn view` | component | design-time — parts: reasoning, text, tool card, ask_user card, consent card, error | planned phase 6 |
| `Markdown renderer` | component | design-time — pure TS parser, same subset as `renderMarkdown` | planned phase 6 |
| `SSE reader` | symbol | design-time — `fetch` stream parser with `id:`/`event:`/`data:` and cursor | planned phase 6 |
| `Debug panel` | component | design-time — thread list, thread detail, run timeline, payload viewer | planned phase 6 |
| `VoiceSlot` | component | design-time — disabled call affordance and reserved route seam | planned phase 6 |
| `CortexColors` / `CortexSpace` / `CortexRadius` / `CortexType` / `CortexMotion` | entity | `mobile/lib/design/tokens.dart` (single token source) | `mobile/lib/design/tokens.dart` |
| `renderMarkdown` | symbol | `src/cortex/api/static/index.html` (web markdown subset reference) | `src/cortex/api/static/index.html:245` |
| `CONSENT_OPTIONS` | symbol | `cortex.shared.access.CONSENT_OPTIONS` | `src/cortex/shared/access.py:209` |
| `DebugEventType` | entity | `cortex.observability.models.DebugEventType` | `src/cortex/observability/models.py:38` |
| `Flutter mobile client` | external | existing client, unchanged by this feature | `mobile/lib/` |
| `Chromium (headless)` | external | browser driving the demo via DevTools protocol | `tests/app/demo/admin-panel.mjs` |

### Flow

Console shell, chat and debug read model:

```mermaid
flowchart LR
  Browser[Browser / web console SPA] -->|GET /console| Static[FastAPI static mount]
  Static --> Shell[Shell: token gate + rail]
  Shell -->|GET /conversation| Conv[Conversation view]
  Shell -->|GET /conversation/pending-consent| Conv
  Conv -->|POST /chat/stream, no session_id| Chat[API chat stream]
  Conv -->|GET /chat/stream/resume turn_id+after| Chat
  Shell -->|rail| Debug[Debug panel]
  Debug -->|GET /debug/threads| DebugAPI[Debug API read-only]
  DebugAPI -->|GET /debug/threads/id| Thread[Thread detail]
  Thread -->|GET /debug/runs/id| Run[Run detail]
  Run -->|GET /debug/runs/id/events after_seq| Timeline[Timeline + payload viewer]
  Shell --> Voice[VoiceSlot: disabled placeholder]
```

### Sequence

Authenticated turn, consent and reconnect:

```mermaid
sequenceDiagram
  autonumber
  participant U as Owner (browser)
  participant C as Web console (API)
  participant API as FastAPI
  participant D as Debug API

  U->>API: GET /console
  API-->>C: shell index.html + CSP (no data, no token)
  U->>C: enter bearer token
  C->>API: GET /conversation (Authorization: Bearer)
  alt token rejected
    API-->>C: 401 unauthorized
    C-->>U: stay on token gate, keep loaded state
  else token accepted
    API-->>C: conversation + visible turns + next_before
    C->>API: GET /conversation/pending-consent
    API-->>C: 200 pending consent shape or 404
  end
  U->>C: send message
  C->>API: POST /chat/stream {message} (no session_id)
  API-->>C: SSE id:1 turn {turn_id, session_id, thread_id, conversation_id, run_id}
  API-->>C: SSE thinking / text / tool_start / tool_done
  alt consent required
    API-->>C: SSE consent_requested {tool_name, question, options}
    U->>C: click exact label (approve | approve for this session | deny)
    C->>API: POST /chat/stream {message: label}
  else transport cut
    C->>API: GET /chat/stream/resume?turn_id=&after=<lastSeq>
    API-->>C: replay seq > lastSeq then live
  else normal completion
    API-->>C: SSE done {final_message, tool_calls, iterations}
  end
  C->>API: GET /conversation (refresh truth)
  U->>C: open debug panel (/console/debug)
  C->>D: GET /debug/threads?q=&kind=&state=
  D-->>C: threads page
  C->>D: GET /debug/threads/{id}
  D-->>C: thread + runs + internal messages
  C->>D: GET /debug/runs/{id} and /events?after_seq=
  D-->>C: run + ordered events; next_after_seq while running
```

Reconciled with the phase-3 architecture: the shell comes from `GET /console` (unauthenticated,
CSP, no data) and every data call carries the bearer token read from `cortex.console.token`; the
debug endpoints are the shipped read-only routes.

### State machines

#### Console session

```mermaid
stateDiagram-v2
  %% Console session (browser)
  [*] --> TokenGate : open console, no stored token
  TokenGate --> Validating : submit token
  Validating --> TokenGate : 401 / network error, show message
  Validating --> Authenticated : GET /conversation 200
  Authenticated --> TokenGate : Forget token / 401 from any call
  Authenticated --> Authenticated : reconnect / resume
  TokenGate --> [*] : never wipe loaded conversation on 401 of history
```

#### Turn

```mermaid
stateDiagram-v2
  %% Turn (client view)
  [*] --> Idle : conversation loaded
  Idle --> Streaming : POST /chat/stream, opening turn frame
  Streaming --> Streaming : thinking | text | tool_start | tool_done
  Streaming --> ConsentPending : consent_requested
  Streaming --> AskUserPending : ask_user
  Streaming --> Complete : done
  Streaming --> Errored : error frame or HTTP failure
  Streaming --> Disconnected : transport cut
  Disconnected --> Resuming : Reconnect clicked (GET resume with after)
  Resuming --> Streaming : replay frames > after
  Resuming --> Complete : terminal frame in replay
  Resuming --> Errored : terminal error
  ConsentPending --> Answered : exact label sent as next message
  AskUserPending --> Answered : option chip or free-text sent
  Retrieved --> Complete : done cannot re-answer the card
  Errored --> [*] : Retry only on explicit click
  Complete --> [*]
  Answered --> [*]
```

#### Consent card

```mermaid
stateDiagram-v2
  %% Consent card
  [*] --> Pending : consent_requested frame or pending-consent on load
  Pending --> Answered : owner clicks one of the exact CONSENT_OPTIONS
  Pending --> Closed : pending consent 404 (expired) on recheck
  Answered --> Answered : frozen, taps ignored
  Closed --> [*]
  Answered --> [*]
```

#### Debug inspection

```mermaid
stateDiagram-v2
  %% Debug inspection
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

## Implementation decisions

- **D1 — Dedicated SPA over Flutter web (owner Q1).** Recommended: a dedicated SPA (Vite +
  TypeScript + React, no third-party UI kit) in `web/`, built to static assets and served by
  FastAPI; the alternative (Flutter web reusing `mobile/` widgets) and a no-build vanilla variant
  are the owner's options. Reasons for the recommendation: native DOM accessibility, keyboard
  handling, text selection, copy, tables and a JSON payload viewer for the debug panel; a debug
  panel over a canvas-rendered Flutter web is the wrong tool; Flutter web adds a heavy runtime for
  a text-and-data console. The cost — a second token mirror and a Node toolchain — is bounded by a
  contract test and the `web` CI job (D17).
- **D2 — Served by the existing FastAPI app at `/console` (owner Q2).** The built bundle lives
  under `src/cortex/api/static/console/`, mounted by a new mount/route in `cortex.api.main` with a
  SPA fallback to `index.html`; the shell is unauthenticated (like `/ui` and `/admin`), carries no
  data and no token, and `Dockerfile` ships it through the existing `COPY src/ ./src/` (no new
  build stage, no runtime Node). `/ui` and `/admin` are untouched.
- **D3 — Browser auth with the existing bearer token (owner Q2).** The token is entered once in a
  gate, stored in `localStorage` under `cortex.console.token` (distinct from `/ui`'s `cortex.token`
  and `/admin`'s `cortex.admin.token`), and sent as `Authorization: Bearer <token>` on every call.
  A 401 anywhere returns to the gate with an explicit message without clearing the loaded
  conversation; "Forget token" clears only the token. No cookie/CSRF surface is added in v1; the
  cookie option in Q2 is the documented upgrade when the console is exposed beyond
  loopback/LAN. Mitigations: strict `Content-Security-Policy` on the shell response
  (`default-src 'self'`), no `innerHTML` of untrusted content, no token in URLs or logs, HTTPS
  recommended for non-LAN.
- **D4 — One conversation, no session list.** History comes from `GET /conversation?limit=&before=`
  (default 50, max 200) preserving the server's `(thread_id, run_id)` turn grouping; the console
  never calls `POST /sessions` and never sends `session_id` on chat or resume. `next_before`
  drives "load older" on scroll-up; a turn with `thread_kind != "main"` carries a quiet provenance
  badge (e.g. `goal`, `topic`, `legacy`) — the only session-like word that appears is a badge,
  never a list or picker.
- **D5 — Streaming SSE over `fetch`.** `POST /chat/stream` is sent with `Accept:
  text/event-stream` and read as a `ReadableStream` (EventSource cannot POST or set
  `Authorization`); the reader parses `id:`, `event:`, `data:` frames with multi-line data and
  preserves the server `seq` (starting at 1). The opening `turn` frame captures the turn's
  identifiers; the shipped frame names and payloads are consumed verbatim (no client-side rename
  table). Any unknown frame name is ignored without breaking the stream.
- **D6 — Turn part model (parity with mobile).** Parts are immutable records updated in place by
  id: `ReasoningPart`, `TextPart`, `ToolPart` (name, call id, running/success/error, duration,
  output/error), `AskUserPart` (question, options, answered), `ConsentPart` (tool name, question,
  options, answered label), `ErrorPart` (message, code, retryable). `tool_done` resolves the
  matching `ToolPart` by `tool_call_id`; an orphan result is dropped; an unmatched call stays
  unresolved. `done`'s `final_message` never duplicates an `ask_user` question already rendered.
- **D7 — Consent cards obey the exact-label rule.** The console mirrors `CONSENT_OPTIONS` from
  `src/cortex/shared/access.py` in order (`approve`, `approve for this session`, `deny`); a
  contract test reads the Python module and fails on any difference. Clicking a label sends that
  exact label verbatim as the next message (`POST /chat/stream` without `session_id`); the server's
  consent routing resolves the owning thread. The card freezes and marks the chosen label after
  one click; nothing auto-approves, no modal steals focus, the card is never removed.
  `GET /conversation/pending-consent` on load (and after a resume settles) rehydrates the earliest
  answerable pending consent as a card; a 404 means no card; a 401 goes to the gate.
- **D8 — `ask_user` cards.** Options render as chips with their exact labels; the composer stays
  active so a free-text answer is possible; a click or send sends the answer as the next message
  and freezes the card (answers are sent once). The question text shown is the frame's `question`.
- **D9 — Errors and retry.** A terminal `error` frame (message + `code`) or a failed request
  renders an inline `ErrorPart` in place, never a browser alert; Retry is an explicit click on
  that part, and a terminal error never retries by itself. A disconnected turn offers Reconnect
  instead and never re-sends the user message.
- **D10 — Markdown subset, safely rendered.** A pure TypeScript parser implements the exact subset
  of `renderMarkdown` / `mobile/lib/src/ui/chat/markdown.dart`: paragraphs (single newline = break),
  `#`–`###` headings, `-`/`*` lists, ordered lists, blockquotes, fenced code with a language
  label, inline code (not parsed for emphasis/links), bold/italic, links only for `http`,
  `https`, `mailto` (anything else renders as label text). Output is built from DOM text nodes and
  fixed elements — no `innerHTML` of model or debug content. The parser accepts every prefix
  (unterminated fence = code to end, unterminated emphasis/backtick stays literal); code blocks
  scroll horizontally and have a Copy control. Shared fixtures pin parity with the shipped
  renderers.
- **D11 — Design tokens from one source, dark-first.** `mobile/lib/design/tokens.dart` is the
  single colour/space/radius/type/motion source (owner Q3): the recommended direction adopts its
  warm dark ramp (canvas `#12100F`, surface `#1B1817`, raised `#241F1E`, outline `#3A3230`, text
  `#F5EFEA`/`#C4B7B0`/`#9A8E86`, accent `#E0867B`/`#F0A197`/`#38221F`, success `#6DC79A`, warning
  `#E7B75B`, danger `#EC7A72`) and light ramp composed from the same roles. `tokens.dart` may be
  extended (new roles only, no renames) and a CSS custom-property stylesheet mirrors every value; a
  contract test reads `tokens.dart` and fails on any drift. Every text role clears 4.5:1 on canvas,
  surface and raised surface in both themes (asserted by a test like the mobile one). Motion uses
  `CortexMotion` durations/curves; `prefers-reduced-motion: reduce` disables the mascot breath, the
  streaming caret blink, transitions and enter animations. "Wow but professional" is concrete:
  warm graphite surfaces, the salmon accent reserved for Cortex's presence/actions (breathing
  mascot idle/acting/thinking/error), hairline borders and surface contrast instead of
  glows/gradients/glassmorphism, a strict type scale, a ~760 px reading column, raised cards with
  monospace detail, and a debug panel that reads like a precise instrument (dense monospace,
  timestamps, tabular numbers, no decoration). Phase 2 reviews the concrete mockup; phase 5 owns
  the final token table.
- **D12 — Shell, layout and input.** Desktop-first shell: top bar (brand + mascot + agent status,
  voice slot, theme toggle, token menu), left rail (Conversation / Debug), main pane (chat or
  debug master-detail), composer pinned at the bottom. Responsive down to tablet width (≥ 768 px):
  the rail collapses to icons and debug detail stacks. Keyboard: Enter sends, Shift+Enter inserts a
  newline, Escape closes a payload/detail panel; visible focus ring on every control; the reading
  column stays comfortable on wide screens.
- **D13 — Debug panel (read-only) over the shipped API (owner Q4).** A dedicated route
  `/console/debug` with deep links `/console/debug/threads/:threadId?run=:runId`, reached from the
  rail and from a small "inspect" affordance on turns; chat remains clean by default. Threads list
  calls `GET /debug/threads` with `q`, `kind`, `state`, `limit` (default 50, max 200), `before`
  (load older via `next_before`); thread detail calls `GET /debug/threads/{thread_id}` (summary,
  metadata, newest-first runs, paginated internal transcript including hidden `goal`/`background`);
  run detail calls `GET /debug/runs/{run_id}` and `GET /debug/runs/{run_id}/events?after_seq=&limit=`
  (500 default, 2000 max). The timeline renders a typed summary row for every `DebugEventType`
  (`context_assembled` shows the block manifest and every truncation `drop_reason`; `prompt` the
  messages/model/tools; `model_response` the decision/text/usage/latency/model; `tool_start`/
  `tool_done` the arguments/output/error/duration; consent, routing, summary-updated, error,
  run-start/finish as labelled rows) plus a raw JSON payload viewer (collapsible, copy). Filters:
  event type chips and case-insensitive text across payloads, client-side. Live tail: poll events
  with `after_seq=next_after_seq` (1–2 s, only while the run status is `running` and the document
  is visible), stopping on any terminal status. The panel shows the retention notice (debug events
  default 7 days, hidden transcripts 30 days) and explicit loading/empty/error/404/401 states; it
  issues GETs only and exposes no replay, re-run, edit or delete control.
- **D14 — Agent status and hidden activity.** The live stream drives the clear status
  (thinking, running tool, waiting for consent/answer, error); a subtle "hidden activity" chip
  polls `GET /debug/threads?state=active&limit=20` every 5 s while authenticated and visible and
  hides silently on any failure; non-main turns carry their provenance badge. No new endpoint and
  no second conversation surface.
- **D15 — Voice entry point reserved (owner Q6).** A `VoiceSlot` in the top bar renders a disabled
  call button with an accessible label ("Voice call — coming with the voice workstream"), no
  microphone permission request, no network call; a `/console/voice` placeholder route is reserved
  but unlinked (renders a short "coming soon" notice if navigated). The seam is documented for the
  separate voice feature; no STT/TTS or transport is implemented here.
- **D16 — No policy in the client (ADR-0032).** The console sends exactly what the owner clicked
  (including the verbatim consent label), never evaluates tool permission, never pre-approves,
  never decides routing, and never mutates debug data. It adds no server route beyond serving the
  static app (and the optional cookie exchange only if Q2 chooses option B).
- **D17 — Delivery, tests and CI (owner Q5).** Frontend source in `web/` (Vite + TypeScript),
  built assets committed under `src/cortex/api/static/console/` and verified by CI (`npm run build`
  + `git diff --exit-code`); a new CI job `web` (Node 22: `npm ci`, `tsc --noEmit`, unit/component
  tests, build + diff check). Unit/component tests with Vitest (+ Testing Library/jsdom) cover the
  SSE reader, resume cursor, turn reducer, marks, consent labels, markdown parity and debug
  formatting. Python contract tests live in `tests/unit/api/test_web_console_contract.py`. The
  browser demo `tests/app/demo/web-console.mjs` + `tests/app/demo/web-console-server.py` follows
  the dependency-free CDP precedent (`admin-panel.mjs`), boots the real `create_api_app` with a
  fake pool/scripted reasoner, drives headless Chromium through AC-1..AC-18 and exits 0 only when
  all hold. Docs: ADR (next free number), `docs/design/web-console.md`, `docs/specs/architecture.md`
  (API surface/deployment), `CONTEXT.md` glossary terms (Web console, Debug panel, Turn view).
- **D18 — No storage change.** No migration, no new table and no change to the conversation/debug
  wire contracts; the feature is read-only on the debug API and additive on the static serving
  surface only.

## System Architecture

Classification: new static serving surface (`GET /console`) plus a new non-Python client package
(`web/`) consuming existing HTTP routes. No new `cortex.*` module, no new Python edge, no database
table, no migration, no change to the conversation/chat/debug contracts. Branch of
`modular-monolith`: **FEATURE** on the existing monolith (fitness function in `pyproject.toml`
`[tool.importlinter]`, tests in `tests/unit/test_module_boundaries.py`).

### Module map

`+` marks a new package, `~` a changed interface/data/edge, `-` removed; unchanged dependencies
are named without a marker.

| Module | Bounded context (`CONTEXT.md`) | Published interface | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| `api` (`cortex.api`) `~` | Route layer | existing routes unchanged (sessionless conversation, chat stream/resume, read-only debug, sessions/goals/notifications/admin); adds `GET /console` shell + `/console/<asset>` static surface with CSP (`cortex.api.static_console`, mounted from `cortex.api.main`) | static asset files under `src/cortex/api/static/console/` (image content; no table) | `execution`, `sessions`, `observability`, `interaction`, `shared`, `tools` (all unchanged) | — |
| `web` (`web/`, non-Python client package) `+` | Web console client — Web console · Turn view · Debug panel | static bundle `src/cortex/api/static/console/index.html` + hashed assets; HTTP client over the documented routes only | browser storage `localStorage` keys `cortex.console.token`, `cortex.console.theme` (no server table) | HTTP API only (not an import edge; no Python import) | — |
| `sessions` (`cortex.sessions`) | Conversation · Thread · Message | unchanged (`ConversationRepository`, `ThreadRepository`, `ConversationReadModel`) | `conversations`, `sessions`, `messages` | `db`, `shared` | — |
| `observability` (`cortex.observability`) | Observability & Debug — Run · Debug event | unchanged (`ObservabilityService`, `RunRepository`, `DebugEventRepository`) | `runs`, `debug_events` | `db`, `config`, `shared` | — |
| `execution` (`cortex.execution`) | Agentic Loop · Turn buffer · Thread routing | unchanged (`ExecutionModule`, `TurnBuffer`) | process-memory turn buffer | `agentic`, `sessions`, `goals`, `observability`, `trace` | `goal.*` (existing) |

Changed edges (a diff on `architecture.md` § module map): **none in Python**. `api` keeps its
existing imports and gains only an internal helper module (`cortex.api.static_console`) for the
`/console` mount and CSP header. `web/` is a separate client package, not a `cortex.*` module and
not an import-linter group; its only dependency on the server is HTTP.

```mermaid
flowchart LR
  web["web/ console client (non-Python)"] -->|HTTP only| api["api"]
  api --> execution
  api --> sessions
  api --> observability
  api --> interaction
  api --> shared
  execution --> agentic
  execution --> sessions
  execution --> goals
  execution --> observability
  observability --> db
  observability --> config
  sessions --> db
  agentic --> sessions
```

### Endpoint contracts

```text
GET /console
  Auth: none (static shell carries no data and no token, like /ui and /admin)
  Response 200: text/html; charset=utf-8 — src/cortex/api/static/console/index.html
                headers: Content-Security-Policy: default-src 'self'; script-src 'self';
                         style-src 'self'; img-src 'self' data:; connect-src 'self';
                         object-src 'none'; base-uri 'none'; frame-ancestors 'none'
                         Cache-Control: no-cache (same pattern as NoCacheStaticFiles on /ui)
  Behaviour: static mount at /console; GET requests whose path has no file extension and
             accepts text/html fall back to index.html so client routes
             /console/debug, /console/debug/threads/:id and /console/voice resolve;
             missing asset paths answer 404 (never the shell).
  Errors: 404 — asset missing

GET /console/<asset>
  Auth: none
  Response 200: static file from src/cortex/api/static/console/ with the same CSP header
  Errors: 404 — asset missing; 405 — non-GET method

Consumed contracts (existing, UNCHANGED — source of truth: docs/specs/sessionless-conversation.md
§ Endpoint contracts; not restated here):
  GET  /conversation?limit=&before=                 401, 422
  GET  /conversation/pending-consent                401, 404 (no pending consent)
  POST /chat/stream  {message, mode?, max_iterations?, stream?}  401, 422, 500; SSE frames
       id:<seq> turn | thinking | text | tool_start | tool_done | ask_user | consent_requested |
       done | error; console sends no session_id
  GET  /chat/stream/resume?turn_id=&after=          401, 404 (no_resumable_turn), 422
  GET  /debug/threads?q=&kind=&state=&limit=&before=           401, 422
  GET  /debug/threads/{thread_id}?limit=&before=               401, 404, 422
  GET  /debug/runs/{run_id}                                    401, 404
  GET  /debug/runs/{run_id}/events?after_seq=&limit=           401, 404, 422

Not called by the console (read-only / single-conversation boundary): POST /sessions,
GET /sessions*, /sessions/{id}/*, POST /chat, /goals*, /minions*, /admin*, /notifications*,
/chat/stream/resume with session_id, and any mutating method on /debug/*.
```

### Client storage contract

```text
No new or modified database table; no migration. Server stored data stays owned by the existing
modules (conversations, sessions, messages, runs, debug_events) and is read only through the
contracts above.

localStorage["cortex.console.token"] = raw bearer API token
       distinct from /ui ("cortex.token") and /admin ("cortex.admin.token"); cleared only by
       "Forget token"; never sent to another origin, never in a URL, never logged
localStorage["cortex.console.theme"] = "dark" | "light"
       missing or unknown value resolves "dark" (mirrors mobile cortex.theme_mode rules)
No other persistent client storage (no sessionStorage, IndexedDB, cookie or cache): the
conversation, threads, runs and events are always refetched from the server; a 401 returns to the
token gate without clearing the in-memory conversation.
```

### System invariants

The seven laws of the module map, then the domain laws of the console. `Negation → test` is the
exact query/assertion that must fail when the law breaks. `Verified in` names Python test nodeids
(the harness's `check_traceability.py` resolves `*.py` tests); the Vitest tests that exercise the
client behaviour are listed in `## Traceability` and asserted to exist by
`test_the_acceptance_criterion_names_a_web_test_that_exists`. Tests are written in phase 6 and are
the contract those phases must satisfy.

| ID | Invariant (law) | Negation → test | Verified in |
|---|---|---|---|
| N-1 | **Law 1** — one module, one bounded context: no new `cortex.*` module; `web/` is a client package, not a Python module | a new `cortex.*` package, or `web/` imported by Python | `tests/unit/api/test_web_console_contract.py::test_web_console_adds_no_cortex_module_or_python_import` |
| N-2 | **Law 2** — published interface only: `api` adds only the static `/console` mount/CSP and keeps its existing route doors | `api` importing a private submodule such as `cortex.sessions.repository` | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package` |
| N-3 | **Law 3** — data ownership: no new table, no cross-module table write, no migration | a new migration file or a console feature touching another module's table | `tests/unit/api/test_web_console_contract.py::test_no_migration_and_wire_contracts_unchanged` |
| N-4 | **Law 4** — acyclic graph: no Python edge added; `api` stays in group 2 down to `observability`/`sessions` | `lint-imports` red on a cycle or an upward edge | `tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list` |
| N-5 | **Law 5** — call for an answer, event for a reaction: the console reads by HTTP call only; no new bus event | conversation or debug data flowing on the event bus or a new subscription added | `tests/unit/api/test_web_console_contract.py::test_console_consumes_http_only_and_adds_no_bus_event` |
| N-6 | **Law 6** — thin shared kernel: `shared/` gains no console/token type and imports no module | `cortex.shared` importing a module or a console token in `shared` | `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module` |
| N-7 | **Law 7** — tested through the published interface: contract tests read public files/routes, frontend tests drive components through a fake HTTP client, never private internals | a test importing a protected Python submodule or Vite/private frontend internals | `tests/unit/test_module_boundaries.py::test_observability_internals_are_private_to_observability` |
| N-8 | The `/console` shell carries no conversation data and no token; `/ui` and `/admin` keep their current responses | shell contains turn/thread data or a token, or `/ui`/`/admin` response changes | `tests/unit/api/test_web_console_contract.py::test_console_shell_is_data_free_and_legacy_pages_unchanged` |
| N-9 | Every `/console` shell and asset response carries the pinned CSP `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'` | header absent, looser, or missing on one asset | `tests/unit/api/test_web_console_contract.py::test_console_csp_header_is_pinned` |
| N-10 | The console never creates/lists sessions and never sends `session_id` on chat or resume; it uses only the single-conversation routes | any `/sessions` request or a `session_id` field in the console source/bundle | `tests/unit/api/test_web_console_contract.py::test_console_never_creates_sessions` |
| N-11 | Every console API call carries `Authorization: Bearer <token>` from `cortex.console.token`; a 401 returns to the gate without clearing loaded conversation; Forget token clears only that key | a call without the header, another storage key, or a 401 that wipes state | `tests/unit/api/test_web_console_contract.py::test_console_token_key_and_401_handling` |
| N-12 | Consent labels rendered and sent are exactly `CONSENT_OPTIONS` in order (`approve`, `approve for this session`, `deny`), sent verbatim only on an explicit click, never auto-approved; the card freezes after one answer | any label outside the Python tuple, an auto-sent approval, or a second send after freeze | `tests/unit/api/test_web_console_contract.py::test_console_consent_labels_mirror_access_py` |
| N-13 | Console design token values equal `mobile/lib/design/tokens.dart` (dark and light ramps, spacing, radii, type, motion), every text role ≥ 4.5:1 in both themes, and `prefers-reduced-motion` disables motion | a CSS value diverging from `tokens.dart`, contrast below 4.5:1, or animation still running under reduced motion | `tests/unit/api/test_web_console_contract.py::test_console_tokens_mirror_dart_and_contrast` |
| N-14 | Untrusted model/debug content never reaches `innerHTML`; links are limited to http/https/mailto; unterminated fences/emphasis stay literal | an `innerHTML` assignment with dynamic content, a `javascript:` link rendered, or a parser throw on a prefix | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text` |
| N-15 | A disconnected turn resumes only via `GET /chat/stream/resume?turn_id=<turn>&after=<lastSeq>`, never re-POSTs or resends the user message; frames with `seq <= after` are dropped (no gap/duplicate); `tool_done` resolves by `tool_call_id` | a re-POST after disconnect, a frame `seq <= after` applied twice, or duplicate/orphan tool cards | `tests/unit/api/test_web_console_contract.py::test_console_resume_uses_turn_id_and_after` |
| N-16 | The debug panel issues only GETs to the four debug endpoints and exposes no replay/edit/delete/re-run control; tail stops on terminal status; retention notice present; 401/404 explicit | any non-GET request or mutating control, tail continuing after `completed`/`failed`/`cancelled`, missing retention notice | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` |
| N-17 | The client holds no policy (ADR-0032): never evaluates tool permission, never auto-approves, never decides routing, never mutates debug data | a permission/label heuristic or routing decision in console source | `tests/unit/api/test_web_console_contract.py::test_console_contains_no_policy` |
| N-18 | The voice slot is a disabled placeholder with accessible label "Voice call — coming with the voice workstream", no microphone permission and no network call; `/console/voice` renders a coming-soon notice | an enabled call control, `getUserMedia`, or a `/voice` network request | `tests/unit/api/test_web_console_contract.py::test_voice_slot_is_disabled_placeholder` |
| N-19 | The committed bundle under `src/cortex/api/static/console/` matches the build from `web/` and is the sole location of console assets | `npm run build` changes committed files or stray console assets exist elsewhere | `tests/unit/api/test_web_console_contract.py::test_console_bundle_matches_build_manifest` |
| N-20 | No migration and no change to existing conversation/chat/debug wire shapes or to `/sessions*`, `/goals*`, `/ui`, `/admin` | a new migration or a changed response schema on an existing route | `tests/unit/api/test_web_console_contract.py::test_no_migration_and_wire_contracts_unchanged` |

### Architecture notes

- **Serving in `cortex.api`, not a new module.** `src/cortex/api/main.py` mounts `/console` before
the `/ui` static mount with a dedicated helper (`cortex.api.static_console`) that adds the CSP
header and the SPA fallback for extension-less `GET` paths; docs and API routes (`/debug/*`,
`/conversation*`, `/chat*`) live outside the `/console` prefix and cannot collide with the
fallback. The helper stays inside `api`'s protected surface; import-linter contracts are
unchanged.
- **Client package boundary.** `web/` contains the Vite + TypeScript + React source, tests and
build script; its output is copied to `src/cortex/api/static/console/` (committed, shipped by the
existing `COPY src/ ./src/` image step). Python never imports `web/`; `web/` never reads Python
files at runtime — only the build-time contract tests mirror `tokens.dart` and `access.py`.
- **CSP-compatible build.** `style-src 'self'` and `script-src 'self'` forbid inline scripts and
inline styles, so the Vite build emits external JS/CSS only and components use classes, not
`style` attributes (the token contract test enforces the stylesheet).
- **Auth boundary (Q2=A).** The bearer token lives in `localStorage` under
`cortex.console.token`; there is no cookie or CSRF surface in v1. XSS is mitigated by the CSP,
text-node rendering (N-14) and the no-policy rule (N-17); the cookie session (Q2 option B) is the
tracked upgrade when the console is exposed beyond loopback/LAN.
- **Debug panel read-only and fail-open.** No new debug route; the panel reads the four shipped
GETs, tails with `after_seq`/`next_after_seq` only while a run is `running`, and the hidden-
activity chip hides silently if the call fails. Retention notice states the 7-day debug event /
30-day hidden transcript defaults.
- **Voice slot has no server surface.** `VoiceSlot` is a disabled control in the shell plus an
unlinked client-side `/console/voice` placeholder route; no FastAPI route, permission or network
call is added.
- **Contract-tests as fitness function.** The module laws are already enforced by
`uv run lint-imports` and `tests/unit/test_module_boundaries.py`; the feature adds
`tests/unit/api/test_web_console_contract.py` (server route, CSP, shell data-free, token keys,
consent/token mirrors, no-policy, voice placeholder, debug GET-only, no migration) and frontend
boundary tests under `web/src/`; the `web` CI job runs typecheck, Vitest + RTL, build and
`web/scripts/check-bundle.mjs` (committed bundle equals build).
- **Documentation.** The ADR (next free number, 0037) records the SPA served at `/console`, the
`localStorage` bearer choice and its upgrade path, the single token source and the read-only
debug/no-policy boundaries; `docs/specs/architecture.md` gains the `/console` surface and the
packaging note; `CONTEXT.md` gains the terms Web console, Debug panel, Turn view.

## Testing decisions

- **Contract tests in Python (`tests/unit/api/test_web_console_contract.py`).** Pin the served
  `/console` route and asset presence, SPA fallback, CSP header and shell carrying no data/token;
  token storage keys distinct from `/ui` and `/admin`; `CONSENT_OPTIONS` mirrored in the console
  source; token literals mirrored from `mobile/lib/design/tokens.dart`; voice placeholder
  accessibility text and no mic/network call; debug panel source issues only GET requests to the
  four debug endpoints; no `innerHTML` on untrusted content; `/ui` and `/admin` unchanged.
- **Frontend unit/component tests (Vitest, pending Q5).** SSE reader: chunk splitting across
  boundaries, `id:`/`event:`/multi-line `data:`, `seq` monotonicity, unknown frames ignored; resume
  cursor never resends; turn reducer: `tool_done` matching by `tool_call_id`, orphan drop,
  `ask_user` duplicate suppression, error terminal, consent freeze + exact label verbatim, pending
  consent rehydration, 401 → gate; markdown: the subset table, every prefix valid, unterminated
  fence/emphasis literal, unsafe schemes as text, code copy; debug: thread filters, deep links,
  event-type filter, payload viewer escaping, retention notice, live-tail stops on terminal
  status; design tokens: contrast 4.5:1 and dark/light roles.
- **Browser demo (CDP, no new dependencies).** `tests/app/demo/web-console.mjs` walks AC-1..AC-18
  against the real app with fake pool/scripted reasoner: token gate, conversation load,
  streaming turn, tool card, consent card with exact labels and one answer, ask_user, error/retry,
  forced disconnect + resume with no duplicate, markdown/code copy, debug threads search/filter,
  thread detail, run timeline + payload viewer + deep link, 401/404/empty states, voice
  placeholder, 768 px viewport and reduced-motion emulation.
- **CI.** Add the `web` job per Q5 (Node 22); run the Python contract tests in the existing `test`
  job; keep `guards` (design/model/system_map) unchanged; the demo can run in the `web` job on
  `ubuntu-latest` or stay a documented local gate — pinned in phase 3/4.
- **Invariants and mutation.** Every invariant in phase 3 gets a test that can fail (negation →
  test), and phase 6 runs the mutation prover in a scratch worktree with the worktree on
  `PYTHONPATH` (and Node resolving inside the worktree), with a control mutant that must go red.

## Out of scope

- Full-duplex voice calls, STT/TTS, transport/barge-in, live transcript (separate feature of #280).
- Project CLI tools/registry and the consent UX for mutating project commands (separate feature).
- Flutter mobile redesign; the existing Android client keeps its routes and UX; iOS excluded.
- Debug replay/re-run/mutation, editing or deleting debug data, new debug API filters or
  pagination beyond the shipped contract, long-term analytics, cross-conversation views.
- Deleting or redirecting `/ui` or `/admin`; multi-user accounts, per-device conversations or an
  auth redesign beyond the Q2 choice; push notifications in the browser.
- Rewriting the sessionless conversation API, the debug seam, `loop_events` or the retention job.

## Traceability

The harness derives the feature-wide acceptance criteria `AC-1..AC-27` from the four ticket bodies
in ticket order (#291: AC-1..AC-6, #292: AC-7..AC-15, #293: AC-16..AC-22, #294: AC-23..AC-27); the
spec `## Acceptance` keeps the 18 product criteria. Every AC row maps to Python contract tests
(`check_traceability.py` resolves Python nodeids only) and lists the Vitest tests (run by the `web`
CI job) that exercise the client; `test_the_acceptance_criterion_names_a_web_test_that_exists`
reads this table and asserts each named Vitest test exists. The browser demo
`tests/app/demo/web-console.mjs` plays AC-1..AC-27 in order.

| RF | Tests | Web test (Vitest, run by the `web` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/api/test_web_console_contract.py::test_console_shell_is_data_free_and_legacy_pages_unchanged`, `tests/unit/api/test_web_console_contract.py::test_console_csp_header_is_pinned` | `web/src/lib/routes.test.ts` — "parses /console and /console/debug deep links" | N-8, N-9, N-20 |
| AC-2 | `tests/unit/api/test_web_console_contract.py::test_console_token_key_and_401_handling` | `web/src/api/client.test.ts` — "attaches bearer token and surfaces 401" | N-11 |
| AC-3 | `tests/unit/api/test_web_console_contract.py::test_console_never_creates_sessions` | `web/src/views/conversation.test.tsx` — "groups turns and pages without session list" | N-10 |
| AC-4 | `tests/unit/api/test_web_console_contract.py::test_console_tokens_mirror_dart_and_contrast` | `web/src/design/tokens.test.ts` — "contrast both themes and reduced motion" | N-13 |
| AC-5 | `tests/unit/api/test_web_console_contract.py::test_voice_slot_is_disabled_placeholder` | `web/src/views/voice.test.tsx` — "voice slot is disabled placeholder" | N-18 |
| AC-6 | `tests/unit/api/test_web_console_contract.py::test_console_bundle_matches_build_manifest`, `tests/unit/api/test_web_console_contract.py::test_console_ci_runs_web_job` | `web/src/lib/routes.test.ts` — "parses /console and /console/debug deep links" | N-19 |
| AC-7 | `tests/unit/api/test_web_console_contract.py::test_console_resume_uses_turn_id_and_after` | `web/src/lib/sse.test.ts` — "frames in order and turn ids captured"; `web/src/state/turn.test.ts` — "ask_user final_message not duplicated" | N-15 |
| AC-8 | `tests/unit/api/test_web_console_contract.py::test_console_resume_uses_turn_id_and_after` | `web/src/state/turn.test.ts` — "tool_done resolves by tool_call_id" | N-15 |
| AC-9 | `tests/unit/api/test_web_console_contract.py::test_console_consent_labels_mirror_access_py` | `web/src/views/consent.test.tsx` — "exact labels frozen after one answer" | N-12 |
| AC-10 | `tests/unit/api/test_web_console_contract.py::test_console_consent_labels_mirror_access_py` | `web/src/views/ask_user.test.tsx` — "ask_user chips and free-text composer" | N-12 |
| AC-11 | `tests/unit/api/test_web_console_contract.py::test_console_resume_uses_turn_id_and_after` | `web/src/views/error.test.tsx` — "error card retry is explicit" | N-15 |
| AC-12 | `tests/unit/api/test_web_console_contract.py::test_console_resume_uses_turn_id_and_after` | `web/src/lib/sse.test.ts` — "resume replays after cursor without resend" | N-15 |
| AC-13 | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text` | `web/src/lib/markdown.test.ts` — "subset and prefixes"; `web/src/lib/markdown.test.ts` — "safe links only" | N-14 |
| AC-14 | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text`, `tests/unit/api/test_web_console_contract.py::test_console_contains_no_policy` | `web/src/views/conversation.test.tsx` — "agent status and hidden activity chip fails silently" | N-14, N-17 |
| AC-15 | `tests/unit/api/test_web_console_contract.py::test_console_bundle_matches_build_manifest` | `web/src/views/conversation.test.tsx` — "agent status and hidden activity chip fails silently" | N-19 |
| AC-16 | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` | `web/src/views/debug.test.tsx` — "threads list filters and pages" | N-16 |
| AC-17 | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only`, `tests/unit/api/test_web_console_contract.py::test_no_migration_and_wire_contracts_unchanged` | `web/src/views/debug.test.tsx` — "thread detail runs and hidden transcript" | N-16, N-20 |
| AC-18 | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text`, `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` | `web/src/views/debug.test.tsx` — "run timeline all event types and payload viewer" | N-14, N-16 |
| AC-19 | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text` | `web/src/views/debug.test.tsx` — "live tail stops on terminal status" | N-14 |
| AC-20 | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` | `web/src/views/debug.test.tsx` — "threads list filters and pages" | N-16 |
| AC-21 | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` | `web/src/views/debug.test.tsx` — "thread detail runs and hidden transcript" | N-16 |
| AC-22 | `tests/unit/api/test_web_console_contract.py::test_debug_panel_is_get_only` | `web/src/views/debug.test.tsx` — "run timeline all event types and payload viewer" | N-16 |
| AC-23 | `tests/unit/api/test_web_console_contract.py::test_console_bundle_matches_build_manifest`, `tests/unit/api/test_web_console_contract.py::test_web_console_adds_no_cortex_module_or_python_import`, `tests/unit/api/test_web_console_contract.py::test_no_migration_and_wire_contracts_unchanged`, `tests/unit/api/test_web_console_contract.py::test_console_consumes_http_only_and_adds_no_bus_event` | `web/src/api/client.test.ts` — "issues GET only for debug endpoints" | N-1, N-2, N-3, N-4, N-5, N-6, N-7 |
| AC-24 | `tests/unit/api/test_web_console_contract.py::test_console_renders_untrusted_content_as_text` | `web/src/views/consent.test.tsx` — "never auto-approves and sends exact label" | N-14, N-17 |
| AC-25 | `tests/unit/api/test_web_console_contract.py::test_console_ci_runs_web_job` | `web/src/api/client.test.ts` — "attaches bearer token and surfaces 401" | N-19 |
| AC-26 | `tests/unit/api/test_web_console_contract.py::test_no_migration_and_wire_contracts_unchanged` | `web/src/lib/routes.test.ts` — "parses /console and /console/debug deep links" | N-20 |
| AC-27 | `tests/unit/api/test_web_console_contract.py::test_the_acceptance_criterion_names_a_web_test_that_exists[AC-27]` | - | N-19 |

## Tickets

Linear frontier in dependency order, published on the tracker with `ready-for-agent`; the existing
parent issue #290 is untouched.

- #291 — Web console 1/4: `/console` shell, token gate, conversation history and reserved voice slot: FastAPI serves the built SPA at `/console` with the pinned CSP and SPA fallback, `/ui` and `/admin` untouched; the `web/` client (Vite + TS + React, no UI kit) brings the token gate (`cortex.console.token`), the warm dark-first token system mirrored from `tokens.dart`, the shell, the single conversation history (`GET /conversation`, paging, provenance badges, no session list), the disabled voice slot and `/console/voice` placeholder, Vitest + contract tests, the committed bundle and the `web` CI job. Blocked by: none.
- #292 — Web console 2/4: streaming turns, tool/consent/ask_user cards, error retry, reconnect/resume and safe markdown: `POST /chat/stream` without `session_id` with streaming `fetch` SSE and the `turn` frame ids, turn-part model (thinking, markdown text, tool cards resolving by `tool_call_id`, `ask_user` chips + free text), consent cards with exact `CONSENT_OPTIONS` labels (never auto-approved, frozen after one answer, sent verbatim, pending consent rehydrated), inline errors with explicit Retry, reconnect via `GET /chat/stream/resume?turn_id=&after=` without resend, safe markdown subset, agent status and subtle hidden activity; tests and contract tests. Blocked by: #291.
- #293 — Web console 3/4: read-only debug panel — hidden threads, thread detail, run timeline and payload viewer: `/console/debug` with deep links over the four shipped debug GET routes: threads list with `q`/`kind`/`state` filters and `load older`, thread detail with newest-first runs and the hidden internal transcript, run timeline covering all twelve `DebugEventType` kinds with context manifest/truncations, prompts, model responses, tools, consent, tokens, timings, errors, raw JSON payload viewer with Copy, event-type/text filters, live tail on `after_seq`/`next_after_seq` only while `running`, retention notice and 401/404 states; GET-only read-only; tests and contract tests. Blocked by: #291.
- #294 — Web console 4/4: delivery — contract tests, browser demo, CI guarantee, ADR and docs: the complete Python contract-test suite pinning N-1..N-20, the dependency-free headless-Chromium demo `tests/app/demo/web-console.mjs` + server walking AC-1..AC-18, the `web` CI job with bundle diff check (`web/scripts/check-bundle.mjs`), ADR 0037, `docs/specs/architecture.md` and `CONTEXT.md` terms (Web console, Debug panel, Turn view). Blocked by: #291, #292, #293.

## Delivery

All four tickets shipped in PR #295 with the web-console model, the all-red mutation matrix and the recorded browser demo.

- #291 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/295 · Model: docs/models/web-console.md · Mutation: web-console-mutation-r3
- #292 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/295 · Model: docs/models/web-console.md · Mutation: web-console-mutation-r3
- #293 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/295 · Model: docs/models/web-console.md · Mutation: web-console-mutation-r3
- #294 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/295 · Model: docs/models/web-console.md · Mutation: web-console-mutation-r3

## Design answers

The owner answered Q1–Q6 in chat on 2026-12-30 with
`"Accetta tutte le raccomandate (Recommended)"`: every question resolves to option A (the
recommended option). The `## Design answers` gate is gated by default and is signed through the
owner's password (desk window, `wf_approve` or `wf.py approve`); the signature row is written by
the approval tool and is not fabricated here.

| # | Question | Options | Recommendation | Answer |
|---|---|---|---|---|
| Q1 | Which web stack should the console use? | A) Dedicated SPA: Vite + TypeScript + React, no third-party UI kit, CSS tokens mirrored from `tokens.dart`, built assets committed under `src/cortex/api/static/console/`. B) Dedicated SPA with a lighter framework (Svelte 5 / Preact / vanilla ES modules), no UI kit. C) Flutter web reusing `mobile/` widgets and `tokens.dart`, built with `flutter build web` and served by FastAPI. | A — native DOM accessibility/keyboard/text selection/tables suit a chat + debug panel; Flutter web costs a heavy runtime and awkward JSON/tables; no-build vanilla becomes fragile for streaming + debug state. Trade-off: new Node toolchain and a token mirror pinned by a contract test. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q2 | Where is the console served and how does browser auth work? | A) Served by the existing FastAPI app at `/console` (static bundle under `src/cortex/api/static/console/`); auth = existing bearer token entered once and stored in `localStorage` (`cortex.console.token`), sent as `Authorization: Bearer`; `/ui` and `/admin` untouched. B) Same serving, plus a cookie session: `POST /auth/session` exchanges the bearer token for an HttpOnly SameSite=Strict cookie, `DELETE /auth/session` logs out, auth accepts cookie or bearer, CSRF header on mutations. C) Separate static host/origin (nginx/caddy) with a configured API base URL and CORS tightened from `*`. | A now — no new auth surface, same model as `/ui` and `/admin`, single-owner bearer unchanged; mitigations CSP + no untrusted innerHTML + Forget-token + HTTPS recommendation. B is the stronger upgrade if the console is exposed beyond loopback/LAN and would be a tracked follow-up. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q3 | What is the visual direction and how do the design tokens evolve? | A) Adopt the mobile warm palette as the single identity (`#12100F` canvas, `#1B1817` surface, `#E0867B` accent, etc.), dark-first with a light ramp from the same roles, mirrored in CSS from `tokens.dart` and pinned by a contract test. B) Keep the existing web cool palette (`#0b0e13`, teal `#5eead4`) for the console; mobile stays warm. C) New palette for the console only; migrate mobile later. | A — one product identity across web and Android; "wow but professional" = warm graphite workspace, salmon accent only for Cortex's presence, hairline borders/surface contrast instead of glows, strict type scale, ~760 px reading column, restrained motion (150–240 ms, 3.8 s mascot breath) disabled under reduced motion, and an instrument-like dense debug panel. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q4 | Where does the debug panel live and what does it show by default? | A) Separate route `/console/debug` with deep links (`/console/debug/threads/:id?run=:runId`), reached from the left rail and a small inspect affordance on turns; chat clean by default (only non-main provenance badge + subtle hidden-activity chip). B) Dockable right-side drawer beside the chat with the same views. C) Full debug page plus always-visible debug strip (thread/run ids, tokens, latency) on every turn. | A — keeps the single conversation calm while making every thread/run/event one click away; threads sorted last_activity desc, all kinds by default, limit 50 + load older; run timeline shows all 12 event types with typed summaries + raw JSON payload viewer, event-type/text filters, live tail on `after_seq`/`next_after_seq` only while `running`, retention notice, strictly read-only. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q5 | What testing/CI tooling and build delivery does the console use? | A) Vitest + Testing Library (jsdom), `tsc --noEmit`, built bundle committed under `src/cortex/api/static/console/`, new CI job `web` (Node 22: install, typecheck, tests, build, `git diff --exit-code`), plus the dependency-free CDP demo `tests/app/demo/web-console.mjs`. B) No Node in CI: hand-written vanilla ES modules served as-is, tested by Python static-contract tests + the CDP demo. C) Multi-stage Node build inside the Docker image (assets not committed), Python CI unchanged. | A — fast unit feedback, committed build keeps Docker Python-only and runnable with `uv run`, the diff check prevents served-bundle drift, the CDP demo adds no dependencies. Trade-off: one more CI job and lockfile. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |
| Q6 | How is the voice entry point reserved in the shell? | A) Visible but disabled call button in the top bar (accessible label "Voice call — coming with the voice workstream"), a `VoiceSlot` seam and an unlinked `/console/voice` placeholder; no mic permission, no network call. B) Hidden behind an off-by-default flag (`?voice=1` or build flag) until the voice feature ships. C) Nothing visible; only a design note naming where the button will go. | A — reserves the affordance honestly without pretending it works; phase 2 mockup shows it; trivially enabled later. | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" — option A |

## Further Notes

- Phase 2 product review is done: the standalone mockup at
  `.scratch/product-review/web-console/index.html` (problem card, success criteria per persona and
  edge state, 8 wireframe panels covering token gate, conversation empty/loading/populated with
  streaming/tool/consent/ask_user/error/reconnect/resume/long content, debug threads/thread/run
  timeline/payload viewer, voice slot, light theme, tablet 768 px, edge states) is the visual
  reference for phase 3, phase 5's `Design` gate (`docs/design/web-console.md`) and phase 6.
- The plan `Approved:` line, the `## Review level` `Approved` cell and the `## Design answers`
  rows carry the owner's 2026-12-30 answer (`"Accetta tutte le raccomandate (Recommended)"`,
  option A for Q1–Q6); the `## Approvals` signature is applied by the owner's password through
  the signing tool (desk window, `wf_approve` or `wf.py approve`), never written by hand.
- If the owner picks Q1 option B or C, or Q2 option B/C, the paths and the plan (including the
  Review level `Paths`/`Suggested`, and whether `mobile/lib/` enters the change set) are amended
  before phase 2; any later change is a row in `## Plan amendments`.
- The sessionless core (`docs/specs/sessionless-conversation.md`), ADR-0036, ADR-0035 (resume
  contract), ADR-0032 (no policy in clients) and `docs/specs/mobile-app.md` are the sources of
  truth for the wire contracts and client rules this feature consumes; this spec does not restate
  them.
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-30, owner in chat — "Accetta tutte le raccomandate (Recommended)" | sha256:ed401d9057760707653027f5e458577e4e13ff478a35b0d9630a28cc04c6c0ea | sig:Uqt2nPktaT1UeScLSn52xj663fnZPwEMQ2A/M41btgGdtLJFU04qTehxTZLzX/xeOzeryaD8lto6cwfCZKfkAQ== |
