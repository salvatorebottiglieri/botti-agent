---
feature: mobile-notifications
area: notifications
entities: [Notification, PushSubscription]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/249
---

# Model: mobile-notifications

The owner's phone told when a turn, a goal or a consent halt ends, as built
through #258-#262: local notifications while the app is alive, UnifiedPush push
over a self-hosted ntfy for background events, and the frozen consent card on
reopen. Spec: `docs/specs/mobile-notifications.md`; decision: ADR-0034.

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Notification` | yes — raised by an event, shown or replaced, suppressed, tapped or dismissed | required, see [Notification](#notification) |
| `PushSubscription` | yes — registered by pairing, re-registered on endpoint rotation, removed on unpair | required, see [PushSubscription](#pushsubscription) |
| `PendingConsent` | no — existing TTL record, not changed by this feature | — |
| `Goal` | no — existing `GoalStatus`, not changed | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Notifications | module | src.cortex.notifications | `src/cortex/notifications/__init__.py` |
| NotificationKind | entity | src.cortex.notifications.models.NotificationKind | `src/cortex/notifications/models.py:12` |
| Notification | entity | src.cortex.notifications.models.Notification | `src/cortex/notifications/models.py:27` |
| PushSubscription | entity | src.cortex.notifications.models.PushSubscription | `src/cortex/notifications/models.py:19` |
| NotificationPublisher | symbol | src.cortex.notifications.publisher.NotificationPublisher | `src/cortex/notifications/publisher.py:82` |
| notification_for_event | symbol | src.cortex.notifications.publisher.notification_for_event | `src/cortex/notifications/publisher.py:27` |
| PostgresPushSubscriptionRepository | symbol | src.cortex.notifications.repository.PostgresPushSubscriptionRepository | `src/cortex/notifications/repository.py` |
| RegisterSubscription | route | src.cortex.api.routes.notifications.register_subscription | `src/cortex/api/routes/notifications.py:30` |
| RemoveSubscription | route | src.cortex.api.routes.notifications.remove_subscription | `src/cortex/api/routes/notifications.py:52` |
| PendingConsentRoute | route | src.cortex.api.routes.sessions.get_pending_consent | `src/cortex/api/routes/sessions.py:221` |
| ExecutionModule | module | src.cortex.execution.module | `src/cortex/execution/module.py` |
| AgentLoop | module | src.cortex.agentic.loop | `src/cortex/agentic/loop.py` |
| EventBus | module | src.cortex.events.bus | `src/cortex/events/bus.py` |
| ntfy | external | docker-compose.yml | `docker-compose.yml` |
| NotificationCenter | external | mobile/lib/src/state/notification_center.dart | `mobile/lib/src/state/notification_center.dart` |

## Flow

```mermaid
flowchart LR
  EM[ExecutionModule] -->|goal.completed / goal.failed| EB[EventBus]
  AL[AgentLoop] -->|consent.requested| EB
  EB -->|handle_event| NP[NotificationPublisher]
  NP -->|notification_for_event| MAP[notification_for_event]
  MAP --> KIND[NotificationKind]
  MAP --> NOTIF[Notification facts]
  NP -->|list_all| REPO[PostgresPushSubscriptionRepository]
  REPO --> SUB[PushSubscription rows]
  MOD[Notifications module] --> NP
  MOD --> REPO
  REG[RegisterSubscription] -->|upsert by endpoint| REPO
  DEL[RemoveSubscription] -->|delete id, 204| REPO
  NP -->|POST body to each endpoint| NTY[ntfy self-hosted]
  NTY -->|UnifiedPush delivery| NC[NotificationCenter]
  CC[ChatController / GoalDetailController] -->|backgrounded turn or goal end| NC
  NC -->|same key, same Android id| NOTIF
  NC -->|tap| TAP{kind}
  TAP -->|goal_terminal| GD[GoalDetailScreen by goal_id]
  TAP -->|consent_pending| PC[PendingConsentRoute]
  PC -->|200 frozen card, 404 stored text| CHAT[Chat session]
```

## Sequence

```mermaid
sequenceDiagram
  participant EM as ExecutionModule
  participant AL as AgentLoop
  participant EB as EventBus
  participant NP as NotificationPublisher
  participant DB as PostgresPushSubscriptionRepository
  participant NT as ntfy
  participant APP as NotificationCenter
  participant API as PendingConsentRoute
  participant GATE as ConsentGate

  EM->>EB: publish goal.completed {goal_id, description, message, iterations}
  EB->>NP: handle_event(event)
  NP->>NP: notification_for_event -> Notification
  NP-->>EB: return (delivery scheduled, not awaited)
  NP->>DB: list_all()
  DB-->>NP: PushSubscription endpoints
  NP->>NT: POST <endpoint> {kind: goal_terminal, ...}
  NT->>APP: push message
  APP->>APP: decode, key goal:<id>:<status>, show notification
  Note over APP: tap -> GoalDetailScreen(goal_id) via GET /goals/{id}

  AL->>EB: publish consent.requested {session_id, tool_name, tool_call_id, question}
  EB->>NP: handle_event(event)
  NP-->>EB: return (delivery scheduled, not awaited)
  NP->>NT: POST <endpoint> {kind: consent_pending, ...}
  NT->>APP: push message
  APP->>APP: decode, show Consent needed with no actions
  Note over APP: tap -> open Chat on session_id
  APP->>API: GET /sessions/{session_id}/pending-consent
  API->>GATE: pending_consent(session_id)
  alt answerable and unexpired
    GATE-->>API: PendingConsent
    API-->>APP: 200 {options: CONSENT_OPTIONS}
    APP->>APP: frozen consent card, label sent verbatim
  else none, expired or gate disabled
    API-->>APP: 404
    APP->>APP: stored question as text, composer active
  end
```

## State machines

### Notification

A notification exists only as a hint: raised by an event, suppressed while the
app is in front, or shown once per key and replaced in place on a duplicate;
a tap navigates, a dismiss ends it.

```mermaid
stateDiagram-v2
  %% Notification
  [*] --> Raised: event (turn end or halt, goal terminal, consent pending)
  Raised --> Suppressed: app resumed and screen visible
  Raised --> Shown: app not resumed, or push delivery
  Shown --> Shown: same key arrives again (replace in place)
  Shown --> Tapped: user taps
  Shown --> Dismissed: user dismisses
  Tapped --> [*]: navigate to session or goal
  Dismissed --> [*]
  Suppressed --> [*]
```

### PushSubscription

A device endpoint is one row keyed by its endpoint URL: pairing registers it,
endpoint rotation re-registers the same row, and Unpair removes it.

```mermaid
stateDiagram-v2
  %% PushSubscription
  [*] --> Registered: pairing registers the UnifiedPush endpoint
  Registered --> Registered: endpoint rotated (upsert by endpoint)
  Registered --> [*]: Unpair removes the subscription
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

## Notes

No semantic delta from the design model: the design's flows and statecharts
hold as built; the concrete names, routes, storage and wiring are the Elements
table above. The Dart elements are listed as `external` because the code-facts
adapter indexes Python only.
