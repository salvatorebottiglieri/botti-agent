# ADR-0034: Notifications over self-hosted ntfy, local when the app is alive, navigation-only for consent

## Status

Accepted (2026-12-28), owner in chat: "ntfy self-hosted (Recommended)" (issue #249). Extends
ADR-0032: the client still consumes, owns no policy and no truth, and this feature adds the
server surfaces a notification needs. Spec:
[`docs/specs/mobile-notifications.md`](../specs/mobile-notifications.md). Tracker: issue #249.

## Context

The Android client (ADR-0032, `docs/specs/mobile-app.md`) knows only what is on screen: a turn
exists while its stream is open, `GoalDetailScreen` polls `GET /goals/{id}` every 2 s while that
screen is alive, and the only call without the user starting it is `GET /health`. The parent
spec's "Not done" list names push notifications and its rules say "no push, no background
polling".

So the phone is silent when a turn finishes or fails while the app is backgrounded, when a
polled goal reaches `completed` / `failed` behind the lock screen, and when the loop halts on
`consent_requested` while nobody is looking. The server side has nothing to reach a device with:
the event bus is in-memory only, no service or config knows ntfy, UnifiedPush or FCM, and the
app's manifest asks for `INTERNET` alone. The pending consent lives 900 s in the sidecar
executor's in-process map, and the production `AgentLoop` is not even wired to that consent
gate, so an answer sent from the app resolves nothing today.

Issue #249 named the choice the background half needs: UnifiedPush/ntfy self-hosted, FCM, or a
server hook plus a deep link. The owner chose self-hosted ntfy (2026-12-28), with local
notifications for foreground events, push for background events, and a consent notification that
only opens the app on the session and never approves from it.

## Decision

**Two halves, split by what wakes the phone.**

- **Local notifications** in the app when it is alive but not in front: a turn entering
  `complete`, `failed` or `awaitingAnswer` while backgrounded mid-stream, and a polled goal that
  reaches a terminal status while its detail screen is alive and the app is not resumed. One
  notification gateway owns both paths and derives the Android notification id from an
  idempotency key, so the same event from the stream and from push replaces one notification
  instead of posting two. No foreground service and no background polling are added.
- **Push notifications** through **UnifiedPush over a self-hosted ntfy server**: an `ntfy`
  service beside Cortex, reached over the tailnet, with the ntfy Android app as the UnifiedPush
  distributor. No Google services, no FCM, no `google-services.json`. The app registers its
  UnifiedPush endpoint with Cortex; Cortex publishes a compact JSON payload of facts (never a
  pre-rendered title/body — the app renders text in its own design system). Unknown payload
  kinds are ignored, so a newer server never breaks an older app.

**Consent is navigation only.** A `consent_pending` notification carries no approve/deny action
and is never answered from the shade (ADR-0032: the app owns no policy, the labels are the
server's `CONSENT_OPTIONS`, sent verbatim). Tapping opens Chat on the session and shows the
frozen card. Because history stores the question as plain text and the app never rebuilds a
card by guessing, the server gains a read-only `GET /sessions/{id}/pending-consent` over
`ConsentGate.pending_consent`, and `main.py` wires the `SidecarToolExecutor` as the loop's
consent gate so the card can actually be answered.

**Three server surfaces come with the push half:** a `push_subscriptions` table with register /
delete routes (one row per device endpoint, Bearer-authenticated with the existing token), a
publisher module subscribed to `goal.completed`, `goal.failed` and a new `consent.requested`
event, and the pending-consent read. The publisher dedupes by the same idempotency key and the
duplicate terminal goal emission (`AgentLoop` and `ExecutionModule` both emitted it) is removed
at its source so one owner publishes terminal goal events. Notifications are best-effort hints:
no notification table, no outbox, no retries; a failed publish is logged and dropped, because
the goal, the session and the pending consent remain the source of truth.

## Alternatives considered

- **FCM.** Works out of the box on every Android phone, but pulls Google services and
  `google-services.json` into the build and the phone, and needs a Google account for the
  project. Rejected by the owner in favour of self-hosted ntfy.
- **Server-side hook plus app polling or a foreground service.** No new vendor, but needs a
  permanently running connection or a persistent notification and battery cost, and contradicts
  the app's "no background polling" rule. Rejected.
- **Public `cortex://` deep-link scheme.** Another externally reachable surface for a tap target
  that only the app itself renders (it draws its own notifications in both paths). Deferred: the
  tap payload travels with the notification. Rejected for v1.
- **Carrying consent options in the notification / rebuilding the card from stored text.**
  Either a stale card past the TTL or the app inventing policy from a message. Rejected in
  favour of the server read (the server is the truth).
- **Persisting notifications and retrying delivery.** Adds stored state for an alert whose
  subject is already stored. Rejected: a hint may be lost.

## Consequences

- `docker-compose.yml` gains an `ntfy` service reachable from the phone over the tailnet and
  from the `cortex` container for publishing; the endpoint URL is a capability accepted only as
  http/https. No new configuration slice is needed: with no subscriptions the publisher is a
  no-op.
- A new migration (`013_push_subscriptions.sql`) adds stored data (the review level already says
  so). The app stores its subscription id beside the pairing and removes it on Unpair; a stale
  row costs a failed publish that is logged and dropped.
- ADR-0032's "Consumes, never extends" is qualified, not reversed: the client still adds no
  route for itself, owns no policy and no truth; this feature adds server surfaces for a device
  destination, a publish moment and a readable pending consent.
- `docs/specs/mobile-app.md` must be updated in the implementation PR: line 307 ("No analytics,
  no push, no background polling") and line 346 ("Not done": push notifications). ADR-0032 gains
  a consequence note pointing here.
- Two gaps measured on `feat-249-mobile-notifications` are fixed by this decision, not worked
  around: the missing consent-gate wiring in `src/cortex/main.py` and the frozen card that did
  not survive a session reopen.
- Real delivery through ntfy and the Android 13 permission dialog need a physical device; like
  the parent app they stay unverified here and are named so.
