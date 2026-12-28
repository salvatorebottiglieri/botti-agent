---
feature: mobile-notifications
repo: salvatorebottiglieri/botti-agent
branch: feat-249-mobile-notifications
tracker: #249
---

# Mobile notifications — local for foreground events, push over ntfy for background events

> Tracker: issue #249. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.
> Decision: [ADR-0034](../adr/0034-mobile-notifications-ntfy.md).

## Problem Statement

The Android client has no way to tell its owner that something happened while the phone is in a
pocket. A turn exists only while the app is in front and its stream is open; `GoalDetailScreen`
polls `GET /goals/{id}` every 2 s only while that screen is alive; the only call the app makes
without the user starting it is `GET /health` on pairing, Status and resume (P3, P4, P15, P18).
So when a turn finishes or fails while the app is backgrounded, when a polled goal reaches
`completed` / `failed` while the app is behind the lock screen, or when the loop halts on
`consent_requested`, the phone stays silent.

The background half is worse: the server's event bus is in-memory only (P7), nothing in the tree
or in `docker-compose.yml` knows ntfy, UnifiedPush or FCM (P5, P6), the manifest asks for
`INTERNET` alone (P1) and the app depends on five packages, none of which can post or receive a
notification (P2). The consent case is the sharpest gap. The pending consent waits in process
memory for 900 s and no route exposes it (P11); reopening the session renders the stored question
as plain text, never as a frozen card (P12); and the production `AgentLoop` is built without a
`consent_gate`, so the answer path (`parse_consent_reply` → `resolve_consent`) is inert outside
the unit test (P10).

## Solution

Two halves, split by what wakes the phone (issue #249).

- **Foreground / local notifications (app).** One notification gateway in the app, called by the
  two places that already know an event ended: `ChatController` when a turn enters `complete`,
  `failed` or `awaitingAnswer` while the app is backgrounded mid-stream, and
  `GoalDetailController` when a polled goal reaches a terminal status while its screen is alive
  and the app is not resumed. `POST_NOTIFICATIONS` is added to the manifest and asked for at
  runtime with an in-app rationale before the system dialog. No foreground service and no
  background polling are added; the existing "no background polling" rule stands.
- **Background / push over self-hosted ntfy (owner answer, 2026-12-28).** An `ntfy` service
  beside Cortex, reached over the tailnet, with the ntfy Android app as the UnifiedPush
  distributor — no Google services, no FCM, no `google-services.json`. The app registers its
  UnifiedPush endpoint with Cortex; Cortex publishes a small structured payload when a goal ends
  (`goal.completed` / `goal.failed`) or when the loop halts on `consent_requested`, and the app
  renders the notification from that payload. A consent notification is navigation only: it
  carries no approve/deny action, never answers, and tapping it opens the app on that session
  with the frozen card (ADR-0032).

The push half costs three server surfaces, because a notification needs a destination, a moment
and an answerable card: a subscription registry (one row per device UnifiedPush endpoint, a new
migration), a publisher module subscribed to the existing event bus, and a read-only
pending-consent view on the session so the frozen card can be rebuilt on reopen. Two
prerequisites are subtracted from the existing tree rather than worked around: the duplicate
terminal goal emission (P8) is removed at its source so one owner publishes terminal goal events,
and `AgentLoop` is wired to the `SidecarToolExecutor` consent gate in `main.py` (P10) — without
it the card the notification opens cannot be answered at all.

## User Stories

1. As the owner, when a turn finishes or fails while the app is backgrounded mid-stream, I get a
   local notification, so I do not have to keep checking the chat.
2. As the owner, when a turn halts on `consent_requested` or `ask_user` while the app is
   backgrounded mid-stream, I get a local notification, so I know the loop is waiting on me.
3. As the owner, when a goal I am watching reaches `completed` or `failed` while its detail
   screen is alive but the app is not in front, I get a local notification, so I see the outcome
   without staring at the screen.
4. As the owner, when the app is in the foreground looking at the event, no notification fires,
   so I am not alerted to what is already on screen.
5. As the owner, when a goal ends while the app is not running, I get a push notification via my
   self-hosted ntfy server, so the phone wakes without Google services.
6. As the owner, when the loop halts on `consent_requested` while the app is not running, I get a
   push notification, and tapping it opens the app on that session with the frozen consent card,
   so I can answer there with the server's exact labels.
7. As the owner, a consent notification never offers approve/deny actions and never answers
   anything itself; only the card in the app sends an answer (ADR-0032).
8. As the owner, the same event reaching the app through both the live stream and the push
   channel produces one notification, not two.
9. As the owner, tapping a goal notification opens that goal's detail screen, and tapping a
   consent or session notification opens that session in Chat.
10. As the owner, the app asks for notification permission with an in-app rationale before the
    system dialog and shows the permission state in Status; if I deny it, the app still works
    and says so.
11. As the owner, pairing registers this device's UnifiedPush endpoint with Cortex and Unpair
    removes it; a rotated endpoint replaces the old one.
12. As the owner, notifications are best-effort hints: a missing ntfy server, a stale endpoint or
    a denied permission never breaks a turn, a goal or the app.
13. As the developer, I can test every notification path with a fake gateway and a fake
    UnifiedPush seam, with no device, no server and no ntfy.
14. As the developer, the wire names of the notification payload and the consent options stay
    pinned to the Python source by a test, like `CONSENT_OPTIONS`.

## Premises

Measured on 2026-12-28 against `feat-249-mobile-notifications` (base `02cc242`) with read-only
commands run in this worktree. Multi-line outputs are joined with ` ; `; the snippets themselves
are verbatim.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The Android manifest asks only for `INTERNET` and has no notification permission, receiver or deep-link intent filter | `grep -n "uses-permission\|launchMode\|intent-filter\|action android:name" mobile/android/app/src/main/AndroidManifest.xml` | `3:    <uses-permission android:name="android.permission.INTERNET"/> ; 14:            android:launchMode="singleTop" ; 28:            <intent-filter> ; 29:                <action android:name="android.intent.action.MAIN"/> ; 31:            </intent-filter> ; 46:            <action android:name="android.intent.action.PROCESS_TEXT"/>` | Confirmed |
| P2 | The app has five runtime dependencies and none can post or receive a notification | `sed -n '36,40p' mobile/pubspec.yaml` | `  http: ^1.7.0 ;   flutter_riverpod: ^3.5.0 ;   flutter_secure_storage: ^11.2.0 ;   shared_preferences: ^2.5.6 ;   url_launcher: ^6.3.3` | Confirmed |
| P3 | No notification, ntfy, UnifiedPush or Firebase reference exists in the app's Dart code, manifest or pubspec | `grep -rniE "notification\|ntfy\|unifiedpush\|firebase\|google-services\|local_notification" mobile/lib mobile/android/app/src/main mobile/pubspec.yaml; echo exit:$?` | `exit:1` (no matches) | Confirmed |
| P4 | The app's only lifecycle handling is on resume (haptics + health refresh); it never records backgrounded state | `grep -n "didChangeAppLifecycleState" -A6 mobile/lib/src/ui/home_shell.dart` | `41:  void didChangeAppLifecycleState(AppLifecycleState state) { ; 42-    if (state != AppLifecycleState.resumed) return; ; 43-    ref.read(hapticsProvider).refresh(); ; 44-    if (ref.read(pairingProvider).value != null) { ; 45-      ref.read(healthProvider.notifier).refresh(); ; 46-    } ; 47-  }` | Confirmed |
| P5 | Nothing in the server, compose, Dockerfile or config knows ntfy, UnifiedPush, FCM or web push | `grep -rniE "ntfy\|unifiedpush\|firebase\|fcm\|webpush" src docker-compose.yml Dockerfile config.yaml; echo exit:$?` | `exit:1` (no matches) | Confirmed |
| P6 | Compose runs seven services plus the opt-in `rizzo-pii`; none is ntfy, and the `cortex` container has a read-only rootfs | `grep -n "^  [a-z-]*:$" docker-compose.yml; grep -n "read_only: true" docker-compose.yml` | `7:  postgres: ; 26:  mosquitto: ; 47:  safety-store: ; 59:  mosquitto-config: ; 72:  access-paths: ; 89:  config-file: ; 103:  cortex: ; 203:  rizzo-pii: ; 122:    read_only: true` | Confirmed |
| P7 | The server event bus is in-process and in-memory; its events never leave the process | `sed -n 1p src/cortex/events/bus.py; grep -n "GOAL_COMPLETED\|GOAL_FAILED\|CONSENT" src/cortex/events/types.py` | `"""In-memory async event bus implementation.""" ; 33:    GOAL_COMPLETED = "goal.completed" ; 34:    GOAL_FAILED = "goal.failed"` (no `CONSENT*` constant) | Confirmed |
| P8 | Terminal goal events are published twice — by `AgentLoop.run_goal` and by `ExecutionModule.run_goal` — so a naive subscriber would push twice | `grep -n "_emit_goal_event(" src/cortex/execution/module.py src/cortex/agentic/loop.py` | `src/cortex/execution/module.py:294:        await self._emit_goal_event(goal_id, "started", { ; src/cortex/execution/module.py:310:            await self._emit_goal_event(goal_id, "completed", { ; src/cortex/execution/module.py:328:            await self._emit_goal_event(goal_id, "failed", { ; src/cortex/execution/module.py:349:            await self._emit_goal_event(goal_id, "failed", { ; src/cortex/execution/module.py:408:    async def _emit_goal_event( ; src/cortex/agentic/loop.py:623:        await self._emit_goal_event(goal_id, "started", { ; src/cortex/agentic/loop.py:644:                    await self._emit_goal_event(goal_id, "completed", { ; src/cortex/agentic/loop.py:707:                        await self._emit_goal_event(goal_id, "progress", { ; src/cortex/agentic/loop.py:724:        await self._emit_goal_event(goal_id, "failed", { ; src/cortex/agentic/loop.py:732:    async def _emit_goal_event(` | Confirmed |
| P9 | A goal run never halts on consent: `consent_required` passes through as a failed tool result and the goal continues; only chat yields `ConsentRequestedEvent` | `sed -n 681,683p src/cortex/agentic/loop.py; grep -rn "yield ConsentRequestedEvent" src/cortex` | `# No human is watching a background goal, so a ; # consent_required result is passed through as a failed ; # tool result and the goal continues; only chat halts. ; src/cortex/agentic/loop.py:414:                                yield ConsentRequestedEvent(` | Confirmed |
| P10 | In production the loop resolves a consent answer through the gate, so a label sent from the app answers the pending call | `grep -rn "consent_gate=" src/cortex tests` | `tests/unit/agentic/test_loop_consent.py:108:        consent_gate=gate,` (no `src/cortex` match) | Falsified — `AgentLoop` is built without a gate in `src/cortex/main.py`, so `_consent_turn` returns early and `resolve_consent` is never called |
| P11 | A pending consent lives only in the sidecar executor's in-process `_pending` map keyed by session (TTL 900 s) and no API route exposes it | `grep -rn "pending_consent" src/cortex/api --include=*.py; echo exit:$?; grep -n "consent_ttl_seconds: float" -A3 src/cortex/config/access.py; grep -n "class PendingConsent" -A6 src/cortex/tools/access_client.py` | `exit:1 ; 50:    consent_ttl_seconds: float = Field( ; 51-        default=900.0, ; 52-        description="How long a pending consent stays answerable", ; 53-    ) ; 59:class PendingConsent: ; 60-    """The exact call a session is waiting for a human to approve or deny.""" ; 62-    session_id: UUID ; 63-    call: ToolCall ; 64-    question: str ; 65-    expires_at: float` | Confirmed |
| P12 | A session reopened after a consent halt shows the frozen consent card (the persisted question is rebuilt as a card) | `grep -n "ConsentPart(\|TextPart(id: 'history" mobile/lib/src/state/chat_state.dart; sed -n 410,412p src/cortex/agentic/loop.py` | `128:  const ConsentPart({ ; 145:  ConsentPart answeredWith(String label) => ConsentPart( ; 351:              TextPart(id: 'history-${message.id}', text: split.answer), ;                                 if self._session_repository is not None: ;                                     await self._session_repository.add_message( ;                                         session_id, MessageRole.ASSISTANT, question` | Falsified — history builds `TextPart` only; `ConsentPart` is constructed only by `answeredWith`, never from storage |
| P13 | `GET /goals` lists only active goals (pending/running/paused), while `GET /goals/{id}` still answers a terminal result — so a goal notification must open the detail screen by id | `grep -n "def list_active\|status = ANY\|\"completed\", \"failed\"" src/cortex/goals/repository.py src/cortex/api/routes/goals.py \| head -8` | `repository.py:131:    async def list_active(...) ; repository.py:139:            WHERE status = ANY($1) ; repository.py:157:                WHERE status = ANY($1) ; repository.py:216:    async def list_active(...) ; goals.py:132:    if goal.status.value in ("completed", "failed"):` | Confirmed |
| P14 | Android builds target SDK 36 with minSdk 24 (Flutter defaults; CI pins Flutter 3.44.2 and JDK 21), so Android 13+ requires the runtime `POST_NOTIFICATIONS` permission | `grep -n "val compileSdkVersion\|val minSdkVersion\|val targetSdkVersion" /mnt/muletto/workspace/.local/flutter/packages/flutter_tools/gradle/src/main/kotlin/FlutterExtension.kt; grep -n "flutter-version\|java-version" .github/workflows/ci.yml` | `23:    val compileSdkVersion: Int = 36 ; 26:    val minSdkVersion: Int = 24 ; 34:    val targetSdkVersion: Int = 36 ; 138:          java-version: "21" ; 144:          flutter-version: 3.44.2` | Confirmed |
| P15 | The parent spec states "No analytics, no push, no background polling" and lists push notifications under Not done; both must be updated by this feature | `grep -n "No analytics, no push\|push notifications" docs/specs/mobile-app.md` | `307:  when the Status screen is built, and on app resume. No analytics, no push, no background ; 346:- iOS, push notifications, voice, local caching of history, the minions admin surface — out of` | Confirmed |
| P16 | The phone already holds the pair (URL in shared preferences, token in keystore) so it can authenticate a subscription registration; every route except `/health` requires `get_api_key` | `grep -c "Depends(get_api_key)" src/cortex/api/routes/health.py src/cortex/api/routes/sessions.py src/cortex/api/routes/goals.py src/cortex/api/routes/chat.py; grep -n "urlKey\|tokenKey" mobile/lib/src/storage/pairing_store.dart \| head -4` | `health.py:0 ; sessions.py:6 ; goals.py:3 ; chat.py:2 ; 66:  static const String urlKey = 'cortex.base_url'; ; 67:  static const String tokenKey = 'cortex.token';` | Confirmed |
| P17 | CI's mobile job runs `flutter analyze`, `flutter test` and `flutter build apk --release`, so a new plugin and manifest permission are built there | `grep -n "flutter analyze\|flutter test\|flutter build apk" .github/workflows/ci.yml` | `151:        run: flutter analyze ; 154:        run: flutter test ; 159:        run: flutter build apk --release` | Confirmed |
| P18 | Goal detail polling stops on dispose or on the first terminal status, so a local goal notification can only fire while that screen is alive | `grep -n "ref.onDispose(stop)\|if (state.goal?.isTerminal ?? false) timer.cancel();" mobile/lib/src/state/providers.dart` | `186:    ref.onDispose(stop); ; 221:      if (state.goal?.isTerminal ?? false) timer.cancel();` | Confirmed |

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | notification UX (permission ask, notification content, consent deep link) | — | — |
| 3 · System architecture | run | ntfy publisher, server event hook and Android subscription contract | — | — |
| 4 · Tickets | run | server publisher, Android local notifications, push subscription | — | — |
| 5 · Program design | run | notification seam, payload contract and client wiring | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-notifications.md`, `mobile/lib/`, `mobile/test/`, `src/cortex/`, `docker-compose.yml` |
| Stored data | yes |
| Public surface | yes |
| Tickets | 1 |
| Suggested | high — read paths: docker-compose.yml, docs/specs/mobile-notifications.md, mobile/lib/, mobile/test/, src/cortex/; stored data: yes; public surface: yes; tickets: 1; not med because stored data: yes |
| Decision | high |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Product review

Decision: **run** — the feature adds phone UI (a permission rationale, a Status section,
notification shade cards, the reopened consent card and its loading/expired edge states).

Mockup: `.scratch/product-review/mobile-notifications/index.html` (self-contained HTML, no JS, no
images, no SVG; palette from `mobile/lib/design/tokens.dart` dark ramp and the app's spacing/radii).

The mockup renders the problem card, the success criteria — one or more for each persona in the
user stories (owner, developer) and one for each edge-case state (empty, error, loading, long
content, small 375 px / 320 dp viewport) — and ten wireframe panels: (1) the notification
rationale bottom sheet over Chat, (2) the Android 13+ system permission dialog, (3) the
denied-permission state in Status, (4) the Status screen with the new Notifications section
(permission state, push subscription state, no background traffic), (5) local notifications for
a finished turn, a failed turn and a consent halt raised while the app is backgrounded, (6) push
notifications for a goal completed and failed, (7) the push consent notification with no actions
next to the frozen consent card it opens, (8) the loading and expired/404 states of the reopened
session, (9) the goal detail screen opened from a goal notification by id, and (10) the edge
states: empty shade, a 300+ character goal description clamped to two lines, and a 320 dp card
at text scale 2.0.

Product decisions taken here (copy and placement, within the approved plan): the rationale is a
bottom sheet over Chat shown once right after pairing, titled "Get told when Cortex needs you",
with "Turn on notifications" and "Not now"; the Android system dialog is requested only from the
primary button; Status gains a Notifications section between the pairing card and Components
with the permission row (on / off + "Open system settings") and the push subscription row; the
app composes the notification title and a two-line-clamped body from the payload facts; the
consent notification says "Consent needed" with a tap note that no approve/deny action exists in
the shade. Denying permission is a supported state: the app still works, Status says so, and the
push subscription stays registered so granting permission later needs no re-pairing.

## Implementation Decisions

Each decision is inside the approved plan; the rejected alternatives are named where the shape
was a real choice (L-007, L-010).

- **D1 — Transport: UnifiedPush over self-hosted ntfy.** The owner chose ntfy self-hosted
  (2026-12-28). Shapes weighed: (a) FCM — works out of the box but pulls Google services and a
  `google-services.json` into the build and the phone; (b) UnifiedPush with a self-hosted ntfy
  server and the ntfy Android app as distributor — no Google, fits the tailnet story, one new
  compose service; (c) a server-side hook plus the app polling or a foreground service — extra
  battery cost and contradicts the app's "no background polling" rule. (b) chosen. No new
  configuration slice: with no registered subscriptions the publisher is a no-op.
- **D2 — The server publishes structured facts, the app renders the notification.** The payload
  is a compact JSON object with `kind` and ids/fact fields (`goal_terminal`: goal id, success,
  description, error; `consent_pending`: session id, tool name, call id, question), never a
  pre-rendered title/body. The app composes the text in one place, so presentation stays the
  app's (ADR-0032) and the notification matches the design system. Unknown `kind`s and unknown
  fields are ignored (same forward-compatible rule as the SSE parser), never fatal. Exact field
  names are pinned in phase 3.
- **D3 — One notification gateway in the app, keyed for dedupe.** Local and push paths both call
  one gateway (`NotificationGateway` seam) with an idempotency key:
  `goal:<goal_id>:<terminal status>`, `consent:<session_id>:<tool_call_id>`,
  `turn:<session_id>:<turn ordinal>`. The Android notification id is derived from the key, so a
  duplicate replaces the notification in place instead of posting a second one — the same
  consent request seen on the live stream (backgrounded app) and via ntfy yields one
  notification. Rejected: separate channels per source (duplicates).
- **D4 — Local notifications only when the app is not in front.** A small `AppPresence` state,
  fed by the existing `HomeShell` lifecycle observer (P4), records resumed/backgrounded. A turn
  that enters `complete`, `failed` or `awaitingAnswer` while backgrounded raises a local
  notification; a goal polled to a terminal status raises one only while its screen is alive
  (P18) and the app is not resumed. When the user is looking at the screen, the screen is the
  notification. Rejected: always notify (alerts what is already on screen).
- **D5 — Notification permission.** `POST_NOTIFICATIONS` in the manifest; a runtime ask with an
  in-app rationale before the OS dialog, after pairing; the permission state is shown in Status.
  Denied: the app still works, says so, and local notifications stay unavailable. Phase 2
  product review owns the copy and placement of the rationale.
- **D6 — Subscription registry (new stored data).** One table, one row per device UnifiedPush
  endpoint: id, endpoint (unique, http/https URL only), optional device label, created_at,
  updated_at; migration `013_push_subscriptions.sql`. Routes (Bearer `get_api_key`, P16):
  `POST /notifications/subscriptions` upserts by endpoint and returns the id;
  `DELETE /notifications/subscriptions/{id}` removes it. The app stores the subscription id in
  shared preferences and removes the subscription on Unpair (best effort; a stale row becomes a
  failed publish that is logged and dropped). Rejected: no server storage — then the server has
  no destination to publish to. A push subscription is a destination, not a credential; the API
  token stays the only credential.
- **D7 — Notification publisher on the event bus.** A new module subscribed in
  `_subscribe_services` to `goal.completed`, `goal.failed` and the new
  `EventTypes.CONSENT_REQUESTED`; it POSTs the payload to each registered endpoint with a short
  timeout, logs and drops failures, and never blocks a turn or a goal. It dedupes by the D3 key
  as a safety net, and the duplicate terminal emission from `AgentLoop.run_goal` (P8) is
  subtracted at the source: `ExecutionModule` stays the only owner of `goal.started` /
  `goal.completed` / `goal.failed` (it persists the status), `AgentLoop` keeps `goal.progress`.
  Rejected: dedupe-only in the publisher — the duplicate emission is debt the feature would
  otherwise preserve.
- **D8 — The consent halt publishes itself.** When the loop yields `ConsentRequestedEvent` it
  also publishes `consent.requested` on the event bus (`session_id`, `tool_name`,
  `tool_call_id`, `question`). This covers both the streaming and the drain chat paths in one
  place, and goals never emit it because they never halt (P9).
- **D9 — Pending consent is readable so the frozen card survives a reopen.** New read-only route
  `GET /sessions/{session_id}/pending-consent` (Bearer): 200 with `session_id`, `tool_name`,
  `tool_call_id`, `question`, `options` (the server's `CONSENT_OPTIONS`) and `expires_at`, or 404
  when there is none or it expired. It reads the `ConsentGate.pending_consent(session_id)`
  (P11). The app calls it when opening a session and renders a frozen `ConsentPart` from the
  server's fields when present; the answer is the next chat message, verbatim label, as today.
  Rejected: rebuilding the card from the stored question text — no call id, no options, and it
  would make the app guess policy; rejected: carrying the options in the notification — the card
  could be stale past the TTL, the server remains the truth.
- **D10 — Wire the consent gate in production.** `src/cortex/main.py` passes the
  `SidecarToolExecutor` (when host access is enabled) as `consent_gate` to `AgentLoop` and
  exposes it in the app state for D9; with host access disabled there is no pending consent and
  D9 answers 404. This closes the P10 gap that makes a reopened consent card unanswerable.
- **D11 — ntfy deployment.** A self-hosted `ntfy` service in `docker-compose.yml`, no Google
  dependencies, reached over the tailnet by the phone and by the `cortex` container for publish;
  the endpoint URL is a capability, accepted only as http/https. The exact image tag, port and
  auth configuration are phase 3's contract.
- **D12 — Navigation stays inside the app.** The app renders its own notifications in both paths
  (local and UnifiedPush delivery), so the tap target travels as notification payload handled by
  the app's tap callback and cold-start launch details. No public `cortex://` URI scheme is added
  in v1: it would be another externally reachable surface with no second consumer. A consent tap
  opens Chat on `session_id` and fetches the pending card (D9); a goal tap opens
  `GoalDetailScreen(goal_id)` by id (P13).
- **D13 — Notifications are hints, not records.** No notification table, no outbox, no retry
  queue, no history: the goal, the session and the pending consent remain the source of truth,
  and a lost notification loses nothing. Rejected: persistence and replay — it adds stored state
  for an alert whose subject already exists in the database.
- **D14 — Docs follow in the same implementation PR.** `docs/specs/mobile-app.md` line 307
  ("no push") and line 346 ("Not done": push notifications) are updated there; ADR-0032 gains a
  consequence note: the notification feature adds server surfaces and the app still consumes,
  owns no policy and no truth. This spec and ADR-0034 record the decision now.

## Testing Decisions

Good tests pin external behaviour through the seams that already exist or that this feature
introduces; no test needs a device, a server or an ntfy process.

- **App (Dart, `flutter test`).** New pure seams injected through Riverpod: `NotificationGateway`,
  `AppPresence` and the UnifiedPush registrar. The fake gateway records raised notifications and
  their keys; tests pin: a backgrounded turn entering `complete`, `failed` or `awaitingAnswer`
  raises exactly one notification; the same transition while resumed raises none; a polled goal
  reaching terminal raises one only while its screen is alive and the app is not resumed; the
  same key raises a notification with the same id (replace, not duplicate); a tap on a goal key
  opens the goal detail; a tap on a consent key opens the session and renders the frozen card
  from a fake pending-consent response with the server's options; a consent notification carries
  no approve/deny action; unknown payload kinds and missing fields are ignored; permission
  rationale is shown before the OS request and denied state is shown in Status; pairing
  registers and Unpair removes the subscription; endpoint rotation re-registers. One contract
  test reads the Python payload kinds/fields and `CONSENT_OPTIONS` from source, like
  `test/consent_options_test.dart`.
- **Server (`pytest`).** Publisher tests with a fake HTTP transport: one POST per endpoint per
  event, JSON body equals the contract, duplicate key publishes once, an unreachable endpoint
  logs and does not raise, an empty registry makes no call. Subscription routes: 401 without a
  token, upsert by endpoint yields one row, delete removes it, non-http(s) endpoint rejected.
  Pending-consent route: 404 when none/expired, 200 with the question and `CONSENT_OPTIONS`
  when pending. Loop tests: `consent.requested` is published once on a consent halt and never on
  a normal turn; a completed/failed goal is published once (after D7's subtraction). Existing
  seams are preferred: `EventBus`, httpx `MockTransport` (as `access_client` tests do), FastAPI
  `TestClient`, Riverpod overrides and `MockClient`.
- **Not tested here.** Real delivery to a phone through ntfy and the Android 13 permission dialog
  need a device; like `mobile-app.md`, that check is named unverified, not claimed.

## Out of Scope

- iOS.
- FCM or any Google service, `google-services.json`.
- Notification actions that answer consent or run anything from the shade (ADR-0032).
- Push for `ask_user` when the app is not running (#249 names goal end and consent request;
  local notifications cover `ask_user` while the app is alive).
- Notification persistence, history, outbox or retries in Cortex (D13).
- A foreground service or background polling (none added).
- Rich notification features beyond one notification per event key (reply-from-notification,
  channels/categories, custom sounds); phase 2 may refine copy and layout only.

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Notification` | yes — raised by an event, shown, replaced/suppressed, tapped or dismissed | required, see [Notification](#state-machine--notification) |
| `PushSubscription` | yes — registered by pairing, replaced on endpoint rotation, removed on unpair | required, see [PushSubscription](#state-machine--pushsubscription) |
| `Goal` | yes — existing `GoalStatus` (pending → running → completed/failed · paused) | existing, not changed: the notification fires on the terminal transition and adds no state |
| `PendingConsent` | yes — existing TTL-held record: created on a halt, answered or expired | existing, not changed: the notification fires on creation, D9 exposes it read-only |
| `Turn` (app) | yes — existing `TurnStatus` (streaming → complete · failed · incomplete · awaitingAnswer) | existing, not changed: the local notification fires on entering a terminal/halted status |
| `NotificationPermission` | no — the OS owns it; the app reads it on demand and requests it, nothing is stored as an app state | — |

### Elements

Design-time rows are marked; the phase 3 architecture and the as-built model fill their code
addresses.

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatController` | entity | `mobile/lib/src/state/chat_controller.dart` | `chat_controller.dart:23` |
| `GoalDetailController` | entity | `mobile/lib/src/state/providers.dart` | `providers.dart:181` |
| `HomeShell` | module | `mobile/lib/src/ui/home_shell.dart` | `home_shell.dart:41` |
| `AppPresence` | symbol | design-time — app lifecycle state notifier | — |
| `NotificationGateway` | module | design-time — app notification seam | — |
| `PushEndpointRegistrar` | module | design-time — UnifiedPush endpoint seam | — |
| `ExecutionModule` | module | `src/cortex/execution/module.py` | `module.py:310`, `:328`, `:349` |
| `AgentLoop` | module | `src/cortex/agentic/loop.py` | `loop.py:414` |
| `EventBus` | module | `src/cortex/events/bus.py` | `bus.py:1` |
| `CONSENT_REQUESTED` | symbol | design-time — `EventTypes.CONSENT_REQUESTED` | `src/cortex/events/types.py` |
| `NotificationPublisher` | module | design-time — bus subscriber publishing to endpoints | — |
| `SubscriptionsRoute` | route | design-time — `POST /notifications/subscriptions`, `DELETE /notifications/subscriptions/{id}` | — |
| `PendingConsentRoute` | route | design-time — `GET /sessions/{id}/pending-consent` | — |
| `PushSubscription` | entity | design-time — table `push_subscriptions` | `migrations/013_push_subscriptions.sql` |
| `PendingConsent` | entity | `src.cortex.tools.access_client.PendingConsent` | `access_client.py:59` |
| `ntfy` | external | design-time — self-hosted ntfy compose service | `docker-compose.yml` |
| `UnifiedPush` | external | ntfy Android app as UnifiedPush distributor | — |

### Flow — local notifications (app alive)

```mermaid
flowchart LR
  T[Turn in flight, app backgrounded] --> E{Turn ends}
  E -->|complete, failed or awaitingAnswer| G[NotificationGateway]
  P[GoalDetailScreen poll alive] -->|goal reaches terminal| G
  G -->|key already shown| R[Replace same notification id]
  G -->|app resumed and screen visible| S[Suppressed]
  G -->|app not resumed| N[Local notification]
  N -->|tap| O{kind}
  O -->|turn/consent| C[Chat opens session]
  O -->|goal| D[GoalDetailScreen by goal_id]
```

### Flow — push notifications (app not running)

```mermaid
flowchart LR
  S1[Server event: goal terminal or consent requested] --> P[NotificationPublisher]
  P -->|read endpoints| DB[(push_subscriptions)]
  P -->|POST payload to each endpoint| NT[Self-hosted ntfy]
  NT --> D[ntfy app: UnifiedPush distributor]
  D -->|deliver message| A[Cortex app: push receiver]
  A --> G[NotificationGateway]
  G --> N[Local notification]
  N -->|tap| K{kind}
  K -->|goal_terminal| GD[GoalDetailScreen goal_id]
  K -->|consent_pending| CS[Chat opens session_id]
  CS --> PC[GET pending-consent]
  PC -->|200| F[Frozen consent card, server labels]
  PC -->|404| Q[Stored question as text, composer active]
```

### State machine — Notification

```mermaid
stateDiagram-v2
  %% Notification
  [*] --> Raised: event (turn end/halt, goal terminal, consent pending)
  Raised --> Suppressed: app resumed and screen visible
  Raised --> Shown: app not resumed, or push delivery
  Shown --> Shown: same key arrives again (replace in place)
  Shown --> Tapped: user taps
  Shown --> Dismissed: user dismisses
  Tapped --> [*]: navigate to session or goal
  Dismissed --> [*]
  Suppressed --> [*]
```

### State machine — PushSubscription

```mermaid
stateDiagram-v2
  %% PushSubscription
  [*] --> Registered: pairing registers UnifiedPush endpoint
  Registered --> Registered: endpoint rotated (upsert by endpoint)
  Registered --> [*]: Unpair removes the subscription
```

## Design answers

| # | Question | Answer |
|---|---|---|
| Q1 | Which transport carries background notifications when the app is closed? | 2026-12-28, owner in chat — "ntfy self-hosted (Recommended)" |

The chosen answer, restated without quoting further: self-hosted ntfy on the server (tailnet)
publishing server-side events; the ntfy app as UnifiedPush distributor on the phone; no Google.
Local notifications for foreground events, push for background events; a consent notification
only opens the app on the session and never approves from it (ADR-0032). Scope is issue #249.

## Further Notes

- Sources of truth: the API shapes in `src/cortex/api/routes/*.py` and `schemas.py`; the consent
  labels and parser in `src/cortex/shared/access.py` (`CONSENT_OPTIONS`,
  `parse_consent_reply`); the loop's events in `docs/specs/agentic-loop.md`; the parent client
  contract in `docs/specs/mobile-app.md` and ADR-0032; the transport decision in ADR-0034.
- Falsified premises this design turns into work: P10 (`main.py` wires the consent gate) and
  P12 (the pending-consent read rebuilds the frozen card). P8 is subtracted (one terminal goal
  emitter). These are named in `## Implementation Decisions` so phase 4 can ticket them.
- Phase 3 must pin: the exact payload field names and the Dart/Python contract test, the ntfy
  service configuration and port on the tailnet, the UnifiedPush Flutter integration seam and
  the subscription route shapes.
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "ntfy self-hosted (Recommended)" | sha256:38cb0946020562552134bec0e5c28adfa3d0df2596b8360369eba95514b9dfb7 | sig:UlO8cr3BJqY4la7iBbbIS9fSe+LsZwMgOAGdwuMtbBzoeEZDC5cVkKSaqa7MkIVfdUi3uD7cy14khxVyjTW/Bw== |
