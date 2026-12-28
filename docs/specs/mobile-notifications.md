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
  `tool_call_id`, `question`, `options` (the server's `CONSENT_OPTIONS`); no expiry timestamp (the
  pending lives on the executor's monotonic clock; expired reads 404), or 404 when there is none
  or it expired. It reads the `ConsentGate.pending_consent(session_id)` (P11). The app calls it
  when opening a session and renders a frozen `ConsentPart` from the server's fields when present;
  the answer is the next chat message, verbatim label, as today.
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

## System Architecture

Classification: a new server module (`cortex.notifications`), three new HTTP contracts, one new
table (one migration) and one new compose service; on the phone, one notification gateway seam,
one UnifiedPush endpoint seam and one pure payload decoder. Modular-monolith branch: **FEATURE**
— the monolith already carries the modules and the fitness function (`pyproject.toml`
import-linter `layers` + `acyclic_siblings` + one `protected` contract per module, pinned by
`tests/unit/test_module_boundaries.py` and run by CI's `Boundaries` job). The contracts live
here; the flow, sequence and state diagrams live in `## Model` below.

### Module map

#### Server (`cortex`, modular monolith)

`cortex.notifications` joins the `modules` group (7) of the enforced order. It depends only on
`events` and `db` (primitives, 8) and is imported only by `api` (2) and `main` (1).

| Module | Bounded context (CONTEXT.md) | Published interface (door) | Owns (stored data) | Depends on | Publishes events |
|---|---|---|---|---|---|
| `notifications` (new, `src/cortex/notifications/`) | Notifications — Notification, Notification event, Push subscription | `cortex.notifications`: `PushSubscription`, `PushSubscriptionRepository`, `InMemoryPushSubscriptionRepository`, `PostgresPushSubscriptionRepository`, `Notification`, `NotificationKind`, `notification_for_event`, `NotificationPublisher`; `models.py` and `interfaces.py` stay open | `push_subscriptions` (new table; this module alone reads and writes it) | `events` (`BaseEvent`, `EventTypes` names), `db` (`DbSession`), third-party `httpx` | none — it reacts to in-process events and publishes outbound HTTP to registered endpoints |

Edges added, all downward and declared (rest of the graph unchanged):

| From → To | Layers | What crosses |
|---|---|---|
| `api` → `notifications` | 2 → 7 | the subscription routes call `PushSubscriptionRepository.upsert` and `.remove` |
| `main` → `notifications` | 1 → 7 | builds `PostgresPushSubscriptionRepository` and `NotificationPublisher`; registers the bus subscriptions; puts both in the app-state dict |
| `notifications` → `events` | 7 → 8 | `BaseEvent` typing and the `EventTypes` names the publisher reacts to |
| `notifications` → `db` | 7 → 8 | `DbSession` for `push_subscriptions` |
| `api` → `agentic` | 2 → 4 (new import, downward) | the pending-consent dependency and route type the gate as `ConsentGate` (type-only import from `cortex.agentic.consent`) |
| `agentic` → `events` | 4 → 8 (existing edge) | publishes the new `EventTypes.CONSENT_REQUESTED` event |

Fitness-function deltas the implementation carries (all under CI's `uv run lint-imports`):

- `pyproject.toml` `layers`: add `cortex.notifications` to the `modules` group string.
- `pyproject.toml` new contract `notifications internals are private to notifications`
  (`protected`: `cortex.notifications.repository`, `cortex.notifications.publisher`;
  `allowed_importers = ["cortex.notifications", "cortex.main", "cortex.cli"]`).
- `pyproject.toml` `shared kernel imports no module` (`forbidden`): add `cortex.notifications` to
  `forbidden_modules` (the test derives the expected set from the filesystem);
  `the container never imports the host access sidecar`: add `cortex.notifications` to
  `source_modules`.
- `tests/unit/test_module_boundaries.py` `DOOR_MODULES` gains `"notifications"`;
  `tests/unit/test_module_doors.py` gains the `notifications` door rows (`SURFACES`,
  `PUBLISHED`).
- `docs/specs/architecture.md` and the generated `docs/models/README.md` follow
  (`python3 guards/system_map.py --write`).

#### Client (`mobile/`, Dart — no import-linter; the seams are Riverpod/constructor-injected)

| Home (`mobile/lib/src/`) | Holds | Kind |
|---|---|---|
| `api/cortex_api.dart`, `api/models.dart` | `registerPushSubscription(endpoint, deviceLabel)`, `removePushSubscription(id)`, `pendingConsent(sessionId)` (404 → null); `PushSubscription` and `PendingConsent` parsed leniently | API client |
| `platform/payload.dart` | the `NotificationKind` constants, `decodeNotificationPayload(String)` (unknown kind or missing field → null, never throws), `notificationText(...)` composing title and clamped body | pure Dart |
| `platform/background.dart` | the `--unifiedpush-bg` headless entrypoint: `isUnifiedPushBackground`, `appNotificationFromPayload` (decoded payload → `AppNotification`, the one mapping the notification center shares), `runUnifiedPushBackground` (starts the UnifiedPush registrar and posts each payload through the gateway) | entry point |
| `platform/notifications.dart` | `AppNotification`, `NotificationTarget`, `NotificationGateway` interface, `LocalNotificationGateway` (plugin behind the seam), permission read/request/open-system-settings | platform seam |
| `platform/unified_push.dart` | `PushEndpointRegistrar` interface and `UnifiedPushRegistrar` (UnifiedPush SDK behind the seam) | platform seam |
| `platform/presence.dart` | `AppPresence` — the `resumed` flag fed by `HomeShell.didChangeAppLifecycleState` | app state |
| `state/notifications_bootstrap.dart` | the thin `main.dart`-visible wrapper over `platform/background.dart` (module map: `main` imports `state`, not `platform`) | entry point |
| `state/notification_center.dart` | `NotificationCenter` (Riverpod notifier): the D3 keys and notification ids, suppression while resumed, tap navigation, device register/unregister, push receive | app state |
| `state/providers.dart` | permission and push-subscription providers read by Status and pairing | app state |
| `storage/push_subscription_store.dart` | the subscription id beside the pair (`cortex.push_subscription_id`) and the one-time rationale flag (`cortex.notifications_rationale_shown`) | storage |

New runtime packages: `flutter_local_notifications` (local notifications, tap payload and launch
details) and the UnifiedPush Flutter SDK; both sit behind the seams above, so widget tests never
load a plugin. The manifest gains `POST_NOTIFICATIONS`; the plugins' Android components arrive
through manifest merge; no foreground service and no polling are added.

### Endpoint contracts

```text
POST /notifications/subscriptions
  Auth: Bearer API token (get_api_key) → 401 missing/invalid
  Request:
    {"endpoint": string,            // absolute http/https URL, no whitespace, ≤ 2048 chars
     "device_label"?: string|null}  // optional, ≤ 120 chars
  Response 200 (upsert by endpoint; the same endpoint returns the same row and id —
                L-012 idempotent, and an absent device_label keeps the stored one):
    {"id": uuid, "endpoint": string, "device_label": string|null,
     "created_at": ISO-8601, "updated_at": ISO-8601}
  Errors: 401 unauthorized
          422 validation (missing endpoint, non-http(s) scheme, empty host, over length)

DELETE /notifications/subscriptions/{subscription_id}
  Auth: Bearer API token → 401
  Response 204 No Content, always — an unknown id is a no-op, so an Unpair retry converges
  Errors: 401 unauthorized; 422 invalid uuid path parameter

GET /sessions/{session_id}/pending-consent
  Auth: Bearer API token → 401
  Response 200 (an answerable, unexpired PendingConsent exists for the session):
    {"session_id": uuid,
     "tool_name": string,           // PendingConsent.call.name
     "tool_call_id": string,        // PendingConsent.call.id
     "question": string,
     "options": string[]}           // list(CONSENT_OPTIONS), in order
  Errors: 401 unauthorized
          404 {"detail": {"error": "not_found", "detail": "No pending consent"}}
              — none pending, expired, or host access disabled (no gate)
          422 invalid uuid path parameter
  Read-only: never creates, answers or extends a pending consent. No expiry field is returned:
  PendingConsent.expires_at sits on the executor's monotonic clock, not wall time.
```

### Outbound push contract (server → UnifiedPush endpoint)

```text
POST <endpoint>                      // the registered UnifiedPush endpoint URL
  Headers: Content-Type: application/json
  Body:    {"kind": "goal_terminal", "goal_id": string,
            "status": "completed"|"failed", "description": string,
            "message": string|null, "error": string|null}
        |  {"kind": "consent_pending", "session_id": string,
            "tool_name": string, "tool_call_id": string, "question": string}
  2xx: accepted; the body is not read and no retry is attempted
  Non-2xx, timeout (5 s) or transport error: logged and dropped — no retry, no outbox (D13)
```

The payload is facts, never rendered text (title/body are composed by the app). A consent payload
carries no answer, option or action field. The distributor treats the body as opaque and wakes
the app, which decodes it; `kind` values and field names are pinned on both sides: a Python
test pins the exact wire keys, and a Dart test reads the `KIND_*` constants from
`src/cortex/notifications/models.py` the way `test/consent_options_test.dart` reads
`CONSENT_OPTIONS`.

### Event contracts (in-process, EventBus)

| Event | Emitter | Payload | Subscriber semantics |
|---|---|---|---|
| `goal.completed` | `ExecutionModule.run_goal` (the only emitter after D7) | `{goal_id: str, description: str, message: str, iterations: int, timestamp: float}` — `description` is added to today's payload | reacts after the goal row is persisted; the bus awaits the handler, so the publisher only schedules delivery and returns |
| `goal.failed` | `ExecutionModule.run_goal` (the only emitter after D7) | `{goal_id: str, description: str, error: str, timestamp: float}` — `description` is added | same |
| `consent.requested` (new `EventTypes.CONSENT_REQUESTED = "consent.requested"`) | `AgentLoop.stream_chat`, when it yields `ConsentRequestedEvent` | `{session_id: str, tool_name: str, tool_call_id: str, question: str}` | after the halt; chat only — a goal run never halts (P9) and never emits it |

No cross-module transaction and no outbox: every notification is a reaction after the emitting
write has committed, and a lost notification loses nothing (D13).

### Data model

One new table, additive only, idempotent DDL (the pre-migration backup is the runner's, ADR-0021):

```sql
-- 013_push_subscriptions.sql
-- The push destinations of issue #249. Additive only; idempotent guards make re-runs safe.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    endpoint TEXT NOT NULL UNIQUE
        CHECK (length(endpoint) <= 2048 AND endpoint ~* '^https?://'),
    device_label TEXT CHECK (device_label IS NULL OR length(device_label) <= 120),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

The repository upserts with `INSERT … ON CONFLICT (endpoint) DO UPDATE SET device_label =
COALESCE(EXCLUDED.device_label, push_subscriptions.device_label), updated_at = NOW() RETURNING
…`, so a repeat registration keeps the row id. No other table changes; no notification,
outbox or delivery row exists (D13). `push_subscriptions` is owned by `cortex.notifications`:
the repository is its only reader and writer.

### System invariants

| ID | Invariant (law) | Negation → test | Verified in | Scope |
|---|---|---|---|---|
| N-1 | A consent notification is navigation only: the `consent_pending` payload and the app's push path carry no answer, option or action, and no push message ever answers a pending consent | the payload has an answer/action/option key, or a push message alone marks a consent answered | `tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_payload_has_no_answer_fields`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_wire_payload_is_facts_not_rendered_text`, `tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions` | local |
| N-2 | The consent labels are the server's: the pending-consent route answers exactly `CONSENT_OPTIONS` in order, and the reopened card sends the exact label it shows as the next chat message | route options differ from `CONSENT_OPTIONS`; the card renders an option not from the response or sends a normalised answer | `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_the_gate_record_and_server_options`, `tests/unit/test_mobile_notifications.py::test_dart_consent_options_equal_python_source`, `tests/unit/agentic/test_loop_consent.py::TestConsentOptions::test_every_option_parses_back_to_a_decision` | local |
| N-3 | Pending-consent read truth: `GET /sessions/{id}/pending-consent` answers 200 iff an answerable, unexpired pending exists for that session, 404 otherwise (none, expired, host access disabled), and never creates, answers or extends one | 200 with no pending or an expired one; 404 with a live pending; the route mutates the gate | `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_route_truth` | local |
| N-4 | One notification per event key: the publisher posts at most one request per endpoint per idempotency key (`goal:<goal_id>:<status>`, `consent:<session_id>:<tool_call_id>`), and the app maps a key to exactly one Android notification id, so a duplicate replaces in place | a repeated event produces two posts to an endpoint, or the app shows two notifications for one key | `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_dedupes_by_key`, `tests/unit/test_mobile_notifications.py::test_dart_payload_key_templates_match_python_keys`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses` | local |
| N-5 | A notification never blocks or breaks the loop or a goal: the bus handler returns before any network I/O, an unreachable or erroring endpoint is logged and dropped, and an empty registry makes no call | `handle_event` awaits the HTTP call; an endpoint error raises into the event bus or delays a goal's terminal event | `tests/unit/test_notifications.py::TestNotificationPublisher::test_handler_schedules_and_returns_before_the_post_completes`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_unreachable_endpoint_is_logged_and_not_raised` | local |
| N-6 | Terminal goal events are published exactly once: `ExecutionModule` is the only emitter of `goal.completed` and `goal.failed`, and `AgentLoop.run_goal` emits no terminal goal event (the D7 subtraction from P8) | a completed goal yields two `goal.completed` events, or a terminal goal yields none | `tests/unit/execution/test_module.py::TestExecutionModuleTerminalEvents::test_a_goal_publishes_one_terminal_event`, `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_run_goal_publishes_no_terminal_goal_or_consent_event` | local |
| N-7 | A consent halt publishes `consent.requested` exactly once with `{session_id, tool_name, tool_call_id, question}`; a normal chat turn and a goal run never publish it | no event on a consent halt; an event on a normal turn or a goal run | `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_consent_halt_publishes_consent_requested_once`, `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_a_normal_turn_publishes_no_consent_requested` | local |
| N-8 | Subscription routes require a valid Bearer token, an endpoint is accepted only as an absolute http/https URL ≤ 2048 chars, and upsert by endpoint is idempotent (one row, same id) | a missing/bad token gets 2xx; a non-http(s) endpoint is stored; a repeat registration adds a row or changes the id | `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_subscription_routes_require_bearer_token`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_non_http_endpoint_is_rejected`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent` | local |
| N-9 | Local notifications fire only while the app is not in front: a turn entering `complete`/`failed`/`awaitingAnswer` and a polled goal reaching terminal raise a notification iff `AppPresence` is not resumed | a notification while the app is resumed, or none while backgrounded | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses`, `tests/unit/test_mobile_notifications.py::test_dart_notification_center_suppresses_while_resumed` | local |
| N-10 | Notifications are hints, not records: the schema adds `push_subscriptions` and nothing else, and the publisher persists no notification row | a new table other than `push_subscriptions`, or a persisted notification / outbox row | `tests/unit/test_notifications.py::test_schema_adds_only_push_subscriptions` | local |
| N-11 | The wire payload carries facts, not presentation: it has `kind`, target ids and fact fields — no title/body/rendered text — and the app ignores unknown kinds and missing fields without crashing | a title/body key in the payload; an unknown kind throws or shows a notification | `tests/unit/test_notifications.py::TestNotificationForEvent::test_wire_payload_is_facts_not_rendered_text`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_unmapped_or_incomplete_events_return_none`, `tests/unit/test_mobile_notifications.py::test_dart_wire_kind_constants_equal_python_source` | local |
| N-12 | The consent gate is wired in production: with host access enabled `AgentLoop` receives the `SidecarToolExecutor` as `consent_gate` and the pending-consent route reads that same gate, so a label sent as the next chat message resolves the pending | `AgentLoop` built without a gate while access is enabled, the route reading a different gate, or a label that does not resolve | `tests/unit/test_main_wiring.py::test_agent_loop_gets_the_consent_gate_when_access_is_enabled` | local |
| N-13 | One module, one bounded context: `cortex.notifications` is the single owner of push destinations and notification publishing | subscription SQL or endpoint publishing appears in another module | `tests/unit/test_notifications.py::test_push_subscriptions_is_owned_by_notifications_module` | global |
| N-14 | Published interface only: other modules import `cortex.notifications` through its door, never `repository` or `publisher` | an import of `cortex.notifications.repository` or `cortex.notifications.publisher` from outside the allowed importers | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package`, `tests/unit/test_module_doors.py::test_a_door_publishes_the_object_its_implementation_holds`, `tests/unit/test_mobile_notifications.py::test_no_container_module_imports_notifications_internals` | global |
| N-15 | Data ownership: `push_subscriptions` belongs to `cortex.notifications` alone; no other module reads or writes it | another module's source names `push_subscriptions` or queries it | `tests/unit/test_notifications.py::test_push_subscriptions_is_owned_by_notifications_module` | global |
| N-16 | Acyclic dependencies: the module graph is a DAG and every edge is declared — `notifications` depends only on `events` and `db` and is imported only by `api` and `main` | an import upward from `notifications`, a cycle, or an edge missing from the map | `tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list`, `tests/unit/test_mobile_notifications.py::test_notifications_module_imports_only_events_and_db` | global |
| N-17 | Call for an answer, event for a reaction: the API calls the published repository for register/remove and the gate for the pending read; the publisher only reacts to bus events, after the emitter's write, and no transaction spans modules | `notifications` imports `execution`, `agentic`, `goals` or `sessions` to call them; a transaction spans two modules; an outbox appears | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package`, `tests/unit/test_notifications.py::test_schema_adds_only_push_subscriptions`, `tests/unit/test_mobile_notifications.py::test_notifications_module_imports_only_events_and_db` | global |
| N-18 | Thin shared kernel: no domain concept is added to `cortex.shared`; the event name lives in `cortex.events.types` and the consent vocabulary stays in its existing module | `cortex.shared` imports a module or gains a notification concept | `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module`, `tests/unit/test_module_boundaries.py::test_shared_imports_nothing_from_cortex` | global |
| N-19 | Tested through the published interface: the notifications tests enter through its door and replace db/HTTP at their seams; other modules' tests replace notifications at its interface | a test imports `cortex.notifications.repository` or `publisher`, or patches its internals | `tests/unit/test_module_doors.py::test_each_door_lists_what_it_publishes`, `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package`, `tests/unit/test_mobile_notifications.py::test_notifications_tests_enter_through_the_published_interface` | global |

### Architecture notes

- **Publisher delivery is scheduled, not awaited.** `EventBus.publish` awaits its handlers
  (`asyncio.gather`), so an inline HTTP POST would make a goal completion — and a chat turn —
  wait on an unreachable endpoint. `NotificationPublisher.handle_event` builds the
  `Notification`, schedules one tracked background delivery task (strong references held, like
  `ExecutionModule._goal_tasks`) and returns; the task resolves endpoints, dedupes, POSTs with a
  5 s timeout and logs failures. `CortexApp.shutdown` cancels in-flight deliveries before the
  pool closes.
- **Wiring in `src/cortex/main.py`.** Build `PostgresPushSubscriptionRepository()` and
  `NotificationPublisher(repository=subscriptions, transport=…)`; subscribe `publisher.handle_event`
  to `EventTypes.GOAL_COMPLETED`, `EventTypes.GOAL_FAILED` and `EventTypes.CONSENT_REQUESTED` in
  `_subscribe_services`; put `push_subscriptions` and `notification_publisher` in the app-state
  dict. Set `consent_gate = base_executor if settings.access.enabled else None`, pass it to
  `AgentLoop(consent_gate=…)` and store `state["consent_gate"] = consent_gate` for the
  pending-consent route (D10). When host access is disabled there is no gate and the route
  answers 404.
- **Event payload additions.** `ExecutionModule.run_goal` adds `description` to the
  `goal.completed` and `goal.failed` payloads (today's carry `message`/`error` and `timestamp`);
  `AgentLoop.run_goal` loses its duplicate terminal `goal.started` / `goal.completed` /
  `goal.failed` emissions (D7) and keeps `goal.progress`. `EventTypes.CONSENT_REQUESTED =
  "consent.requested"` joins `src/cortex/events/types.py`.
- **No `.env` or config slice.** Nothing new is configured: endpoints live in the table, and a
  publish to zero endpoints is a no-op. The only compose knob is `NTFY_HOST_PORT`.
- **ntfy service.** The default compose up gains an `ntfy` service (`binwiederhier/ntfy`, tag
  pinned in phase 5, `serve` with `docker/ntfy/server.yml` mounted read-only, `base-url` set to
  the tailnet address). Its HTTP port is published like Cortex's own (`${NTFY_HOST_PORT:-8090}:80`),
  so the phone reaches `http://<tailnet-ip>:8090` while it reaches Cortex on `:8000`; the `cortex`
  container publishes to the same URL through the host's tailnet route. No `depends_on` and no
  health gate: notifications are hints and Cortex must start without ntfy. No ntfy auth/ACL in
  v1 — the tailnet is the trust boundary (residual risk: any tailnet peer that knows a topic can
  publish or subscribe; an ntfy ACL/token is a follow-up, not a requirement of #249).
- **Frozen card on reopen.** `ChatController.openSession` keeps the stored history as it is and
  then asks `GET /sessions/{id}/pending-consent`: while the call is in flight the screen shows the
  loading card; 200 appends a frozen `ConsentPart` built from the response (`toolName`,
  `toolCallId`, `question`, `options` from the server) and sets `awaitingAnswer`; 404 or an error
  leaves the stored question as plain text with the composer active. The answer is the next
  message, verbatim label, unchanged.
- **Pairing and Unpair.** After a successful save the app starts the UnifiedPush registrar and
  `POST`s the endpoint (best effort; the subscription is independent of the notification
  permission). The endpoint is stored with the returned id in `cortex.push_subscription_id`; an
  endpoint change registers the new endpoint and removes the old subscription (best effort; a
  failed removal never blocks storing the new id), so one row remains server-side; Unpair calls
  `DELETE` and clears the stored id. A failed registration or removal is logged and never blocks
  pairing.
- **Android permission and plugins.** `POST_NOTIFICATIONS` in the manifest; the rationale sheet
  asks first and only its primary button triggers the system dialog; the broadcast receiver and
  whatever the UnifiedPush SDK needs arrive through manifest merge. Cold-start delivery depends
  on the distributor (the ntfy app) waking the app process — verified on a device in phase 6.
- **Docs in the same PR.** `docs/specs/mobile-app.md` lines 307 and 346 (P15), the ADR-0032
  consequence note, `docs/specs/architecture.md`, and `docs/models/README.md` (regenerated).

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
  registers and Unpair removes the subscription; endpoint rotation registers the new endpoint
  and removes the old subscription so one row remains. The background suite
  (`test/notifications_background_test.dart`) pins the `--unifiedpush-bg` flag check, the shared
  `appNotificationFromPayload` mapping for both kinds and malformed payloads, and the injected
  registrar wiring of `runUnifiedPushBackground`. One contract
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

## Tickets

Published as five tracer-bullet sub-issues of #249 on the GitHub tracker, in dependency order
(`ready-for-agent`). Work the frontier: a ticket can start as soon as its blockers are done.

- #258 — Server: push subscriptions, notification publisher and the goal push path. Blocked by: none. Delivers `cortex.notifications` (door, models, interfaces, in-memory and Postgres repositories, publisher), migration `013_push_subscriptions.sql`, `POST /notifications/subscriptions` and `DELETE /notifications/subscriptions/{id}`, the `goal_terminal` push on `goal.completed` / `goal.failed` (with `description` added and the duplicate terminal emission removed so `ExecutionModule` is the sole emitter), the scheduled non-blocking delivery with dedupe and timeout, the self-hosted `ntfy` compose service, and the fitness-function deltas for the new module. Pins N-4, N-5, N-6, N-8, N-10, N-11, N-13 to N-19 (the module laws).
- #259 — Server: the consent halt event, pending-consent read and the wired consent gate. Blocked by: #258. Delivers `EventTypes.CONSENT_REQUESTED` emitted once by `AgentLoop` on a consent halt, the `consent_pending` push payload (no answer/option/action), `GET /sessions/{session_id}/pending-consent` (200 with `CONSENT_OPTIONS`, 404 none/expired/disabled, read-only), and the `consent_gate` wiring in `main.py` (the `SidecarToolExecutor` passed to `AgentLoop` and exposed in app state). Pins N-1 (server), N-2 (server), N-3, N-7, N-12.
- #260 — Android: local notifications for foreground turns and goals, permission and the Status section. Blocked by: none. Delivers `POST_NOTIFICATIONS`, the rationale bottom sheet after pairing, the notification gateway seam, the app presence flag and the notification center with key-derived ids, local notifications for a backgrounded turn ending/halting and a polled goal reaching terminal, suppression while resumed, and the Status Notifications section (permission row and push row) with the denied state supported. Pins N-4 (app), N-9.
- #261 — Android: push — UnifiedPush subscription, payload decoding and goal notification navigation. Blocked by: #258, #260. Delivers the UnifiedPush endpoint seam and SDK, endpoint registration after pairing (best effort, independent of the permission), rotation and Unpair removal, the pure payload decoder and app-composed title/body (unknown kinds ignored), push messages through the same gateway/keys (local + push dedupe), tap opening the goal detail screen by id and opening Chat on a session for a consent payload, plus the `mobile-app.md` and ADR-0032 doc updates. Pins N-4, N-11.
- #262 — Android: consent notification, tap-to-session and the frozen card on reopen. Blocked by: #259, #261. Delivers `pendingConsent(sessionId)` and the `PendingConsent` model, the session-open fetch with the loading state, the frozen consent card built from the server's tools, question and options, the 404/error fallback to the stored question text, the navigation-only consent notification, and the verbatim-label answer resolving the pending. Pins N-1 (app), N-2 (app).

Note: ticket #258's original wording "M-1 to M-7" means the module laws N-13..N-19.

## Traceability

| RF | Tests | NFR |
|---|---|---|
| AC-1 | `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_subscription_routes_require_bearer_token`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_register_returns_the_row_with_exact_response_fields`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_non_http_endpoint_is_rejected`, `tests/unit/api/test_notifications_routes.py::TestRemoveSubscription::test_delete_existing_and_unknown_id_return_204` | N-8 |
| AC-2 | `tests/unit/execution/test_module.py::TestExecutionModuleTerminalEvents::test_a_goal_publishes_one_terminal_event`, `tests/unit/execution/test_module.py::TestExecutionModuleTerminalEvents::test_a_failed_goal_publishes_one_terminal_event_with_description`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_goal_completed_maps_to_the_goal_terminal_wire_contract`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_posts_the_wire_payload_once_per_endpoint` | N-6 |
| AC-3 | `tests/unit/test_notifications.py::TestNotificationPublisher::test_handler_schedules_and_returns_before_the_post_completes`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_empty_registry_posts_nothing`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_non_2xx_is_logged_and_dropped`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_unreachable_endpoint_is_logged_and_not_raised`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_repository_read_failure_is_logged_and_dropped` | N-5 |
| AC-4 | `tests/unit/test_notifications.py::test_schema_adds_only_push_subscriptions`, `tests/unit/test_notifications.py::test_push_subscriptions_migration_is_additive_and_constrained`, `tests/unit/test_notifications.py::TestPostgresPushSubscriptionRepository::test_upsert_uses_on_conflict_on_endpoint_and_returns_the_row` | N-10 |
| AC-5 | `tests/unit/test_module_boundaries.py::test_every_module_contract_matches_its_package`, `tests/unit/test_module_doors.py::test_each_door_lists_what_it_publishes`, `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module`, `tests/unit/test_notifications.py::test_push_subscriptions_is_owned_by_notifications_module` | N-14, N-18, N-19 |
| AC-6 | `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_posts_the_wire_payload_once_per_endpoint`, `tests/unit/api/test_notifications_routes.py::TestRemoveSubscription::test_delete_existing_and_unknown_id_return_204` | — |
| AC-7 | `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_dedupes_by_key`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_handler_schedules_and_returns_before_the_post_completes`, `tests/unit/execution/test_module.py::TestExecutionModuleTerminalEvents::test_a_goal_publishes_one_terminal_event`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent`, `tests/unit/test_notifications.py::test_schema_adds_only_push_subscriptions`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_wire_payload_is_facts_not_rendered_text`, `tests/unit/test_notifications.py::test_push_subscriptions_is_owned_by_notifications_module`, `tests/unit/test_module_doors.py::test_a_door_publishes_the_object_its_implementation_holds`, `tests/unit/test_module_boundaries.py::test_whole_map_contracts_carry_no_exception_list`, `tests/unit/test_module_boundaries.py::test_the_shared_kernel_imports_no_module` | N-4, N-5, N-6, N-8, N-10, N-11, N-13, N-14, N-15, N-16, N-17, N-18, N-19 |
| AC-8 | `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_consent_halt_publishes_consent_requested_once`, `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_a_normal_turn_publishes_no_consent_requested`, `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_run_goal_publishes_no_terminal_goal_or_consent_event` | N-7 |
| AC-9 | `tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_requested_maps_to_the_consent_pending_wire_contract`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_payload_has_no_answer_fields`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_dedupes_by_key`, `tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions` | N-1, N-4 |
| AC-10 | `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_route_truth`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_requires_a_bearer_token`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_404_when_the_gate_has_none`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_404_when_the_pending_expired`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_404_when_the_gate_is_disabled` | N-3 |
| AC-11 | `tests/unit/test_main_wiring.py::test_agent_loop_gets_the_consent_gate_when_access_is_enabled`, `tests/unit/agentic/test_loop_consent.py::TestConsentResume::test_approve_re_executes_the_same_call`, `tests/unit/agentic/test_loop_consent.py::TestConsentResume::test_approve_for_this_session_sends_the_session_scope`, `tests/unit/agentic/test_loop_consent.py::TestConsentResume::test_deny_persists_a_permission_denied_result` | N-12 |
| AC-12 | `tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_payload_has_no_answer_fields`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_the_gate_record_and_server_options`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_route_truth`, `tests/unit/agentic/test_loop_consent.py::TestConsentRequestedEvent::test_consent_halt_publishes_consent_requested_once`, `tests/unit/test_main_wiring.py::test_agent_loop_gets_the_consent_gate_when_access_is_enabled`, `tests/unit/test_mobile_notifications.py::test_dart_consent_options_equal_python_source`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses` | N-1, N-2, N-3, N-7, N-12 |
| AC-13 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses` | N-9 |
| AC-14 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses` | N-9 |
| AC-15 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_permission_and_status_witnesses`, `tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications` | — |
| AC-16 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses`, `tests/unit/test_mobile_notifications.py::test_dart_payload_key_templates_match_python_keys` | N-4 |
| AC-17 | `tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses` | N-9 |
| AC-18 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_local_notification_witnesses`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses` | N-4, N-9 |
| AC-19 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses`, `tests/unit/api/test_notifications_routes.py::TestRegisterSubscription::test_upsert_by_endpoint_is_idempotent` | — |
| AC-20 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses`, `tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications` | — |
| AC-21 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses`, `tests/unit/test_mobile_notifications.py::test_dart_payload_key_templates_match_python_keys`, `tests/unit/test_notifications.py::TestNotificationPublisher::test_publisher_dedupes_by_key` | N-4 |
| AC-22 | `tests/unit/test_mobile_notifications.py::test_dart_wire_kind_constants_equal_python_source`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses` | N-11 |
| AC-23 | `tests/unit/test_mobile_notifications.py::test_mobile_manifest_and_pubspec_declare_notifications`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses` | — |
| AC-24 | `tests/unit/test_mobile_notifications.py::test_dart_wire_kind_constants_equal_python_source`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_push_subscription_and_payload_witnesses`, `tests/unit/test_notifications.py::TestNotificationForEvent::test_wire_payload_is_facts_not_rendered_text` | N-4, N-11 |
| AC-25 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses`, `tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions` | N-1 |
| AC-26 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses` | — |
| AC-27 | `tests/unit/test_mobile_notifications.py::test_dart_consent_options_equal_python_source`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses` | N-2 |
| AC-28 | `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses`, `tests/unit/test_mobile_notifications.py::test_dart_consent_flow_has_no_notification_actions` | — |
| AC-29 | `tests/unit/test_notifications.py::TestNotificationForEvent::test_consent_payload_has_no_answer_fields`, `tests/unit/api/test_notifications_routes.py::TestPendingConsent::test_pending_consent_returns_the_gate_record_and_server_options`, `tests/unit/test_mobile_notifications.py::test_dart_consent_options_equal_python_source`, `tests/unit/test_mobile_notifications.py::test_mobile_suite_pins_consent_notification_and_card_witnesses` | N-1, N-2 |

## Delivery

- #258 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/274 · Model: docs/models/mobile-notifications.md · Mutation: mobile-notifications-mutation
- #259 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/274 · Model: docs/models/mobile-notifications.md · Mutation: mobile-notifications-mutation
- #260 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/274 · Model: docs/models/mobile-notifications.md · Mutation: mobile-notifications-mutation
- #261 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/274 · Model: docs/models/mobile-notifications.md · Mutation: mobile-notifications-mutation
- #262 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/274 · Model: docs/models/mobile-notifications.md · Mutation: mobile-notifications-mutation

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Notification` | yes — raised by an event, shown, replaced/suppressed, tapped or dismissed | required, see [Notification](#state-machine--notification) |
| `PushSubscription` | yes — registered by pairing, replaced on endpoint rotation (new endpoint registered, old subscription removed), removed on unpair | required, see [PushSubscription](#state-machine--pushsubscription) |
| `Goal` | no — existing lifecycle unchanged by this feature; the notification only observes its terminal transition | — |
| `PendingConsent` | no — existing lifecycle unchanged by this feature; the notification only observes its creation | — |
| `Turn` (app) | no — existing lifecycle unchanged by this feature; the notification only observes its terminal/halted transition | — |
| `NotificationPermission` | no — the OS owns it; the app reads it on demand and requests it, nothing is stored as an app state | — |

### Elements

Design-time rows are marked; the phase 3 architecture named their code homes (the
`## System Architecture` module map) and the as-built model fills the real line numbers.

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatController` | entity | `mobile/lib/src/state/chat_controller.dart` | `chat_controller.dart:23` |
| `GoalDetailController` | entity | `mobile/lib/src/state/providers.dart` | `providers.dart:181` |
| `HomeShell` | module | `mobile/lib/src/ui/home_shell.dart` | `home_shell.dart:41` |
| `AppPresence` | symbol | design-time — `AppPresence`, `mobile/lib/src/platform/presence.dart` | — |
| `NotificationGateway` | module | design-time — `mobile/lib/src/platform/notifications.dart` | — |
| `PushEndpointRegistrar` | module | design-time — `mobile/lib/src/platform/unified_push.dart` | — |
| `NotificationCenter` | module | design-time — `mobile/lib/src/state/notification_center.dart` | — |
| `NotificationPayload` | module | design-time — `mobile/lib/src/platform/payload.dart` | — |
| `Notifications` | module | design-time — `src/cortex/notifications/` (`repository`, `publisher`) | — |
| `ExecutionModule` | module | `src/cortex/execution/module.py` | `module.py:310`, `:328`, `:349` |
| `AgentLoop` | module | `src/cortex/agentic/loop.py` | `loop.py:414` |
| `EventBus` | module | `src/cortex/events/bus.py` | `bus.py:1` |
| `CONSENT_REQUESTED` | symbol | design-time — `EventTypes.CONSENT_REQUESTED` | `src/cortex/events/types.py` |
| `NotificationPublisher` | module | design-time — `cortex.notifications.publisher.NotificationPublisher` | — |
| `SubscriptionsRoute` | route | design-time — `cortex.api.routes.notifications` (`POST /notifications/subscriptions`, `DELETE /notifications/subscriptions/{id}`) | — |
| `PendingConsentRoute` | route | design-time — `cortex.api.routes.sessions` (`GET /sessions/{id}/pending-consent`) | — |
| `PushSubscription` | entity | design-time — table `push_subscriptions` and `cortex.notifications.models.PushSubscription` | `migrations/013_push_subscriptions.sql` |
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
  Registered --> Registered: endpoint rotated (new endpoint registered, old subscription removed)
  Registered --> [*]: Unpair removes the subscription
```

### Sequence — a goal ends while the app is not running

```mermaid
sequenceDiagram
  participant EM as ExecutionModule
  participant BUS as EventBus
  participant NP as NotificationPublisher
  participant DB as push_subscriptions
  participant NT as ntfy (self-hosted)
  participant DIST as ntfy app (UnifiedPush distributor)
  participant APP as Cortex app
  participant NC as NotificationCenter

  EM->>EM: persist goal.status completed or failed
  EM->>BUS: publish goal.completed {goal_id, description, message, iterations}
  BUS->>NP: handle_event(event)
  NP->>NP: notification_for_event → kind goal_terminal, key goal:<id>:<status>
  NP-->>BUS: return (delivery scheduled, not awaited)
  NP->>DB: list_all()
  DB-->>NP: endpoints
  loop each endpoint (deduped by key)
    NP->>NT: POST <endpoint> JSON {kind, goal_id, status, description, message, error}
    NT-->>NP: 2xx accepted, or logged and dropped
  end
  NT->>DIST: deliver the message
  DIST->>APP: wake the app and hand over the payload
  APP->>NC: onPushMessage(payload)
  NC->>NC: decode, compose title/body, show id = hash(key)
  Note over APP: tap -> GoalDetailScreen(goal_id) via GET /goals/{id}
```

### Sequence — a consent halt while the app is not running, and the reopened card

```mermaid
sequenceDiagram
  participant L as AgentLoop
  participant BUS as EventBus
  participant NP as NotificationPublisher
  participant NT as ntfy (self-hosted)
  participant APP as Cortex app
  participant API as Cortex API
  participant GATE as ConsentGate (SidecarToolExecutor)

  L->>BUS: publish consent.requested {session_id, tool_name, tool_call_id, question}
  BUS->>NP: handle_event(event)
  NP-->>BUS: return (delivery scheduled, not awaited)
  NP->>NT: POST <endpoint> JSON {kind: consent_pending, ...}
  NT->>APP: wake the app and hand over the payload
  APP->>APP: show "Consent needed" — no approve/deny action
  Note over APP: tap — navigation only
  APP->>API: GET /sessions/{session_id}/pending-consent (Bearer)
  API->>GATE: pending_consent(session_id)
  GATE-->>API: PendingConsent | None
  alt answerable and unexpired
    API-->>APP: 200 {session_id, tool_name, tool_call_id, question, options}
    APP->>APP: frozen ConsentPart with the server options
  else none, expired, or gate disabled
    API-->>APP: 404
    APP->>APP: stored question as text, composer active
  end
  Note over APP: user taps a label chip
  APP->>API: POST /chat/stream {session_id, message: "<label verbatim>"}
  API->>L: stream_chat(...)
  L->>GATE: resolve_consent(session_id, decision)
```

### Sequence — local notification while the app is alive in the background

```mermaid
sequenceDiagram
  participant CC as ChatController
  participant GD as GoalDetailController
  participant AP as AppPresence
  participant NC as NotificationCenter
  participant GW as NotificationGateway
  participant OS as Android

  CC->>NC: turn ended (complete / failed / awaitingAnswer) while streaming
  NC->>AP: resumed?
  alt resumed
    NC-->>CC: suppressed — the screen is the notification
  else backgrounded
    NC->>GW: show(key turn:<session>:<n>, target session)
    GW->>OS: notify(id = hash(key))
  end
  GD->>NC: polled goal reached completed / failed
  NC->>AP: resumed?
  alt backgrounded
    NC->>GW: show(key goal:<id>:<status>, target goal)
  else resumed
    NC-->>GD: suppressed
  end
  OS->>NC: onTap(payload)
  NC->>NC: open Chat on the session, or GoalDetailScreen(goal_id)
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
