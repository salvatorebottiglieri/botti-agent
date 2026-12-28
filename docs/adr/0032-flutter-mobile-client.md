# ADR-0032: A Flutter Android client, a consumer and nothing more

## Status

Accepted (2026-12-13) — the implementation day. The stack was delegated, not chosen by the
implementer: the owner's issue #236 names Flutter stable / Dart 3, `minSdk 24`, Android only,
`http` + `flutter_riverpod` "is enough", no code generation and no third-party UI kit. The
decision recorded here is why that is the right shape for this repository and where the
client's authority ends.

Spec: [`docs/specs/mobile-app.md`](../specs/mobile-app.md). Tracker: issue #236.

## Context

Cortex has two client shapes today: the CLI, and the static page served from
`src/cortex/api/static/`. Both read the same API, and the API already carries everything a real
client needs:

- `POST /chat/stream` serialises the loop's own events verbatim — `thinking`, `text`,
  `tool_start`, `tool_done`, `ask_user`, `consent_requested`, `done`, `error` — with only the
  `done` frame renaming `message`→`final_message` and `tools_used`→`tool_calls`
  ([`agentic-loop.md`](../specs/agentic-loop.md) § "Stream vs drain").
- `/sessions`, `/goals` and `/health` are enough for history, background work and a presence
  surface.
- The three halting interactions are part of the loop, not the UI: the answer to `ask_user` and
  to `consent_requested` is the *next chat message*, parsed by
  `cortex.shared.access.parse_consent_reply`.

A browser tab or a terminal can show that. Neither is a phone surface: no keystore, no
haptics, no edge-to-edge, no predictive back, no "it is in my pocket" presence. The ticket's
bar is that the turn is *watchable* — text arriving, tools resolving, a consent card waiting —
and that bar is a client concern, not a server one.

## Decision

`mobile/` holds a Flutter application (package `cortex_mobile`), Android only for now, that
consumes the API as shipped and adds no endpoint, no field and no frame. It is a **separate
client**, not a new layer of the server:

- **Consumes, never extends.** The SSE contract, the session and goal shapes and the consent
  vocabulary are read-only for the app. The route code is the source of truth; where the app
  needs something the contract does not carry (the `done` frame has no session id, and history
  carries no tool events), it works with what is there — it creates the session explicitly
  and renders reopened turns as their text — rather than asking the server to change.
- **Owns presentation, not truth.** Sessions, messages, goals and health live in the server's
  database. The app owns the layout, the design tokens, the animation and the device
  settings; nothing it stores is authoritative except the pair (URL + token), which is the
  device's own credential.
- **Owns no policy.** `approve`, `approve for this session` and `deny` are the server's labels,
  sent verbatim. The app renders a consent card; it never decides whether a call may run, never
  invents a fourth answer, and never answers on the user's behalf.
- **Owns no model choice.** There is no model, prompt, tool list or policy setting in the app.
- **One design system.** `mobile/lib/design/` holds the colour ramp, type scale, spacing, radii,
  elevation and motion; a widget outside it that hard-codes a construction number fails the
  suite.
- **A transport seam and a pure parser.** `http.Client` and the `CortexApi` interface are
  injected, so a turn runs in a widget test with no socket, and the SSE parser is pure Dart,
  tested by chunk boundaries rather than by a server.

## Alternatives considered

- **Native Android in Kotlin/Jetpack Compose.** Rejected: it is a genuinely good phone surface,
  but it is a second client to write again the day iOS is in scope, and the parts that carry the
  risk here (moving deltas, a halting card that must send an exact label, a stream that ends
  without `done`) are easier to pin in widget tests than in UI-instrumentation tests. Nothing
  in the ticket needs platform APIs beyond storage, haptics and back — all of which Flutter
  exposes.
- **A PWA over the existing static page.** Rejected: no keystore-backed token store, no
  reliable haptics, no predictive back or edge-to-edge control, and a service-worker lifecycle
  that would need its own offline story. It would also put the token in browser storage, which
  is the one thing pairing is careful about.
- **A WebView shell around the static page.** Rejected: it inherits the browser's storage and
  adds a wrapper without adding a surface; the static page would still have to be rewritten for
  a phone, and the wrapper would be the least testable part of the app.
- **React Native.** Rejected: a second runtime and dependency culture for the same result, and
  the ticket's stack was already fixed; the value here is in the pinning (a pure parser, a
  widget-level turn), not in the framework's popularity.
- **Adding endpoints to make the client simpler** (a session id on `done`, tool events in the
  history). Rejected for this ticket: the SSE contract and the REST shapes are read-only for
  the client session, and a missing endpoint is its own ticket. The two workarounds above are
  small, honest and documented.

## Consequences

- The APK is one more artefact to build and keep green (`flutter analyze`, `flutter test`,
  `flutter build apk --release`), and it ships two mascot PNGs downscaled to 1024 px. That is
  the cost of a pocket client.
- A second presentation of the same contract can drift from the first. The app is protected in
  two specific places: the SSE wire names are tested one by one, and the consent labels are
  compared with `src/cortex/shared/access.py` on every test run. Everything else is the
  client's reading of the schemas, and a server change that keeps the frames but changes a
  field is a client change.
- iOS is not built. The Flutter code is not iOS-shaped either: the haptics check is an
  Android channel and `minSdk 24` is an Android floor. A later iOS client would replace those
  two files, not the app.
- The app permits cleartext HTTP, because a Cortex on a home network usually is. The token is
  then only as private as that network; `https` is the documented recommendation.
- Nothing here changes the server. The wire contract, the loop and the routes are exactly what
  they were before this client existed.
- The notification feature ([ADR-0034](0034-mobile-notifications-ntfy.md),
  [`docs/specs/mobile-notifications.md`](../specs/mobile-notifications.md)) adds server
  surfaces (push subscriptions, the publisher and the pending-consent read); the app still
  consumes, owns no policy and no truth.
