---
feature: mobile-home-widget
area: mobile
entities: [WidgetHealthStatus, WidgetPresence]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/250
---

# Model: mobile-home-widget

Android launcher shortcuts that land on a tab, and a home-screen App Widget that mirrors Cortex's
mascot presence and last `/health` answer without copying the pairing token. The feature is
#250 (tickets #263-#265); this model is the as-built snapshot of the design model in
[`docs/specs/mobile-home-widget.md`](../specs/mobile-home-widget.md) § `## Model`. Spec:
[`docs/specs/mobile-home-widget.md`](../specs/mobile-home-widget.md); design:
[`docs/design/mobile-home-widget.md`](../design/mobile-home-widget.md); decision:
[ADR-0032](../adr/0032-flutter-mobile-client.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Widget health status` (`notChecked` / `healthy` / `unhealthy` / `offline`) | yes — moves on a refresh result and on unpair | required, see [Widget health status](#widget-health-status) |
| `Widget presence` (`idle` / `thinking` / `acting` / `error`) | yes — mirrors the loop's `MascotState` and is published to the widget | required, see [Widget presence](#widget-presence) |
| `Launcher shortcut` (`new_chat` / `goals` / `status`) | no — static XML declaration, no state | — |
| `Widget snapshot` | no — cache of the two above; same lifecycle, not a third entity | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `MainActivity` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | channel host: `cortex/haptics`, `cortex/launch`, `cortex/widget`; cold `pendingTab` and warm `onNewIntent` |
| `LaunchIntents` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/LaunchIntents.kt` | `tabIdFrom`: `cortex://tab/<chat\|goals\|status>` → tab id or null |
| `WidgetChannel` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetChannel.kt` | `cortex/widget` handler: `setPairing`, `setMascotState`, `setHealth` |
| `WidgetSnapshot` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt` | `cortex_widget` store, two health records, `effectiveHealth` |
| `WidgetHealthClient` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetHealthClient.kt` | one unauthenticated `GET <baseUrl>/health` (10 s timeout, no retry) and `parseHealth` |
| `CortexWidgetProvider` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt` | `onUpdate` render, `onReceive` refresh, `ACTION_REFRESH`, single-flight |
| `LaunchSource` | external | `mobile/lib/src/platform/launch_source.dart` | `cortex/launch` seam: `initialTab`, `setTabHandler` |
| `SystemWidgetBridge` | external | `mobile/lib/src/platform/widget_bridge.dart` | `cortex/widget` seam, `WidgetWire` payloads, `WidgetHealth` |
| `LaunchController` | external | `mobile/lib/src/state/launch_controller.dart` | consumes `initialTab` once, routes `openTab`, holds the unpaired pending tab |
| `WidgetPresenceController` | external | `mobile/lib/src/state/widget_presence.dart` | listens to pairing, presence and health; pushes the snapshot |
| `presenceState` | external | `mobile/lib/src/state/presence.dart` | the single `ChatState` → `MascotState` mapping |
| `HomeShell` | external | `mobile/lib/src/ui/home_shell.dart` | shows the tab selected in `tabProvider` |
| `shortcuts.xml` | external | `mobile/android/app/src/main/res/xml/shortcuts.xml` | the three static shortcuts (`new_chat`, `goals`, `status`) |
| `cortex_widget_info.xml` | external | `mobile/android/app/src/main/res/xml/cortex_widget_info.xml` | `updatePeriodMillis="0"`, 110 dp minimum, layout |
| `cortex_widget prefs` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt` | SharedPreferences file `cortex_widget` (base URL, mascot, app/widget health) |
| `GET /health` | external | `src/cortex/api/routes/health.py` | existing unauthenticated route consumed by the widget; `HealthResponse` in `src/cortex/api/schemas.py` |

The rows carry kind `external` on purpose: the vendored model checkers read the **Python** facts
adapter (`guards/model_facts_python.py`), and the repository keeps no `docs/models/facts.json`
(`docs/specs/guards-ci.md` § "Facts source"). `Code` names the real file so
`guards/check_model.py --gate` verifies it exists; `guards/system_map.py` therefore lists this
feature with no server module, which is the truth — the Android client is not a module of the
server's import graph (`docs/specs/mobile-app.md`: a separate client, consumer only).

## Flow

Shortcut launch to a tab:

```mermaid
flowchart LR
  Launcher -->|long-press New chat / Goals / Status| Shortcut[shortcuts.xml: cortex://tab/<tab>]
  Shortcut --> MainActivity
  MainActivity -->|initialTab / openTab| LaunchChannel[cortex/launch]
  LaunchChannel --> LaunchSource[SystemLaunchSource]
  LaunchSource --> LaunchController
  LaunchController --> Tabs[tabs.dart: id to HomeTab]
  Tabs -->|unknown or missing id| Chat[Stay on default Chat]
  Tabs -->|paired| Shell[HomeShell shows requested tab]
  Tabs -->|unpaired| Pairing[PairingScreen; tab held pending]
  Pairing -->|pairing saved| Shell
  Widget[Widget body tap] -->|plain launcher intent| MainActivity
```

Widget refresh (tap or system update):

```mermaid
flowchart LR
  User -->|tap refresh control| Provider[CortexWidgetProvider · cortex_widget_info.xml]
  System -->|onUpdate on placement| Provider
  Provider -->|read snapshot from cortex_widget prefs| Snapshot[WidgetSnapshot]
  Snapshot -->|no base_url| NotPaired[Render Not paired; no request]
  Snapshot -->|base_url present| Health[WidgetHealthClient: GET /health, no token]
  Health -->|2xx status healthy or unhealthy| Store[setWidgetHealth status, version, time]
  Health -->|timeout, error, non-2xx, malformed| Offline[setWidgetHealth offline, time]
  Store --> Render[Render mascot + effective health]
  Offline --> Render
  Render --> Widget[Update RemoteViews]
```

App pushes presence to the widget:

```mermaid
flowchart LR
  Pairing[pairingProvider] --> Pub[WidgetPresenceController]
  Presence[presenceState chatProvider] --> Pub
  HealthP[healthProvider] --> Pub
  Pub --> Bridge[SystemWidgetBridge]
  Bridge -->|cortex/widget channel| Native[WidgetChannel]
  Native --> Store[WidgetSnapshot]
  Store --> Render[CortexWidgetProvider RemoteViews]
```

## Sequence

Shortcut launch (cold and warm):

```mermaid
sequenceDiagram
  participant Launcher
  participant MainActivity
  participant LaunchSource as SystemLaunchSource
  participant LaunchController
  participant Tabs as tabs.dart / tabProvider
  participant Shell as HomeShell / PairingScreen

  Launcher->>MainActivity: VIEW cortex://tab/goals
  MainActivity->>MainActivity: LaunchIntents parses pending tab = goals
  LaunchSource->>MainActivity: initialTab (cortex/launch)
  MainActivity-->>LaunchSource: "goals" (consumed once)
  LaunchSource-->>LaunchController: initial tab id
  LaunchController->>Tabs: select(HomeTab.goals)
  alt paired
    Tabs-->>Shell: HomeShell shows Goals
  else unpaired
    Shell-->>Shell: PairingScreen; goals held pending
    Note over Shell,LaunchController: after pairing saved, pending tab applied once
  end
  Note over Launcher,MainActivity: warm tap: onNewIntent -> MainActivity invokes openTab("chat") on Dart
```

Widget refresh (tap or system update):

```mermaid
sequenceDiagram
  participant User
  participant Provider as CortexWidgetProvider
  participant Store as WidgetSnapshot
  participant Client as WidgetHealthClient
  participant Cortex as GET /health

  User->>Provider: explicit refresh broadcast (or system onUpdate)
  Provider->>Store: read base_url
  alt no base_url
    Store-->>Provider: null
    Provider-->>User: render Not paired (no request)
  else paired
    alt refresh already in flight
      Provider->>Provider: ignore (single-flight)
    else
      Provider->>Provider: goAsync() + render Checking…
      Provider->>Client: fetch(base_url)
      Client->>Cortex: GET <baseUrl>/health (no Authorization, 10 s timeout)
      alt 2xx with status
        Cortex-->>Client: {status, version}
        Client->>Store: setWidgetHealth(status, version, now)
      else timeout / error / non-2xx / malformed
        Client->>Store: setWidgetHealth(offline, null, now)
      end
      Provider->>Store: effectiveHealth()
      Store-->>Provider: whole record with greater checked_at
      Provider-->>User: render RemoteViews, finish()
    end
  end
```

App publishes presence to the widget:

```mermaid
sequenceDiagram
  participant P as pairing / presence / health providers
  participant Pub as WidgetPresenceController
  participant Bridge as SystemWidgetBridge
  participant Native as WidgetChannel (Kotlin)
  participant Store as WidgetSnapshot
  participant Provider as CortexWidgetProvider

  Note over P,Pub: app startup and every change (pairing save/unpair, mascot state, health result)
  P-->>Pub: base URL? / MascotState / Health result
  Pub->>Bridge: setPairing(baseUrl?) / setMascotState(state) / setHealth(record)
  Bridge->>Native: cortex/widget MethodChannel
  Native->>Store: write owned keys (base_url, mascot_state, app_health_*)
  Native->>Provider: updateAll(context) -> render RemoteViews from snapshot
```

## State machines

### Widget health status

```mermaid
stateDiagram-v2
  %% Widget health status
  [*] --> NotChecked
  NotChecked --> Healthy : refresh returns healthy
  NotChecked --> Unhealthy : refresh returns unhealthy
  NotChecked --> Offline : refresh fails
  Healthy --> Healthy : refresh returns healthy
  Healthy --> Unhealthy : refresh returns unhealthy
  Healthy --> Offline : refresh fails
  Unhealthy --> Healthy : refresh returns healthy
  Unhealthy --> Unhealthy : refresh returns unhealthy
  Unhealthy --> Offline : refresh fails
  Offline --> Healthy : refresh returns healthy
  Offline --> Unhealthy : refresh returns unhealthy
  Offline --> Offline : refresh fails
  Healthy --> NotChecked : unpair
  Unhealthy --> NotChecked : unpair
  Offline --> NotChecked : unpair
```

`effectiveHealth` chooses between the app's pushed record and the widget's fetched record by
`checked_at` (exact tie → the widget record); the state names above are the rendered display
state, `NotChecked` being the absence of both records.

### Widget presence

```mermaid
stateDiagram-v2
  %% Widget presence (MascotState)
  [*] --> Idle
  Idle --> Thinking : turn streaming, no open tool
  Thinking --> Acting : tool_start
  Acting --> Thinking : tool_done with no open tool
  Thinking --> Idle : done, incomplete or awaitingAnswer
  Acting --> Idle : done, incomplete or awaitingAnswer
  Thinking --> Error : error frame or transport drop
  Acting --> Error : error frame or transport drop
  Error --> Idle : new session or clear
  Error --> Thinking : next turn streaming
```

The widget stores the mascot state string (`idle` / `thinking` / `acting` / `error`) and renders
the resting or thinking pose with the outline / accent / success / danger ring.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

No semantic delta from the design snapshot: every state, transition, flow step and element above
matches `docs/specs/mobile-home-widget.md` § `## Model` and the implemented code. The as-built
differences are mechanical: the model's home is this file and the Elements rows use the real file
paths and the `external` kind because the Python facts adapter indexes server modules only.

## Notes

- **One writer per snapshot key.** `WidgetSnapshot` owns `cortex_widget`; Dart pushes through
  `cortex/widget` and the widget's refresh writes only `widget_health_*`. `app_health_*` and
  `widget_health_*` never share a key (L-013), so a mascot update cannot clobber a health answer.
- **Token boundary.** The widget path never reads `FlutterSecureStorage` or
  `FlutterSharedPreferences`; `/health` is unauthenticated and the widget sends no
  `Authorization` header.
- **Refresh is a last-known cache, not live server state.** The widget keeps the last committed
  snapshot when the Flutter process is dead; only a tap on the refresh control (or an app push)
  changes it. No timed poll.
- **Device-unverified parts.** Launcher long-press delivery, `AppWidgetProvider` rendering and
  the real `HttpURLConnection` path have no Android/JVM test runner in CI; they are pinned from the
  repository files and the release APK build, while the Dart seams are exercised by
  `mobile/test/widget_*_test.dart` (recorded in the spec's *Further notes* and *Out of scope*).
