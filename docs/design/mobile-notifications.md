# Program design — mobile notifications

> Not a source of truth: the behaviour is specified by issue #249, `docs/specs/mobile-notifications.md`
> and the ADRs it cites (ADR-0032 the client owns no policy; ADR-0034 the ntfy transport; ADR-0022 /
> ADR-0023 module layers and doors; ADR-0021 the migration backup). This file owns only the shapes
> for the change — signatures, call stacks, exits and the frontier — and expires when the
> implementation lands.

Feature: `mobile-notifications` · Tracker: #249 (sub-issues #258–#262) · Branch: `feat-249-mobile-notifications`

## Why

When a goal ends, a turn finishes or the loop halts on `consent_requested`, the phone stays silent
because the client only knows what is on screen and the server has no device channel. Five
tracer-bullet tickets deliver the feature:

- **#258** — server push path: `cortex.notifications`, `push_subscriptions` (migration
  `013_push_subscriptions.sql`), `POST/DELETE /notifications/subscriptions`, the publisher reacting
  to `goal.completed` / `goal.failed` (with `description`; duplicate terminal emission removed),
  the `ntfy` compose service and the fitness-function deltas for the new module.
- **#259** — server consent path: `EventTypes.CONSENT_REQUESTED`, the `consent_pending` payload,
  `GET /sessions/{session_id}/pending-consent`, and the `consent_gate` wiring in `main.py`.
- **#260** — Android local notifications: `POST_NOTIFICATIONS`, the rationale sheet, the
  notification gateway seam, the presence flag, the notification center with key-derived ids, the
  Status Notifications section.
- **#261** — Android push: the UnifiedPush endpoint seam and subscription lifecycle, the pure
  payload decoder, push through the same gateway/keys, goal notification navigation, doc updates.
- **#262** — Android consent: the pending-consent read on session open (loading → frozen card →
  404 fallback), the navigation-only consent notification, the verbatim label answer.

## Shape

- **One new server module, `cortex.notifications`** (modules group 7): `models.py` and
  `interfaces.py` are the open vocabulary; `repository.py` (Postgres + InMemory subscription
  repositories) and `publisher.py` (the event→notification mapping and the publisher) are
  protected internals; `__init__.py` is the door. It depends only on `events` and `db` (primitives,
  8) plus `httpx`; `api` and `main` import it downward.
- **Delivery is scheduled, not awaited.** `EventBus.publish` awaits its handlers, so
  `NotificationPublisher.handle_event` maps the event, dedupes by key, spawns one tracked delivery
  task and returns; the task resolves endpoints, POSTs the facts JSON with a 5 s timeout and logs
  and drops failures (no retry, no outbox).
- **The publisher reacts; nothing calls it for an answer.** It reads only event payloads (no import
  of `execution`, `agentic`, `goals` or `sessions`). `ExecutionModule.run_goal` owns terminal goal
  events (`description` added); `AgentLoop.run_goal` loses its terminal goal emissions (keeps
  `goal.progress`); `AgentLoop.stream_chat` emits `consent.requested` on a consent halt.
- **The pending consent stays the gate's in-memory record.** `GET /sessions/{id}/pending-consent`
  reads `ConsentGate.pending_consent(session_id)` from the app state; no expiry timestamp is
  returned (the record's `expires_at` is on the executor's monotonic clock). `main.py` passes the
  `SidecarToolExecutor` as `AgentLoop.consent_gate` when host access is enabled and puts the same
  object in `state["consent_gate"]`.
- **The app has one notification path.** A `NotificationGateway` seam (local notifications plugin
  behind it), an `AppPresence` flag fed by `HomeShell`, a pure decoder `decodeNotificationPayload`
  and a `NotificationCenter` that owns keys, the FNV-1a notification id derived from the key,
  suppression while resumed, tap navigation, and endpoint registration/removal. Push and local
  paths meet there, so one event key is one notification.
- **No new config slice, no outbox, no notification row.** Endpoints live in `push_subscriptions`;
  the only compose knob is `NTFY_HOST_PORT`.

## Call stack

```diff
 initialize_app (src/cortex/main.py) — MODIFIED
+  PostgresPushSubscriptionRepository()             # new repo on the pool
+  NotificationPublisher(repository)                # new publisher, own httpx client
   base_executor = SidecarToolExecutor(...) when access.enabled
+  consent_gate = base_executor if access.enabled else None
   AgentLoop(..., consent_gate=consent_gate)        # was built with no gate
~  _subscribe_services(cortex)                      # also subscribes the publisher
+    cortex.notification_publisher.handle_event   # goal.completed, goal.failed, consent.requested
   state["push_subscriptions"], state["notification_publisher"], state["consent_gate"]

EventBus.publish("goal.completed")
   ExecutionModule.run_goal — MODIFIED
+    adds description to the completed/failed payloads (still the only terminal emitter)
     EventEmitter.emit("goal.completed", {goal_id, description, message, iterations, timestamp})
+    NotificationPublisher.handle_event(event)
+      notification_for_event(event.type, event.payload) -> Notification | None
+      dedupe by key (bounded OrderedDict, 512 keys)
+      asyncio.create_task(_deliver(notification))      # returns before any network I/O
+        _deliver: PushSubscriptionRepository.list_all()
+                  Notification.to_wire()
+                  httpx POST <endpoint> json=payload (5 s timeout) per endpoint
                  non-2xx / exception -> logger.warning, dropped

EventBus.publish("consent.requested")
   AgentLoop.stream_chat — MODIFIED (at the consent halt, beside ConsentRequestedEvent)
+    EventEmitter.emit("consent.requested", {session_id, tool_name, tool_call_id, question})
   -> NotificationPublisher.handle_event -> _deliver (consent_pending payload)

POST /notifications/subscriptions
+  register_subscription(request, key = Depends(get_api_key), repository = Depends(...))
+    PushSubscriptionRepository.upsert(endpoint, device_label) -> PushSubscription (200 body)

DELETE /notifications/subscriptions/{subscription_id}
+  remove_subscription(subscription_id, key = Depends(get_api_key), repository = Depends(...))
+    PushSubscriptionRepository.remove(subscription_id) -> bool (ignored; 204 always)

GET /sessions/{session_id}/pending-consent
+  get_pending_consent(session_id, key = Depends(get_api_key), gate = Depends(get_consent_gate))
+    gate.pending_consent(session_id) -> PendingConsent | None
       None (or gate None, or expired) -> 404 {"detail": {"error": "not_found", ...}}
       PendingConsent -> 200 {session_id, tool_name, tool_call_id, question, list(CONSENT_OPTIONS)}

CortexApp.shutdown — MODIFIED
+  await notification_publisher.aclose()            # cancels in-flight deliveries before the pool closes
```

Client (Dart, `mobile/`):

```diff
 PairingController.save / unpair (mobile/lib/src/state/providers.dart) — MODIFIED
+  await notificationCenter.registerDevice()        # endpoint -> POST -> store id (best effort)
+  await notificationCenter.unregisterDevice()      # DELETE stored id (best effort)

 NotificationCenter (mobile/lib/src/state/notification_center.dart) — NEW
+  registerDevice() / unregisterDevice()
+  onTurnEnded(sessionId, turnOrdinal, status, body)    # ChatController calls it at the transition
+  onGoalTerminal(goal)                                 # GoalDetailController calls it on terminal
+  onPushMessage(payload)                               # decoder -> gateway
+  handleTap(target)                                    # records navigation intent for HomeShell
      -> Chat open session / GoalDetailScreen(goal_id)

 ChatController.openSession(sessionId) — MODIFIED (ticket #262)
+  checkingConsent = true -> api.pendingConsent(sessionId)
      200 -> append frozen ConsentPart (server question/tool/call/options), awaitingAnswer
      404 / error -> leave history as text, composer active; checkingConsent = false

 HomeShell.didChangeAppLifecycleState(state) — MODIFIED
+  presence.update(state) for every state (not only resumed)
+  ref.listen(notificationCenterProvider) -> navigate on a pending tap target
```

## File tree

```diff
 src/cortex
+├── notifications/__init__.py        # NEW — the door: models, interfaces, repos, publisher, mapper
+├── notifications/models.py          # NEW — NotificationKind, PushSubscription, Notification
+├── notifications/interfaces.py      # NEW — PushSubscriptionRepository protocol
+├── notifications/repository.py      # NEW — Postgres + InMemory push subscription repositories
+├── notifications/publisher.py       # NEW — notification_for_event, NotificationPublisher
~├── events/types.py                  # MODIFIED — EventTypes.CONSENT_REQUESTED
~├── execution/module.py              # MODIFIED — terminal goal payloads gain description
~├── agentic/loop.py                  # MODIFIED — consent.requested emit; loop's terminal goal emits removed
~├── api/routes/notifications.py      # NEW — POST/DELETE /notifications/subscriptions
~├── api/routes/sessions.py           # MODIFIED — GET /sessions/{id}/pending-consent
~├── api/routes/__init__.py           # MODIFIED — export notifications_router
~├── api/main.py                      # MODIFIED — include notifications_router
~├── api/schemas.py                   # MODIFIED — PushSubscriptionRequest/Response, PendingConsentResponse
~├── api/dependencies.py              # MODIFIED — get_push_subscription_repository, get_consent_gate
~└── main.py                          # MODIFIED — publisher/repo/consent_gate wiring, state, subscribe, shutdown
 migrations/013_push_subscriptions.sql  # NEW — push_subscriptions table (additive, idempotent DDL)
 docker/ntfy/server.yml                 # NEW — ntfy server config (base-url for the tailnet)
 docker-compose.yml                     # MODIFIED — ntfy service
 pyproject.toml                         # MODIFIED — layers group, notifications protected contract, forbidden lists
 docs/specs/architecture.md             # MODIFIED — enforced order includes cortex.notifications
 docs/models/README.md                  # MODIFIED — regenerated by guards/system_map.py --write
 tests/unit/test_notifications.py       # NEW — publisher, mapper, wire keys, ownership, schema
 tests/unit/api/test_notifications_routes.py  # NEW — subscription + pending-consent routes
 tests/unit/execution/test_module.py    # MODIFIED — one terminal goal event, description payload
 tests/unit/agentic/test_loop_consent.py # MODIFIED — consent.requested emitted once
 tests/unit/test_main_wiring.py         # MODIFIED — consent gate + publisher wiring
 tests/unit/test_module_boundaries.py   # MODIFIED — DOOR_MODULES gains notifications
 tests/unit/test_module_doors.py        # MODIFIED — notifications door rows
 mobile/lib/src/api/cortex_api.dart     # MODIFIED — register/remove subscription, pendingConsent
 mobile/lib/src/api/models.dart         # MODIFIED — PushSubscription, PendingConsent
 mobile/lib/src/platform/payload.dart       # NEW — kinds, decoder, notificationText, notificationIdFor
 mobile/lib/src/platform/notifications.dart  # NEW — NotificationGateway seam + local plugin impl
 mobile/lib/src/platform/background.dart     # NEW — UnifiedPush headless entrypoint (--unifiedpush-bg)
 mobile/lib/src/platform/presence.dart       # NEW — AppPresence
 mobile/lib/src/platform/unified_push.dart   # NEW — PushEndpointRegistrar seam + UnifiedPush impl
 mobile/lib/src/storage/push_subscription_store.dart # NEW — subscription id store seam
 mobile/lib/src/state/notification_center.dart # NEW — NotificationCenter + permission/subscription providers
 mobile/lib/src/state/notifications_bootstrap.dart # NEW — main-visible wrapper over platform/background.dart
 mobile/lib/src/state/chat_controller.dart    # MODIFIED — turn-end hook; pending-consent on openSession
 mobile/lib/src/state/providers.dart          # MODIFIED — GoalDetailController terminal hook; pairing register/unregister
 mobile/lib/src/ui/home_shell.dart            # MODIFIED — presence on every lifecycle state; navigation listener
 mobile/lib/src/ui/status_screen.dart         # MODIFIED — Notifications section
 mobile/lib/src/ui/chat/chat_screen.dart      # MODIFIED — consent checking/loading state from ChatState
 mobile/lib/src/state/chat_state.dart         # MODIFIED — checkingConsent flag
 mobile/android/app/src/main/AndroidManifest.xml # MODIFIED — POST_NOTIFICATIONS
 mobile/pubspec.yaml                          # MODIFIED — flutter_local_notifications, UnifiedPush SDK
 mobile/test/notifications_test.dart          # NEW — center, permission, subscription, navigation
 mobile/test/notifications_payload_test.dart  # NEW — decoder + wire contract vs Python source
 docs/specs/mobile-app.md                     # MODIFIED — push rule + Not done update (ticket #261)
 docs/adr/0032-flutter-mobile-client.md       # MODIFIED — consequence note (ticket #261)
 docs/models/mobile-notifications.md          # NEW (phase 6) — as-built feature model
```

## Premises

- **Premise**: `EventBus.publish` awaits every handler, so an inline HTTP call in a handler would
  delay the loop or goal completion.
  - verdict: confirmed
  - evidence: `src/cortex/events/bus.py:157` `publish` gathers `_safe_handle` coroutines.
- **Premise**: `AgentLoop` is built without a `consent_gate` in production, so the answer path is
  inert outside the unit test.
  - verdict: confirmed
  - evidence: `src/cortex/main.py:420-428` builds `AgentLoop(...)` with no `consent_gate`;
    `grep -rn "consent_gate=" src/cortex tests` matches only `tests/unit/agentic/test_loop_consent.py:108`.
- **Premise**: terminal goal events are emitted twice today (loop and module), so a subscriber
  would push twice.
  - verdict: confirmed
  - evidence: `src/cortex/execution/module.py:310` and `:328`/`:349`, plus
    `src/cortex/agentic/loop.py:644` and `:724`.
- **Premise**: `PendingConsent.expires_at` is on the executor's monotonic clock, so the
  pending-consent route cannot return a wall-clock expiry.
  - verdict: confirmed
  - evidence: `src/cortex/tools/access_client.py:82` `clock: Callable[[], float] = time.monotonic`,
    `:259` `expires_at=self._clock() + self._consent_ttl_seconds`; `:292` `_expired` uses the same clock.
- **Premise**: `tests/unit/test_module_boundaries.py` derives its covered modules from
  `DOOR_MODULES` plus the `protected` contracts, so the new module contract must add both.
  - verdict: confirmed
  - evidence: `tests/unit/test_module_boundaries.py:38` `DOOR_MODULES` and
    `test_every_module_contract_matches_its_package` (existing).
- **Premise**: the client has no app-lifecycle state beyond the resume refresh in `HomeShell`.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/home_shell.dart:41-47` returns early unless `resumed`.
- **Premise**: a reopened session shows the stored consent question as plain text, never a frozen
  card, because history carries no parts.
  - verdict: confirmed
  - evidence: `mobile/lib/src/state/chat_state.dart:351` builds a `TextPart` for every stored
    assistant message; `src/cortex/agentic/loop.py:410-412` persists only the question.
- **Premise**: `httpx` is already a runtime dependency and tests can inject an
  `httpx.AsyncClient` with `MockTransport`.
  - verdict: confirmed
  - evidence: `src/cortex/tools/access_client.py:36` imports `httpx`; existing access tests inject
    a transport (`tests/unit/test_access_client.py`).

## Type signatures

The machine part below declares every Python function the change adds or modifies; the Dart shapes
follow it in prose form (the checker indexes Python only).

### Python

```json design
{
  "feature": "mobile-notifications",
  "call_stack": {
    "name": "initialize_app",
    "note": "src/cortex/main.py — MODIFIED",
    "children": [
      {"name": "PostgresPushSubscriptionRepository", "note": "new repo, same pattern as PostgresGoalRepository", "children": []},
      {"name": "NotificationPublisher", "note": "new publisher with its own httpx client", "children": []},
      {"name": "AgentLoop", "note": "built with consent_gate", "children": []},
      {"name": "_subscribe_services", "note": "MODIFIED — subscribes the publisher", "children": []}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "src/cortex/notifications/__init__.py", "note": "door"},
    {"kind": "add", "path": "src/cortex/notifications/models.py", "note": "NotificationKind, PushSubscription, Notification"},
    {"kind": "add", "path": "src/cortex/notifications/interfaces.py", "note": "PushSubscriptionRepository protocol"},
    {"kind": "add", "path": "src/cortex/notifications/repository.py", "note": "Postgres + InMemory repositories"},
    {"kind": "add", "path": "src/cortex/notifications/publisher.py", "note": "notification_for_event + NotificationPublisher"},
    {"kind": "mod", "path": "src/cortex/events/types.py", "note": "EventTypes.CONSENT_REQUESTED"},
    {"kind": "mod", "path": "src/cortex/execution/module.py", "note": "terminal payloads gain description"},
    {"kind": "mod", "path": "src/cortex/agentic/loop.py", "note": "consent.requested emit; terminal goal emits removed"},
    {"kind": "add", "path": "src/cortex/api/routes/notifications.py", "note": "subscription routes"},
    {"kind": "mod", "path": "src/cortex/api/routes/sessions.py", "note": "pending-consent route"},
    {"kind": "mod", "path": "src/cortex/api/routes/__init__.py", "note": "export notifications_router"},
    {"kind": "mod", "path": "src/cortex/api/main.py", "note": "include notifications_router"},
    {"kind": "mod", "path": "src/cortex/api/schemas.py", "note": "subscription + pending-consent schemas"},
    {"kind": "mod", "path": "src/cortex/api/dependencies.py", "note": "repository + gate dependencies"},
    {"kind": "mod", "path": "src/cortex/main.py", "note": "wiring, state, subscribe, shutdown"},
    {"kind": "add", "path": "migrations/013_push_subscriptions.sql", "note": "push_subscriptions table"},
    {"kind": "add", "path": "docker/ntfy/server.yml", "note": "ntfy server config"},
    {"kind": "mod", "path": "docker-compose.yml", "note": "ntfy service"},
    {"kind": "mod", "path": "pyproject.toml", "note": "layers, protected contract, forbidden lists"},
    {"kind": "mod", "path": "docs/specs/architecture.md", "note": "enforced order"},
    {"kind": "mod", "path": "docs/models/README.md", "note": "regenerated system map"}
  ],
  "signatures": [
    {
      "module": "src/cortex/notifications/models.py",
      "language": "python",
      "code": "class NotificationKind(StrEnum):\n    GOAL_TERMINAL = \"goal_terminal\"\n    CONSENT_PENDING = \"consent_pending\"\n\n@dataclass(frozen=True, slots=True)\nclass PushSubscription:\n    id: UUID\n    endpoint: str\n    device_label: str | None\n    created_at: datetime\n    updated_at: datetime\n\n@dataclass(frozen=True, slots=True)\nclass Notification:\n    key: str\n    kind: NotificationKind\n    fields: dict[str, Any]\n\n    def to_wire(self) -> dict[str, Any]:\n        ..."
    },
    {
      "module": "src/cortex/notifications/interfaces.py",
      "language": "python",
      "code": "class PushSubscriptionRepository(Protocol):\n    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:\n        ...\n\n    async def remove(self, subscription_id: UUID) -> bool:\n        ...\n\n    async def list_all(self) -> list[PushSubscription]:\n        ..."
    },
    {
      "module": "src/cortex/notifications/repository.py",
      "language": "python",
      "code": "class PostgresPushSubscriptionRepository:\n    def __init__(self) -> None:\n        ...\n\n    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:\n        ...\n\n    async def remove(self, subscription_id: UUID) -> bool:\n        ...\n\n    async def list_all(self) -> list[PushSubscription]:\n        ...\n\nclass InMemoryPushSubscriptionRepository:\n    def __init__(self) -> None:\n        ...\n\n    async def upsert(self, endpoint: str, device_label: str | None = None) -> PushSubscription:\n        ...\n\n    async def remove(self, subscription_id: UUID) -> bool:\n        ...\n\n    async def list_all(self) -> list[PushSubscription]:\n        ..."
    },
    {
      "module": "src/cortex/notifications/publisher.py",
      "language": "python",
      "code": "def notification_for_event(event_type: str, payload: Mapping[str, Any]) -> Notification | None:\n    ...\n\nclass NotificationPublisher:\n    def __init__(self, repository: PushSubscriptionRepository, *, client: httpx.AsyncClient | None = None, timeout: float = 5.0, max_keys: int = 512) -> None:\n        ...\n\n    async def handle_event(self, event: BaseEvent) -> None:\n        ...\n\n    async def _deliver(self, notification: Notification) -> None:\n        ...\n\n    async def idle(self) -> None:\n        ...\n\n    async def aclose(self) -> None:\n        ..."
    },
    {
      "module": "src/cortex/events/types.py",
      "language": "python",
      "code": "class EventTypes(StrEnum):\n    CONSENT_REQUESTED = \"consent.requested\""
    },
    {
      "module": "src/cortex/execution/module.py",
      "language": "python",
      "code": "class ExecutionModule:\n    async def run_goal(self, goal_id: UUID, description: str, *, max_iterations: int | None = None) -> GoalResult:\n        ..."
    },
    {
      "module": "src/cortex/agentic/loop.py",
      "language": "python",
      "code": "class AgentLoop:\n    async def stream_chat(self, session_id: UUID, user_message: str, *, max_iterations: int | None = None, stream: bool = False) -> AsyncGenerator[LoopEvent, None]:\n        ...\n\n    async def run_goal(self, goal_id: UUID, description: str, *, max_iterations: int | None = None) -> GoalResult:\n        ..."
    },
    {
      "module": "src/cortex/agentic/consent.py",
      "language": "python",
      "code": "class ConsentGate(Protocol):\n    def pending_consent(self, session_id: UUID) -> PendingConsent | None:\n        ..."
    },
    {
      "module": "src/cortex/api/schemas.py",
      "language": "python",
      "code": "class PushSubscriptionRequest(BaseModel):\n    endpoint: str\n    device_label: str | None = None\n\nclass PushSubscriptionResponse(BaseModel):\n    id: UUID\n    endpoint: str\n    device_label: str | None = None\n    created_at: datetime\n    updated_at: datetime\n\nclass PendingConsentResponse(BaseModel):\n    session_id: UUID\n    tool_name: str\n    tool_call_id: str\n    question: str\n    options: list[str]"
    },
    {
      "module": "src/cortex/api/dependencies.py",
      "language": "python",
      "code": "async def get_push_subscription_repository() -> PushSubscriptionRepository:\n    ...\n\nasync def get_consent_gate() -> ConsentGate | None:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/notifications.py",
      "language": "python",
      "code": "router = APIRouter(prefix=\"/notifications\", tags=[\"notifications\"])\n\n@router.post(\"/subscriptions\", response_model=PushSubscriptionResponse)\nasync def register_subscription(request: PushSubscriptionRequest, key: str = Depends(get_api_key), repository: PushSubscriptionRepository = Depends(get_push_subscription_repository)) -> PushSubscriptionResponse:\n    ...\n\n@router.delete(\"/subscriptions/{subscription_id}\", status_code=204)\nasync def remove_subscription(subscription_id: Annotated[UUID, Path(description=\"Subscription ID\")], key: str = Depends(get_api_key), repository: PushSubscriptionRepository = Depends(get_push_subscription_repository)) -> Response:\n    ..."
    },
    {
      "module": "src/cortex/api/routes/sessions.py",
      "language": "python",
      "code": "@router.get(\"/{session_id}/pending-consent\", response_model=PendingConsentResponse)\nasync def get_pending_consent(session_id: Annotated[UUID, Path(description=\"Session ID\")], key: str = Depends(get_api_key), gate: ConsentGate | None = Depends(get_consent_gate)) -> PendingConsentResponse:\n    ..."
    },
    {
      "module": "src/cortex/main.py",
      "language": "python",
      "code": "class CortexApp:\n    async def shutdown(self) -> None:\n        ...\n\nasync def initialize_app() -> CortexApp:\n    ...\n\nasync def _subscribe_services(cortex: CortexApp) -> None:\n    ..."
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "ExecutionModule.run_goal", "kind": "mod", "module": "src/cortex/execution/module.py"},
      {"id": "AgentLoop.run_goal", "kind": "mod", "module": "src/cortex/agentic/loop.py"},
      {"id": "AgentLoop.stream_chat", "kind": "mod", "module": "src/cortex/agentic/loop.py"},
      {"id": "initialize_app", "kind": "mod", "module": "src/cortex/main.py"},
      {"id": "_subscribe_services", "kind": "mod", "module": "src/cortex/main.py"},
      {"id": "CortexApp.shutdown", "kind": "mod", "module": "src/cortex/main.py"},
      {"id": "notification_for_event", "kind": "add", "module": "src/cortex/notifications/publisher.py"},
      {"id": "NotificationPublisher.handle_event", "kind": "add", "module": "src/cortex/notifications/publisher.py"},
      {"id": "NotificationPublisher._deliver", "kind": "add", "module": "src/cortex/notifications/publisher.py"},
      {"id": "NotificationPublisher.aclose", "kind": "add", "module": "src/cortex/notifications/publisher.py"},
      {"id": "Notification.to_wire", "kind": "add", "module": "src/cortex/notifications/models.py"},
      {"id": "PushSubscriptionRepository.upsert", "kind": "add", "module": "src/cortex/notifications/interfaces.py"},
      {"id": "PushSubscriptionRepository.remove", "kind": "add", "module": "src/cortex/notifications/interfaces.py"},
      {"id": "PushSubscriptionRepository.list_all", "kind": "add", "module": "src/cortex/notifications/interfaces.py"},
      {"id": "register_subscription", "kind": "add", "module": "src/cortex/api/routes/notifications.py"},
      {"id": "remove_subscription", "kind": "add", "module": "src/cortex/api/routes/notifications.py"},
      {"id": "get_pending_consent", "kind": "add", "module": "src/cortex/api/routes/sessions.py"},
      {"id": "ConsentGate.pending_consent", "kind": "keep", "module": "src/cortex/agentic/consent.py"}
    ],
    "edges": [
      {"from": "ExecutionModule.run_goal", "to": "AgentLoop.run_goal"},
      {"from": "initialize_app", "to": "_subscribe_services"},
      {"from": "CortexApp.shutdown", "to": "NotificationPublisher.aclose"},
      {"from": "NotificationPublisher.handle_event", "to": "notification_for_event"},
      {"from": "NotificationPublisher.handle_event", "to": "NotificationPublisher._deliver"},
      {"from": "NotificationPublisher._deliver", "to": "PushSubscriptionRepository.list_all"},
      {"from": "NotificationPublisher._deliver", "to": "Notification.to_wire"},
      {"from": "register_subscription", "to": "PushSubscriptionRepository.upsert"},
      {"from": "remove_subscription", "to": "PushSubscriptionRepository.remove"},
      {"from": "get_pending_consent", "to": "ConsentGate.pending_consent"}
    ]
  },
  "contracts": [
    {
      "site": "ExecutionModule.run_goal",
      "callee": "AgentLoop.run_goal",
      "exits": [
        {"kind": "returns", "type": "GoalResult — persisted as COMPLETED, then goal.completed emitted with description", "handled_at": "src/cortex/execution/module.py: run_goal stores the result and emits the terminal event"},
        {"kind": "absent", "type": "never None", "handled_at": "src/cortex/execution/module.py: both branches build a GoalResult before returning"},
        {"kind": "raises", "type": "MaxIterationsError and any Exception — caught by the two except blocks, goal marked FAILED, goal.failed emitted", "handled_at": "src/cortex/execution/module.py: except MaxIterationsError / except Exception"},
        {"kind": "effect", "type": "writes goal.status/completed_at to the repository; emits exactly one terminal goal event", "handled_at": null}
      ]
    },
    {
      "site": "ExecutionModule.run_goal",
      "call": "EventEmitter.emit — goal.completed or goal.failed with goal_id, description and the result facts",
      "exits": [
        {"kind": "returns", "type": "None — event published to the bus subscribers, including the publisher's scheduled delivery", "handled_at": "src/cortex/execution/module.py: awaited beside the goal row update"},
        {"kind": "absent", "type": "no bus configured -> EventEmitter is a no-op", "handled_at": "src/cortex/events/emitter.py: emit returns when the bus is None"},
        {"kind": "raises", "type": "never — EventEmitter.emit catches and logs any publish failure", "handled_at": "src/cortex/events/emitter.py: try/except logs a warning"},
        {"kind": "effect", "type": "publishes one terminal goal event", "handled_at": null}
      ],
      "residual": "EventEmitter.emit swallows every exception (logs a warning); the publisher's own delivery runs in a background task, so no library exception reaches the goal run."
    },
    {
      "site": "AgentLoop.stream_chat",
      "call": "EventEmitter.emit — consent.requested with session_id, tool_name, tool_call_id, question",
      "exits": [
        {"kind": "returns", "type": "None — emitted before ConsentRequestedEvent and the done frame on the consent halt", "handled_at": "src/cortex/agentic/loop.py: consent branch after persisting the question"},
        {"kind": "absent", "type": "no consent halt (normal turn, goal run) -> never emitted", "handled_at": "src/cortex/agentic/loop.py: only the halted branch reaches the emit"},
        {"kind": "raises", "type": "never — EventEmitter.emit catches and logs any publish failure", "handled_at": "src/cortex/events/emitter.py: try/except logs a warning"},
        {"kind": "effect", "type": "publishes one consent.requested event per halt", "handled_at": null}
      ],
      "residual": "EventEmitter.emit swallows every exception; the publisher delivery is scheduled apart, so no library exception reaches the turn."
    },
    {
      "site": "initialize_app",
      "call": "NotificationPublisher constructed with PostgresPushSubscriptionRepository and stored on CortexApp and the app state",
      "exits": [
        {"kind": "returns", "type": "CortexApp with push_subscriptions, notification_publisher and state keys set", "handled_at": "src/cortex/main.py: initialize_app returns the container"},
        {"kind": "absent", "type": "publisher always constructed; an empty table is a no-op at delivery", "handled_at": "src/cortex/main.py: constructed unconditionally before the state dict"},
        {"kind": "raises", "type": "constructor failures only (no I/O); httpx client creation does not connect", "handled_at": "src/cortex/main.py: startup fails loudly before serving"},
        {"kind": "effect", "type": "creates an httpx client and registers the publisher on the bus", "handled_at": null}
      ],
      "residual": "httpx.AsyncClient construction performs no network I/O and raises only on invalid arguments; any unexpected startup error propagates as today (process aborts before serving)."
    },
    {
      "site": "initialize_app",
      "callee": "_subscribe_services",
      "exits": [
        {"kind": "returns", "type": "None — the publisher is now subscribed to the three event types", "handled_at": "src/cortex/main.py: initialize_app awaits _subscribe_services"},
        {"kind": "absent", "type": "no event bus or no publisher -> subscription skipped", "handled_at": "src/cortex/main.py: _subscribe_services returns when the bus is None and guards the publisher"},
        {"kind": "raises", "type": "EventBusError when the bus is not running -> startup fails loudly", "handled_at": "src/cortex/main.py: initialize_app awaits it before serving; startup aborts"},
        {"kind": "effect", "type": "three bus subscriptions added", "handled_at": null}
      ]
    },
    {
      "site": "_subscribe_services",
      "call": "EventBus.subscribe for goal.completed, goal.failed and consent.requested, handler publisher.handle_event",
      "exits": [
        {"kind": "returns", "type": "Subscription — kept by the bus, not the caller", "handled_at": "src/cortex/main.py: awaited in _subscribe_services beside the existing subscriptions"},
        {"kind": "absent", "type": "no publisher on the container (unit tests of partial wiring) -> skipped", "handled_at": "src/cortex/main.py: the publisher guard skips the three subscriptions"},
        {"kind": "raises", "type": "EventBusError when the bus is not running", "handled_at": "src/cortex/main.py: propagates out of startup"},
        {"kind": "effect", "type": "publisher receives matching events from now on", "handled_at": null}
      ],
      "residual": "EventBus.subscribe raises only EventBusError (bus not running); it performs no I/O and its other exceptions would abort startup."
    },
    {
      "site": "CortexApp.shutdown",
      "callee": "NotificationPublisher.aclose",
      "exits": [
        {"kind": "returns", "type": "None — in-flight deliveries cancelled and awaited, the owned httpx client closed", "handled_at": "src/cortex/main.py: shutdown awaits aclose before stopping the bus and closing the pool"},
        {"kind": "absent", "type": "no publisher (partial wiring) -> nothing to close", "handled_at": "src/cortex/main.py: guarded by if self.notification_publisher"},
        {"kind": "raises", "type": "never — cancellation and close errors are suppressed and logged", "handled_at": "src/cortex/notifications/publisher.py: aclose suppresses CancelledError and logs close failures"},
        {"kind": "effect", "type": "pending delivery tasks cancelled; client closed", "handled_at": null}
      ],
      "residual": "aclose swallows cancellation and close errors (logged); a stuck transport is bounded by the 5 s timeout already applied to each POST."
    },
    {
      "site": "NotificationPublisher.handle_event",
      "callee": "notification_for_event",
      "exits": [
        {"kind": "returns", "type": "Notification | None — None for an unmapped event type or a payload missing its ids", "handled_at": "src/cortex/notifications/publisher.py: None returns before any dedupe or task spawn"},
        {"kind": "absent", "type": "no mapping for the event -> handler returns without scheduling", "handled_at": "src/cortex/notifications/publisher.py: handle_event returns when the mapper gives None"},
        {"kind": "raises", "type": "never — the mapper reads dicts with .get and validates ids; any unexpected error is caught by the handler wrapper", "handled_at": "src/cortex/notifications/publisher.py: handle_event wraps the mapping in try/except and logs"},
        {"kind": "effect", "type": "none (pure mapping)", "handled_at": null}
      ],
      "residual": "The mapper is pure over the payload mapping; a malformed payload yields None or a missing-field guard rather than an exception; any unexpected exception in handle_event is caught and logged by the event bus and by the handler itself."
    },
    {
      "site": "NotificationPublisher.handle_event",
      "callee": "NotificationPublisher._deliver",
      "exits": [
        {"kind": "returns", "type": "None immediately — delivery runs as a tracked background task, never awaited by the bus", "handled_at": "src/cortex/notifications/publisher.py: handle_event creates the task and returns"},
        {"kind": "absent", "type": "duplicate key (bounded OrderedDict, 512 keys) -> no second task scheduled", "handled_at": "src/cortex/notifications/publisher.py: key check before scheduling"},
        {"kind": "raises", "type": "never — task failures are swallowed inside _deliver and by the done callback", "handled_at": "src/cortex/notifications/publisher.py: _deliver try/except logs; task done callback consumes exceptions"},
        {"kind": "effect", "type": "one tracked asyncio task per new key, strong reference held until done", "handled_at": null}
      ],
      "residual": "asyncio.create_task can raise only when no loop is running (handler is awaited by the bus, so a loop always runs); _deliver catches every exception so a task never surfaces one to the loop."
    },
    {
      "site": "NotificationPublisher._deliver",
      "callee": "PushSubscriptionRepository.list_all",
      "exits": [
        {"kind": "returns", "type": "list[PushSubscription] — possibly empty, which ends the delivery quietly", "handled_at": "src/cortex/notifications/publisher.py: empty list returns before any POST"},
        {"kind": "absent", "type": "no rows -> no network call", "handled_at": "src/cortex/notifications/publisher.py: if not subscriptions: return"},
        {"kind": "raises", "type": "repository/DB error -> caught by _deliver and logged, delivery dropped", "handled_at": "src/cortex/notifications/publisher.py: try/except around the repository read"},
        {"kind": "effect", "type": "SELECT on push_subscriptions only", "handled_at": null}
      ],
      "residual": "Any asyncpg/driver error from the repository read is caught by _deliver's try/except and logged; it never escapes the background task."
    },
    {
      "site": "NotificationPublisher._deliver",
      "callee": "Notification.to_wire",
      "exits": [
        {"kind": "returns", "type": "dict[str, Any] — {kind, ...facts}, the exact JSON body POSTed to every endpoint", "handled_at": "src/cortex/notifications/publisher.py: computed once per delivery before the endpoint loop"},
        {"kind": "absent", "type": "never None", "handled_at": "src/cortex/notifications/models.py: to_wire always builds the dict from kind and fields"},
        {"kind": "raises", "type": "never — mapping copy only", "handled_at": "src/cortex/notifications/publisher.py: _deliver try/except logs any unexpected error"},
        {"kind": "effect", "type": "none (pure)", "handled_at": null}
      ],
      "residual": "to_wire shallow-copies the fields dict and adds kind; it performs no I/O and cannot raise beyond a malformed Notification (guarded by the mapper)."
    },
    {
      "site": "NotificationPublisher._deliver",
      "call": "httpx.AsyncClient.post to each registered UnifiedPush endpoint with the JSON body and a 5 s timeout",
      "exits": [
        {"kind": "returns", "type": "a 2xx response is accepted, the body ignored, the next endpoint follows", "handled_at": "src/cortex/notifications/publisher.py: response status checked per endpoint"},
        {"kind": "absent", "type": "non-http(s) endpoint (defensive) -> skipped without a request", "handled_at": "src/cortex/notifications/publisher.py: scheme guard before post"},
        {"kind": "raises", "type": "httpx.HTTPError / TimeoutException / any unexpected Exception -> logged, dropped, delivery continues to the next endpoint", "handled_at": "src/cortex/notifications/publisher.py: per-endpoint try/except logs a warning"},
        {"kind": "effect", "type": "outbound POST to the self-hosted ntfy endpoint; no retry, no outbox", "handled_at": null}
      ],
      "residual": "Every httpx exception (connect, timeout, protocol, too many redirects) and any non-2xx status are logged and dropped per endpoint; the client is never followed by a retry, and the background task swallows everything."
    },
    {
      "site": "register_subscription",
      "callee": "PushSubscriptionRepository.upsert",
      "exits": [
        {"kind": "returns", "type": "PushSubscription — mapped to PushSubscriptionResponse, HTTP 200", "handled_at": "src/cortex/api/routes/notifications.py: route returns the response model"},
        {"kind": "absent", "type": "no route dependency -> 500 by the global handler (standalone mode without state)", "handled_at": "src/cortex/api/dependencies.py: get_push_subscription_repository raises when the state is missing"},
        {"kind": "raises", "type": "422 validation before the call (endpoint not absolute http/https or too long); DB errors bubble to the global 500 handler", "handled_at": "src/cortex/api/schemas.py: endpoint/label validators; src/cortex/api/main.py: global exception handler"},
        {"kind": "effect", "type": "INSERT ... ON CONFLICT (endpoint) DO UPDATE — one row per endpoint, same id on repeat", "handled_at": null}
      ],
      "residual": "asyncpg errors from the upsert are not translated: the global exception handler answers 500; a second POST with the same endpoint converges on the same row."
    },
    {
      "site": "remove_subscription",
      "callee": "PushSubscriptionRepository.remove",
      "exits": [
        {"kind": "returns", "type": "bool — ignored; the route answers 204 No Content whether or not the row existed", "handled_at": "src/cortex/api/routes/notifications.py: route returns Response(status_code=204)"},
        {"kind": "absent", "type": "unknown id -> False, still 204 (idempotent delete, L-012)", "handled_at": "src/cortex/api/routes/notifications.py: result ignored"},
        {"kind": "raises", "type": "422 invalid uuid path parameter; DB errors bubble to the global 500 handler", "handled_at": "src/cortex/api/routes/sessions.py-adjacent path typing; src/cortex/api/main.py: global handler"},
        {"kind": "effect", "type": "DELETE FROM push_subscriptions WHERE id = the path id", "handled_at": null}
      ],
      "residual": "asyncpg errors from the delete are not translated (global 500); a repeated delete of the same id is a no-op returning 204."
    },
    {
      "site": "PushSubscriptionRepository.upsert",
      "call": "Postgres INSERT ... ON CONFLICT (endpoint) DO UPDATE RETURNING — same row and id on repeat, label kept when omitted",
      "exits": [
        {"kind": "returns", "type": "PushSubscription row matching the returned columns", "handled_at": "src/cortex/notifications/repository.py: upsert returns the mapped row"},
        {"kind": "absent", "type": "never None — RETURNING always yields the row", "handled_at": "src/cortex/notifications/repository.py: row is mapped to PushSubscription"},
        {"kind": "raises", "type": "asyncpg errors (constraint, connection) propagate to the caller", "handled_at": "src/cortex/api/routes/notifications.py: caught by the global 500 handler"},
        {"kind": "effect", "type": "writes one push_subscriptions row", "handled_at": null}
      ],
      "residual": "Driver exceptions (asyncpg, pool) are not enumerated here; the route leaves them to the global exception handler (500) and the table CHECKs reject malformed rows."
    },
    {
      "site": "PushSubscriptionRepository.remove",
      "call": "Postgres DELETE FROM push_subscriptions WHERE id = the id",
      "exits": [
        {"kind": "returns", "type": "bool — True when a row was deleted, False when it was absent", "handled_at": "src/cortex/notifications/repository.py: returns the delete count converted to bool"},
        {"kind": "absent", "type": "unknown id -> False, no error", "handled_at": "src/cortex/api/routes/notifications.py: ignored, still 204"},
        {"kind": "raises", "type": "asyncpg errors propagate to the caller", "handled_at": "src/cortex/api/main.py: global exception handler answers 500"},
        {"kind": "effect", "type": "deletes at most one row", "handled_at": null}
      ],
      "residual": "Driver and pool exceptions are left to the global exception handler (500); deletion of a missing row is a no-op."
    },
    {
      "site": "PushSubscriptionRepository.list_all",
      "call": "Postgres SELECT id, endpoint, device_label, created_at, updated_at FROM push_subscriptions",
      "exits": [
        {"kind": "returns", "type": "list[PushSubscription] (possibly empty)", "handled_at": "src/cortex/notifications/publisher.py: empty list ends the delivery quietly"},
        {"kind": "absent", "type": "no rows -> []", "handled_at": "src/cortex/notifications/publisher.py: if not subscriptions: return"},
        {"kind": "raises", "type": "asyncpg errors propagate to the caller", "handled_at": "src/cortex/notifications/publisher.py: _deliver catches and logs"},
        {"kind": "effect", "type": "SELECT only", "handled_at": null}
      ],
      "residual": "Driver exceptions are caught by _deliver and logged as a dropped delivery; no caller re-raises them."
    },
    {
      "site": "get_pending_consent",
      "callee": "ConsentGate.pending_consent",
      "exits": [
        {"kind": "returns", "type": "PendingConsent — mapped to PendingConsentResponse with list(CONSENT_OPTIONS), HTTP 200", "handled_at": "src/cortex/api/routes/sessions.py: route builds the response from pending.call.name/id, question and CONSENT_OPTIONS"},
        {"kind": "absent", "type": "None (none, expired) or gate None (host access disabled) -> 404 with detail {error: not_found, detail: No pending consent}", "handled_at": "src/cortex/api/routes/sessions.py: gate is None or pending is None branch raises HTTPException(404)"},
        {"kind": "raises", "type": "422 invalid uuid path parameter; a gate exception is not caught (global 500)", "handled_at": "src/cortex/api/main.py: global exception handler answers 500"},
        {"kind": "effect", "type": "reads the executor's in-memory pending only; never creates, answers or extends it", "handled_at": null}
      ]
    }
  ]
}
```

### Client (Dart, `mobile/`)

```dart
// mobile/lib/src/api/models.dart — lenient parse like the rest of models.dart
class PushSubscription {
  const PushSubscription({required this.id, required this.endpoint, this.deviceLabel});
  factory PushSubscription.fromJson(Map<String, dynamic> json);
  final String id; final String endpoint; final String? deviceLabel;
}

class PendingConsent {
  const PendingConsent({required this.sessionId, required this.toolName, required this.toolCallId,
      required this.question, required this.options});
  factory PendingConsent.fromJson(Map<String, dynamic> json);
  final String sessionId; final String toolName; final String toolCallId;
  final String question; final List<String> options;
}

// mobile/lib/src/api/cortex_api.dart — CortexApi and HttpCortexApi
Future<PushSubscription> registerPushSubscription({required String endpoint, String? deviceLabel});
Future<void> removePushSubscription(String subscriptionId);       // 204 and 404 both succeed
Future<PendingConsent?> pendingConsent(String sessionId);         // 404 -> null; other errors throw

// mobile/lib/src/platform/payload.dart — pure Dart, no Flutter import
const String goalTerminalKind = 'goal_terminal';
const String consentPendingKind = 'consent_pending';
sealed class IncomingNotification { String get key; }
final class GoalTerminalNotification extends IncomingNotification {
  final String goalId; final String status; final String description;
  final String? message; final String? error;
  @override String get key => 'goal:$goalId:$status';
}
final class ConsentPendingNotification extends IncomingNotification {
  final String sessionId; final String toolName; final String toolCallId; final String question;
  @override String get key => 'consent:$sessionId:$toolCallId';
}
IncomingNotification? decodeNotificationPayload(String raw);       // unknown kind / missing field -> null
({String title, String body}) goalText({required String status, required String description,
    String? message, String? error});                            // one goal copy rule for local + push
({String title, String body}) notificationText(IncomingNotification notification);
int notificationIdFor(String key);                                // stable FNV-1a 31-bit hash of key

// mobile/lib/src/platform/notifications.dart
sealed class NotificationTarget { const NotificationTarget(); }
final class SessionTarget extends NotificationTarget { const SessionTarget(this.sessionId); final String sessionId; }
final class GoalTarget extends NotificationTarget { const GoalTarget(this.goalId); final String goalId; }
class AppNotification {
  const AppNotification({required this.key, required this.target, required this.title, required this.body});
  final String key; final NotificationTarget target; final String title; final String body;
}
enum NotificationPermissionState { granted, denied, notRequested }
abstract interface class NotificationGateway {
  Future<NotificationPermissionState> permission();
  Future<NotificationPermissionState> requestPermission();
  Future<void> openSystemSettings();
  Future<void> show(AppNotification notification);
  void Function(NotificationTarget target)? onTap;
  Future<NotificationTarget?> launchTarget();    // consumes the notification that launched the app
}
class LocalNotificationGateway implements NotificationGateway { ... } // flutter_local_notifications behind the seam

// mobile/lib/src/platform/presence.dart
class AppPresence { bool get resumed; void update(AppLifecycleState state); }

// mobile/lib/src/platform/unified_push.dart
abstract interface class PushEndpointRegistrar {
  Future<void> start(); Future<void> stop();
  Future<String?> currentEndpoint();
  Stream<String> get endpoints;                                   // rotated endpoints
  set onMessage(void Function(String payload)? handler);          // delivered push payloads
}
class UnifiedPushRegistrar implements PushEndpointRegistrar { ... } // UnifiedPush SDK behind the seam

// mobile/lib/src/storage/push_subscription_store.dart
abstract interface class PushSubscriptionStore {
  Future<String?> loadId(); Future<void> saveId(String id); Future<void> clearId();
  Future<bool> loadRationaleShown(); Future<void> saveRationaleShown();
}
class DevicePushSubscriptionStore implements PushSubscriptionStore { ... } // shared prefs 'cortex.push_subscription_id'

// mobile/lib/src/state/notification_center.dart — Riverpod Notifier + providers
class NotificationCenter extends Notifier<NotificationCenterState> {
  Future<void> registerDevice();                 // endpoint -> POST -> store id (rotation removes the old id)
  Future<void> unregisterDevice();               // DELETE stored id -> clear; best effort
  void onTurnEnded({required String sessionId, required int turnOrdinal,
      required TurnStatus status, String? body}); // complete/failed and ask_user awaitingAnswer
  void onConsentHalted({required String sessionId, required String toolCallId,
      required String question});               // consent:<session>:<tool_call_id>, same key as push
  void onGoalTerminal(Goal goal);
  void onPushMessage(String payload);            // appNotificationFromPayload -> _notify; unknown kind ignored
  void handleTap(NotificationTarget target);     // sets pendingGoalId / opens the session
  Future<void> consumeLaunchTarget();           // routes the cold-start launch target once
  void clearPendingGoal();                       // HomeShell consumed the goal navigation intent
}
final NotifierProvider<NotificationCenter, NotificationCenterState> notificationCenterProvider;
final FutureProvider<NotificationPermissionState> notificationPermissionProvider;
// Status watches notificationCenterProvider.select((s) => (s.registered, s.subscriptionId));
// (no separate PushRegistrationState mirror)

// mobile/lib/src/platform/background.dart — UnifiedPush background entrypoint
bool isUnifiedPushBackground(List<String> args);  // args.contains('--unifiedpush-bg')
AppNotification? appNotificationFromPayload(String payload); // decode + compose -> AppNotification
Future<void> runUnifiedPushBackground({PushEndpointRegistrar? registrar, NotificationGateway? gateway});

// Modified signatures
// mobile/lib/main.dart
Future<void> main(List<String> args);            // background flag -> runUnifiedPushBackground, else the app
// mobile/lib/src/state/chat_state.dart — ChatState gains `final bool checkingConsent;`
// mobile/lib/src/state/chat_controller.dart
Future<void> openSession(String sessionId);      // asks pendingConsent after history; loading -> card or text
// mobile/lib/src/state/providers.dart
Future<void> save(Pairing pairing);              // also registers the device (best effort)
Future<void> unpair();                           // also removes the device subscription (best effort)
// mobile/lib/src/ui/home_shell.dart — didChangeAppLifecycleState sets presence for every state
```

## Tests (the exits above are the list)

- **Server publisher** (`tests/unit/test_notifications.py`): `notification_for_event` maps
  `goal.completed` / `goal.failed` / `consent.requested` to the exact wire keys and returns None
  for anything else or missing ids; the consent payload has no answer/option/action field; the
  payload is facts, not rendered text; `handle_event` schedules and returns without awaiting
  network I/O; one POST per endpoint per key with an injected `httpx.MockTransport`; a repeated
  key posts once; an empty registry posts nothing; a non-2xx, a timeout and a transport error are
  logged and never raised; `idle()` awaits the scheduled tasks; `aclose()` cancels pending tasks;
  the schema check reads `migrations/*.sql` and sees `push_subscriptions` as the only new table;
  the ownership check finds the table name only under `cortex/notifications`.
- **Server routes** (`tests/unit/api/test_notifications_routes.py`): subscription POST requires
  Bearer (401), rejects non-http(s) and over-length endpoints (422), upserts one row and returns
  the same id on repeat; DELETE returns 204 for an existing and an unknown id and 422 for a bad
  uuid; pending-consent returns 200 with the gate's fields and exactly `CONSENT_OPTIONS` in order,
  404 for none / expired / no gate, 401 without token, 422 for a bad uuid, and never mutates the
  gate.
- **Server existing seams** (`tests/unit/execution/test_module.py`,
  `tests/unit/agentic/test_loop_consent.py`, `tests/unit/test_main_wiring.py`): a goal publishes
  one terminal event with `description`; the loop emits no terminal goal event; a consent halt
  publishes `consent.requested` once and a normal turn or goal never does; `initialize_app` wires
  the consent gate when host access is enabled and registers the publisher on the three event
  types; `shutdown` closes the publisher.
- **Module boundaries** (`tests/unit/test_module_boundaries.py`, `tests/unit/test_module_doors.py`,
  `uv run lint-imports`): the new module's protected contract, door rows, layers group member,
  shared and hostaccess forbidden lists.
- **Client** (`mobile/test/notifications_test.dart`, `mobile/test/notifications_payload_test.dart`):
  backgrounded-only local notifications for a turn ending/halting and a polled goal reaching
  terminal; suppressed while resumed; same key → same id and one notification; tap opens the
  session or the goal detail; rationale before the OS dialog and the denied state; endpoint
  register/rotate/unpair with a fake registrar and store; push message decoded and rendered from
  facts, unknown kind ignored; notification contract test reads the `KIND_*` constants and wire
  keys from the Python source; `flutter analyze` and the design-system tests green.
- **Docker hygiene** (`tests/unit/test_docker_hygiene.py`): the `ntfy` service exists, has no
  `depends_on` from Cortex and no Google/FCM references.

## Decision — UnifiedPush over self-hosted ntfy for background notifications

- **Choice**: background notifications travel from Cortex to the phone's UnifiedPush endpoint
  through a self-hosted `ntfy` service in `docker-compose.yml` (tailnet-reachable, no Google
  services, no `google-services.json`); the ntfy Android app is the UnifiedPush distributor and
  the app registers its endpoint with Cortex. Local notifications stay in the app for events while
  the app is alive.
- **Alternatives rejected**: FCM — works out of the box but pulls Google services and a
  `google-services.json` into the build; a server hook plus app polling or a foreground service —
  battery cost and contradicts the app's "no background polling" rule; a public `cortex://`
  deep-link scheme — another externally reachable surface with no second consumer.
- **Consequences**: one new compose service and one new outbound HTTP dependency (the publisher
  posts to endpoint URLs); the phone needs the ntfy app installed and pointed at the self-hosted
  server; no new config slice, no account and no per-message cost.
- **Owner sign-off**: 2026-12-28, owner in chat — "ntfy self-hosted (Recommended)".

## Decision — the notification wire contract publishes facts, and consent is navigation only

- **Choice**: the payload is a compact JSON object of facts (`kind` plus ids and fact fields) for
  two kinds, `goal_terminal` and `consent_pending`; the app composes title and body; unknown kinds
  are ignored. A consent notification carries no answer, option or action; tapping it opens Chat
  on the session, which reads `GET /sessions/{id}/pending-consent` (question, tool name, call id
  and the server's `CONSENT_OPTIONS`) to draw the frozen card; the answer is the verbatim label as
  the next chat message.
- **Alternatives rejected**: server-rendered title/body — duplicates presentation and drifts from
  the app's design system; approve/deny actions on the notification — the app owns no policy and
  only the card may send a label (ADR-0032); carrying the options in the notification or
  rebuilding the card from the stored question text — a stale card past the TTL, or the app
  guessing policy; returning an expiry timestamp — the pending lives on the executor's monotonic
  clock, so the route answers 404 when it is gone.
- **Consequences**: the wire contract is pinned on both sides by tests; the app has one decoder
  and one notification path for local and push; the server gains the read-only pending-consent
  route and wires the consent gate in `main.py` so the reopened card can actually be answered.
- **Owner sign-off**: 2026-12-28, owner in chat — "ntfy self-hosted (Recommended)" (the recorded
  answer carries: local notifications for foreground events, push for background events, a consent
  notification that only opens the app on the session and never approves from it, per ADR-0032).

## Decision — push subscriptions are stored server-side in one new table; notifications are never persisted

- **Choice**: one additive migration `013_push_subscriptions.sql` creates `push_subscriptions` (id,
  unique http/https endpoint, optional device label, timestamps) owned by `cortex.notifications`;
  `POST /notifications/subscriptions` upserts by endpoint, `DELETE /notifications/subscriptions/{id}`
  is an idempotent 204. No notification, delivery, outbox or history row is stored.
- **Alternatives rejected**: keeping endpoints in memory — a restart loses every device; an
  outbox with retries — stored state for an alert whose subject (goal, session, pending consent)
  is already the record; a config key for endpoints — not a per-device credential and it would
  need a restart to change.
- **Consequences**: the new module's table is the only new stored data; a lost notification loses
  nothing; Unpair removes the row best effort and a stale row costs one logged failed POST.
- **Owner sign-off**: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"
  (approved phase plan: ntfy publisher, server event hook and Android subscription contract).

## External fixtures

None: the distributor/ntfy is exercised through an injected `httpx.MockTransport` with synthetic
payloads defined by the wire contract, and the client plugins through the gateway/registrar seams;
no captured external sample is used.
