---
feature: mobile-device-verification
area: verification
entities: [Verification run]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/254
---

# Model: mobile-device-verification

The verification package for the Android client (#254 / #268): one owner
checklist, one script with `preflight`, `live` and `live --fixture`, and unit
tests. It changes no app or server code; the design model in
`docs/specs/mobile-device-verification.md` § *Model* is implemented as written.
Spec: `docs/specs/mobile-device-verification.md`.

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Verification run` (the checklist's results record, filled by the script and the owner) | yes — outcome advances through the pass | required, see [Verification run](#verification-run) |
| `Checklist item` | no — static prompt with a pass/fail cell | — |
| `APK` | no — build artefact (built, hashed) | — |
| `Session`, `Goal` | no new lifecycle — existing server flows, only exercised by the checks | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| MobileVerifyScript | external | tests/app/demo/mobile-device-verification.sh | `preflight`, `live`, `live --fixture` automation |
| MobileVerifyChecklist | external | docs/verification/mobile-device-verification.md | owner checklist, results table, automated-run record |
| MobileVerifyTests | external | tests/unit/test_mobile_device_verification.py | pytest coverage for checklist, preflight, live --fixture and model gate |
| ChatRouteModule | module | src.cortex.api.routes.chat | `src/cortex/api/routes/chat.py` |
| ChatStreamRoute | route | src.cortex.api.routes.chat.chat_stream | `src/cortex/api/routes/chat.py:130` |
| SessionsRoutes | module | src.cortex.api.routes.sessions | `src/cortex/api/routes/sessions.py` |
| GoalsRoutes | module | src.cortex.api.routes.goals | `src/cortex/api/routes/goals.py` |
| HealthRoute | route | src.cortex.api.routes.health.health_check | `src/cortex/api/routes/health.py:27` |
| AccessModule | module | src.cortex.shared.access | `src/cortex/shared/access.py:209` (`CONSENT_OPTIONS`) |
| ParseConsentReply | symbol | src.cortex.shared.access.parse_consent_reply | `src/cortex/shared/access.py:222` |
| AdminPanelServer | external | tests/app/demo/admin-panel-server.py | fixture precedent (real API app + fake pool) |

## Flow

Automated checks (no phone):

```mermaid
flowchart LR
  MobileVerifyChecklist --> Script[MobileVerifyScript]
  Script -->|preflight| Flutter[flutter analyze / test / build apk]
  Flutter --> APK[release APK + sha256]
  Script -->|live or live --fixture| API[Cortex API]
  API --> HealthRoute
  API --> SessionsRoutes
  API --> GoalsRoutes
  API --> ChatStreamRoute
  ChatStreamRoute --> ChatRouteModule
  ChatStreamRoute --> ParseConsentReply
  ParseConsentReply --> AccessModule
  Script -->|fixture precedent| AdminPanelServer
  Script --> Result[markdown result block + exit code]
  Result --> MobileVerifyChecklist
  MobileVerifyTests --> MobileVerifyChecklist
  MobileVerifyTests --> MobileVerifyScript
```

Owner's physical pass:

```mermaid
flowchart LR
  Owner --> Checklist[MobileVerifyChecklist]
  Checklist --> Pair[Pair over tailnet]
  Pair --> Turn[Streaming turn: text, tools, consent, ask_user, error]
  Turn --> SessionsGoals[Sessions and goals]
  SessionsGoals --> Profile[Profile-mode frame timings, 10-turn demo]
  Profile --> Appearance[Text scale 2.0, dark/light, reduced motion, haptics]
  Appearance -->|all pass| Record[Record result, update mobile-app.md Not done]
  Appearance -->|failure| Issue[Focused issue with device + repro]
```

## Sequence

```mermaid
sequenceDiagram
  participant Script as MobileVerifyScript
  participant API as Cortex API
  participant Chat as ChatStreamRoute
  participant Consent as AccessModule
  Script->>API: GET /health (no token)
  API-->>Script: 200 components + version
  Script->>API: GET /sessions?limit=20 (no token)
  API-->>Script: 401
  Script->>API: POST /sessions
  API-->>Script: 200 session id
  Script->>API: POST /sessions/{id}/resume
  API-->>Script: 200 state active
  Script->>Chat: POST /chat/stream
  Chat->>Consent: CONSENT_OPTIONS and parse_consent_reply(label)
  Chat-->>Script: SSE frames (thinking/text/tool/consent/ask_user/done/error)
  Script->>API: GET /sessions/{id}?limit=50
  API-->>Script: 200 session + messages
  Script->>API: POST /sessions/{id}/end
  API-->>Script: 200 state ended
  Script->>API: POST /goals then poll GET /goals/{id}
  API-->>Script: 200 goal, terminal completed/failed
  Script->>API: POST /sessions/{id}/resume after end
  API-->>Script: 404 terminal
```

## State machines

### Verification run

```mermaid
stateDiagram-v2
  %% Verification run
  [*] --> Prepared
  Prepared --> AutomatedGreen : preflight + live checks exit 0
  Prepared --> Blocked : automated check fails
  Blocked --> Prepared : fix or file issue
  AutomatedGreen --> AwaitingDevicePass : no Android device on this machine
  AwaitingDevicePass --> Passed : owner records every checklist row pass
  AwaitingDevicePass --> Failed : owner records a failing row with device + repro
  Passed --> Recorded : results table filled, mobile-app.md Not done updated
  Failed --> Recorded : focused issue filed with device + repro
  Recorded --> [*]
```

The states are documented outcomes in the checklist's results table, not code
enum values.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|
| 1 | `Verification run` | + | As-built model for #268: checklist, preflight/live script, unit tests and automated results record; states and flow match the design model in `docs/specs/mobile-device-verification.md` § *Model* | https://github.com/salvatorebottiglieri/botti-agent/issues/268 |
| 2 | Session/Goal checks | ~ | As-built sequence follows the #268 contract: resume the active session (200) before the turn, end it after the turn, then assert resume-after-end is 404 terminal — the design sequence wrote "end then /resume" without the 200/404 split; same session lifecycle states, no statechart change | https://github.com/salvatorebottiglieri/botti-agent/issues/268 |
