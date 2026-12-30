# ADR-0037: Web console — a `/console` Vite + TypeScript + React SPA with a browser bearer token

## Status

Accepted (2026-12-30) — owner design answers on issue #290: "Accetta tutte le raccomandate
(Recommended)" (Q1–Q6 option A). Spec:
[`docs/specs/web-console.md`](../specs/web-console.md). Design:
[`docs/design/web-console.md`](../design/web-console.md). Model:
[`docs/models/web-console.md`](../models/web-console.md). Tracker: #290, delivered by #291–#294.
The client holds no policy and consumes only the shipped HTTP routes, per
[ADR-0032](0032-flutter-mobile-client.md).

## Context

The sessionless core (#281, ADR-0036) shipped one continuous conversation (`GET /conversation`,
`GET /conversation/pending-consent`, sessionless `POST /chat/stream`, `turn_id` resume) and a
read-only debug API (`GET /debug/threads`, `/debug/threads/{id}`, `/debug/runs/{id}`,
`/debug/runs/{id}/events`), but the only browser surfaces were the legacy `/ui` page — still
session-oriented (`/sessions`, `session_id`) and using a cool `#0b0e13`/`#5eead4` palette — and
the `/admin` page. There was no desktop console, no consent/`ask_user`/resume UI over the
sessionless API, no inspectable debug timeline, no shared web/mobile visual identity and no
reserved voice entry point. The owner's product decisions (#280/#290, Q1–Q6) call for a
desktop-first web console served by the existing FastAPI app, authenticated with the existing
bearer token, over one conversation and a read-only debug panel, with a visible but disabled
voice placeholder.

## Decision

**A dedicated SPA at `/console`.** The client is a non-Python package `web/` built with Vite,
TypeScript and React (no third-party UI kit). Its built bundle is committed under
`src/cortex/api/static/console/` (index.html plus hashed JS/CSS assets) and served by the
existing FastAPI app at `/console` through `cortex.api.static_console.mount_console` /
`ConsoleStaticFiles.get_response` / `console_asset_path`. The mount adds the pinned
`Content-Security-Policy` (`default-src 'self'; script-src 'self'; style-src 'self';
img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none';
frame-ancestors 'none'`) and `Cache-Control: no-cache` to the shell and every asset, falls back
to `index.html` only for extension-less HTML requests so `/console/debug…` and `/console/voice`
resolve, answers 404 for missing assets/traversal, and rejects non-GET methods with 405. The
shell is unauthenticated like `/ui` and `/admin` and carries no data and no token; `/ui` and
`/admin` keep their responses unchanged. `create_api_app` keeps its signature and calls
`mount_console` after the existing `/ui` mount; no new `cortex.*` module, import-linter edge or
migration is added.

**Bearer token in `localStorage`, no cookie in v1.** The token gate stores the existing bearer
API token under `localStorage["cortex.console.token"]` — distinct from `/ui`'s `cortex.token`
and `/admin`'s `cortex.admin.token` — and every API call sends `Authorization: Bearer <token>`.
A 401 anywhere returns to the gate with an explicit message without clearing the loaded
conversation; "Forget token" removes only that key. No cookie or CSRF surface exists in v1.
The documented upgrade path, when the console is exposed beyond loopback/LAN, is the Q2 option B
cookie session: `POST /auth/session` exchanges the bearer token for an HttpOnly
`SameSite=Strict` cookie, `DELETE /auth/session` logs out, the API accepts cookie or bearer, and
mutations carry a CSRF header. Until then, XSS is mitigated by the pinned CSP, text-node
rendering (no untrusted `innerHTML`) and the no-policy rule, with HTTPS recommended for any
non-LAN exposure.

**One token source, dark-first, mirrored from `tokens.dart`.** `mobile/lib/design/tokens.dart`
remains the single colour, spacing, radius, type and motion source. `web/src/design/tokens.css`
mirrors every value as CSS custom properties (dark default, light theme from the same roles,
`cortex.console.theme`), and `tests/unit/api/test_web_console_contract.py` reads both files and
fails on any drift; every text role clears 4.5:1 contrast on canvas, surface and raised in both
themes; `prefers-reduced-motion: reduce` disables the mascot breath, streaming caret and
transitions. `CONSENT_OPTIONS` in `src/cortex/shared/access.py` is mirrored in order in
`web/src/lib/consent.ts` and pinned the same way.

**Read-only debug panel over the shipped debug API.** `/console/debug` and deep links
`/console/debug/threads/:threadId?run=:runId` read only the four shipped GET endpoints (threads
search/filter/pagination, thread detail with newest-first runs and hidden internal transcript,
run detail, ordered run events with `after_seq`/`next_after_seq`). The timeline formats all
twelve `DebugEventType` kinds, the raw JSON payload viewer renders escaped text with Copy, and
the live tail polls only while the run status is `running` and the document is visible, stopping
on any terminal status. The panel states the retention windows (debug events default 7 days,
hidden transcripts 30 days), handles 401/404/empty/loading/error explicitly, and exposes no
replay, edit, delete or re-run control.

**Voice placeholder only.** `VoiceSlot` is a visible but disabled call control in the shell
with the accessible label "Voice call — coming with the voice workstream"; `/console/voice` is an
unlinked client-side coming-soon placeholder. No microphone permission, STT/TTS, server route
or network call is added in this feature; the seam is reserved for the separate voice
workstream.

**No policy in the client (ADR-0032).** The console sends exactly what the owner clicked
(including the verbatim consent label), never evaluates tool permission, never auto-approves,
never decides thread routing and never mutates debug data. It consumes the conversation,
pending-consent, chat stream/resume and debug routes over HTTP only, adds no event-bus
subscription or event, and never calls `/sessions*`, `/goals*`, `/admin*` or `/notifications*`.

**Delivery and tests.** Unit/component tests live in `web/src/` (Vitest + Testing Library);
`web/scripts/check-bundle.mjs` rebuilds and diffs the committed bundle; a `web` CI job (Node 22:
`npm ci`, typecheck, tests, build, bundle check and `git diff --exit-code`) runs alongside the
Python contract suite `tests/unit/api/test_web_console_contract.py`, which pins N-1..N-20 and
the traceability web-test names. The dependency-free headless-Chromium demo
`tests/app/demo/web-console.mjs` + `web-console-server.py` boots the real `create_api_app` with a
fake in-memory pool, scripted reasoner, fake consent gate and in-memory thread/run repositories,
and walks AC-1..AC-27 in order, exiting 0 only when all hold. The image ships the bundle through
the existing `COPY src/ ./src/` step; no runtime Node and no database migration are added.

## Alternatives considered

- **Flutter web reusing `mobile/` widgets and `tokens.dart` (Q1=B/C).** Rejected: heavy runtime,
  canvas-rendered DOM with poor accessibility, text selection, keyboard navigation and JSON/table
  rendering for a debug panel; a dedicated SPA gives native DOM semantics and fast component
  tests.
- **No-build vanilla ES modules served as-is (Q5=B).** Rejected: brittle streaming/debug state
  without component tests; a committed Vite build keeps the Docker image Python-only while still
  giving typechecking, Vitest + Testing Library and a bundle-drift gate.
- **Cookie session (`POST /auth/session`, CSRF) or a separate static origin (Q2=B/C).** Rejected
  for v1: a new auth surface and server change not needed for a single-owner console reachable on
  loopback/LAN; recorded above as the tracked upgrade path.
- **Multi-stage Node build inside the Docker image (Q5=C).** Rejected: image-build complexity and
  no committed bundle to diff; the committed bundle plus `check-bundle.mjs` keeps the served
  assets tied to source.
- **A dockable debug drawer or always-visible debug strip (Q4=B/C).** Rejected: splits attention
  or clutters the single conversation; a separate `/console/debug` route with deep links keeps
  chat calm while every thread/run/event is one click away.
- **Keeping the cool `/ui` palette for the console (Q3=B/C).** Rejected: splits the product
  identity; mirroring `tokens.dart` gives one warm Cortex identity across web and Android.
- **Hiding the voice entry point behind a flag (Q6=B/C).** Rejected: the shell would need a
  later layout change and the seam would be forgotten; a disabled control is honest and visible.

## Consequences

- One more CI job (`web`) and `web/package-lock.json`; Node 22 is required for local frontend
  work, while the runtime image stays Python-only and `uv run cortex` serves the committed bundle
  unchanged.
- A second representation of the design tokens and consent labels (CSS/TS mirroring Dart/Python)
  exists, kept equal by the contract suite; any future token or consent change must update both
  and rebuild the committed bundle or CI fails.
- The served bundle cannot drift from `web/` source silently: `check-bundle.mjs` and the CI
  `git diff --exit-code` fail on any stale asset.
- The browser token lives in `localStorage` for v1; XSS risk is bounded by the pinned CSP, no
  untrusted `innerHTML`, safe link schemes and the no-policy rule, with the cookie-session
  upgrade documented for exposure beyond loopback/LAN.
- The debug panel is strictly read-only and depends only on the shipped four GET routes; it adds
  no debug mutation, new filter or new event, and hides its hidden-activity chip silently when
  the debug call fails.
- Voice remains a disabled placeholder and a named seam (`VoiceSlot`, `/console/voice`); no
  server route, permission or network call exists until the separate voice workstream.
- Documentation moves with the code: this ADR, `docs/models/web-console.md`,
  `docs/specs/architecture.md` (`/console` surface and packaging) and `CONTEXT.md` (Web console,
  Debug panel, Turn view), with the demo and contract tests as the cited delivery evidence.
