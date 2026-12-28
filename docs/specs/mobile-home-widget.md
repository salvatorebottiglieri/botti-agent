---
feature: mobile-home-widget
repo: salvatorebottiglieri/botti-agent
branch: feat-250-mobile-home-widget
tracker: #250
---

# Mobile home widget and launcher shortcuts

> Tracker: issue #250. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | widget and shortcuts are home-screen UI (layout, launcher labels) | — | — |
| 3 · System architecture | run | native widget/token seam and the keystore boundary | — | — |
| 4 · Tickets | run | shortcuts, widget provider, presence data | — | — |
| 5 · Program design | run | widget native bridge and refresh contract | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-home-widget.md`, `mobile/lib/`, `mobile/test/`, `mobile/android/app/src/main/` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-home-widget.md, mobile/android/app/src/main/, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/android/app/src/main/ is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Problem Statement

Cortex's sense of presence — the mascot ring for `idle` / `thinking` / `acting` / `error` and the
last `GET /health` answer — is visible only while the app is open. Android's launcher offers two
cheap resident surfaces that need no server change: long-press app shortcuts that land directly on
a tab, and a home-screen App Widget that shows the mascot in its state and the last `/health`
answer (or `offline`). The app has neither today: no shortcut XML, no widget provider, no entry
point that takes an initial tab (`HomeShell` and `tabProvider` always start on Chat), and no
bridge that carries presence out of the running Flutter process. The pairing token is
keystore-backed and must stay there; a widget must not copy it into plain widget-readable
storage.

## Solution

Three static launcher shortcuts — **New chat**, **Goals**, **Status** — open the app on the
matching tab, and one small Android App Widget renders Cortex presence with a native
`AppWidgetProvider` (no new dependency): the mascot in its last published state plus the last
`/health` answer (`healthy` / `unhealthy` / `offline`).

The Dart app pushes the pairing base URL, the mascot state and its `/health` result to the widget
over a `cortex/widget` method channel; native stores that small snapshot in its own
`cortex_widget` preferences. The widget reads no token — `/health` is unauthenticated — and makes
one `GET /health` per explicit refresh (refresh control tap, system `onUpdate`), never a timed
poll (`updatePeriodMillis = 0`). Tapping the widget body opens the app. No server endpoint
changes and the pairing token stays in `FlutterSecureStorage`.

## Sources of truth

| Fact | Home |
|---|---|
| The API contract the client reads (`GET /health`, no token) | `src/cortex/api/routes/health.py`, `src/cortex/api/main.py` |
| The mobile app contract, design tokens, mascot states | [`mobile-app.md`](mobile-app.md), ADR-0032 |
| Pairing storage (URL in prefs, token in keystore) | `mobile/lib/src/storage/pairing_store.dart` |
| Tabs and the selected tab | `mobile/lib/src/state/tabs.dart`, `mobile/lib/src/ui/home_shell.dart` |
| Presence mapping from the loop | `mobile/lib/src/ui/presence_mascot.dart`, `mobile/lib/design/mascot.dart` |
| Health state and app-resume refresh | `mobile/lib/src/state/providers.dart`, `mobile/lib/src/ui/home_shell.dart` |
| Android manifest, activity, icons and strings | `mobile/android/app/src/main/` |
| Design-system values and guards | `mobile/lib/design/tokens.dart`, `mobile/test/design_system_test.dart` |

## User Stories

1. As a Cortex user, I want a **New chat** shortcut when I long-press the app icon, so that I land on the Chat surface without opening the app and hunting for the tab.
2. As a Cortex user, I want a **Goals** shortcut when I long-press the app icon, so that one tap opens the Goals list.
3. As a Cortex user, I want a **Status** shortcut when I long-press the app icon, so that one tap opens the health surface.
4. As a Cortex user, I want a shortcut tapped while the app is already open to switch to its tab, so that I do not lose my place or restart the app.
5. As a Cortex user who has not paired yet, I want a shortcut to open the pairing screen first and still land on the requested tab after pairing, so that the shortcut works on a fresh install.
6. As a Cortex user, I want **New chat** to only open the Chat tab and never discard a conversation or race a running turn, so that navigation from the launcher cannot lose work.
7. As a Cortex user, I want a home-screen widget that shows the mascot in its current state (idle, thinking, acting, error), so that I can read Cortex's presence at a glance.
8. As a Cortex user, I want the widget to show the last `/health` answer (`healthy` / `unhealthy`) or `offline`, so that I know whether my Cortex is reachable without opening the app.
9. As a Cortex user, I want the widget to show a `Not checked` / `Not paired` state instead of pretending, so that a fresh or unpaired widget never lies.
10. As a Cortex user, I want tapping a refresh control on the widget to run a single `GET /health` and update the widget in place, so that I control the network use and the battery cost.
11. As a Cortex user, I want tapping the widget body to open the app, so that the widget is a shortcut to Cortex without forcing a tab change on an open conversation.
12. As a Cortex user, I want the widget to make no polling loop of its own, so that it does not wake the radio on a timer when nobody is looking.
13. As a Cortex user, I want the widget's colours, type sizes, spacing and mascot to follow the app's design tokens, so that the widget reads as the same Cortex.
14. As a Cortex user, I want the widget to update immediately when the app changes mascot state or refreshes health, so that the home screen stays in step while the app is in use.
15. As a security-conscious owner, I want the pairing token to remain keystore-backed and absent from widget-readable plain storage, so that adding a widget does not widen the token's exposure.
16. As a Cortex user who unpairs, I want the widget to clear the server address and last health and show `Not paired`, so that unpairing leaves nothing server-specific on the home screen.
17. As an accessibility user, I want the widget to expose a content description naming the mascot state and health, so that a screen reader announces the same facts a sighted user sees.
18. As a maintainer, I want the shortcut mapping, snapshot payload and token boundary pinned by tests, so that an Android or Flutter change cannot silently break the widget or leak the token.
19. As a maintainer, I want no new server endpoint and no new Flutter or Gradle dependency, so that this feature lands on the existing contract and stays cheap to keep green.

## Premises

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | No home-screen widget or launcher shortcut resources exist yet. | `cd mobile && { ls android/app/src/main/res; grep -c -e appwidget -e android.app.shortcuts android/app/src/main/AndroidManifest.xml; } \| paste -sd' ' -` | `drawable drawable-v21 mipmap-hdpi mipmap-mdpi mipmap-xhdpi mipmap-xxhdpi mipmap-xxxhdpi values values-night 0` | Confirmed |
| P2 | The shell entry point in `home_shell.dart` / `tabs.dart` already accepts an initial tab so a shortcut can land on one. | `cd mobile && { grep -n 'HomeShell({' lib/src/ui/home_shell.dart; grep -n 'build() => HomeTab.chat' lib/src/state/tabs.dart; } \| paste -sd' ' -` | `19:  const HomeShell({super.key}); 18:  HomeTab build() => HomeTab.chat;` | Falsified |
| P3 | A native `AppWidgetProvider` can read the stored pairing (URL + token) directly from device storage. | `P=/mnt/muletto/workspace/.cache/pub-cache/hosted/pub.dev; echo "token_store=$(grep -o -m1 '\"FlutterSecureStorage\"' $P/flutter_secure_storage-11.2.0/android/src/main/java/com/it_nomads/fluttersecurestorage/FlutterSecureStorageConfig.java) cipher=$(grep -o -m1 'AES_GCM_NoPadding' $P/flutter_secure_storage-11.2.0/android/src/main/java/com/it_nomads/fluttersecurestorage/FlutterSecureStorageConfig.java) url_store=$(grep -o -m1 '\"FlutterSharedPreferences\"' $P/shared_preferences_android-2.5.5/android/src/main/kotlin/io/flutter/plugins/sharedpreferences/SharedPreferencesPlugin.kt)"` | `token_store="FlutterSecureStorage" cipher=AES_GCM_NoPadding url_store="FlutterSharedPreferences"` | Falsified |
| P4 | `GET /health` is mounted before the protected routes and takes no auth dependency. | `python3 -c "from pathlib import Path; m=Path('src/cortex/api/main.py').read_text(); h=Path('src/cortex/api/routes/health.py').read_text(); print('health_mounted_before_protected=' + str(m.index('include_router(health_router)') < m.index('# Protected routes')), 'auth_dep_in_health=' + str('get_api_key' in h))"` | `health_mounted_before_protected=True auth_dep_in_health=False` | Confirmed |
| P5 | The `/health` response carries the status, components and version the widget shows. | `grep -n -A8 'class HealthResponse' src/cortex/api/schemas.py \| paste -sd' ' -` | `206:class HealthResponse(BaseModel): 207-    """Overall health response.""" 208- 209-    status: Literal["healthy", "unhealthy"] 210-    components: dict[str, HealthStatus] = Field(default_factory=dict) 211-    version: str 212-    timestamp: datetime 213- 214-` | Confirmed |
| P6 | The pairing token is written only to secure storage; the base URL is written to plain shared preferences. | `cd mobile && grep -n -e urlKey -e tokenKey -e _secure.write -e prefs.setString lib/src/storage/pairing_store.dart \| paste -sd' ' -` | `66:  static const String urlKey = 'cortex.base_url'; 67:  static const String tokenKey = 'cortex.token'; 75:    final url = prefs.getString(urlKey); 76:    final token = await _secure.read(key: tokenKey); 84:    await prefs.setString(urlKey, pairing.baseUrl); 85:    await _secure.write(key: tokenKey, value: pairing.token); 91:    await prefs.remove(urlKey); 92:    await _secure.delete(key: tokenKey);` | Confirmed |
| P7 | flutter_secure_storage keeps Android values in its own `FlutterSecureStorage` preferences encrypted with AES-GCM, not in `FlutterSharedPreferences`. | `P=/mnt/muletto/workspace/.cache/pub-cache/hosted/pub.dev; grep -h -e DEFAULT_PREF_NAME -e DEFAULT_STORAGE_CIPHER_ALGORITHM -e DEFAULT_KEY_CIPHER_ALGORITHM $P/flutter_secure_storage-11.2.0/android/src/main/java/com/it_nomads/fluttersecurestorage/FlutterSecureStorageConfig.java \| head -3 \| sed 's/^ *//' \| paste -sd' ' -` | `private static final String DEFAULT_PREF_NAME = "FlutterSecureStorage"; private static final String DEFAULT_STORAGE_CIPHER_ALGORITHM = "AES_GCM_NoPadding"; private static final String DEFAULT_KEY_CIPHER_ALGORITHM = "RSA_ECB_OAEPwithSHA_256andMGF1Padding";` | Confirmed |
| P8 | The legacy `shared_preferences` API stores keys in the plain `FlutterSharedPreferences` file with a `flutter.` prefix. | `P=/mnt/muletto/workspace/.cache/pub-cache/hosted/pub.dev; { grep -n 'SHARED_PREFERENCES_NAME =' $P/shared_preferences_android-2.5.5/android/src/main/kotlin/io/flutter/plugins/sharedpreferences/SharedPreferencesPlugin.kt; grep -n 'getSharedPreferences(SHARED_PREFERENCES_NAME' $P/shared_preferences_android-2.5.5/android/src/main/kotlin/io/flutter/plugins/sharedpreferences/LegacySharedPreferencesPlugin.kt; grep -n "_prefix = 'flutter.'" $P/shared_preferences-2.5.6/lib/src/shared_preferences_legacy.dart; } \| paste -sd' ' -` | `33:const val SHARED_PREFERENCES_NAME = "FlutterSharedPreferences" 34:    context.getSharedPreferences(SHARED_PREFERENCES_NAME, Context.MODE_PRIVATE) 22:  static String _prefix = 'flutter.'; 69:    _prefix = 'flutter.';` | Confirmed |
| P9 | The app already refreshes `/health` on resume and keeps the last answer in `healthProvider`. | `cd mobile && grep -n -e didChangeAppLifecycleState -e 'healthProvider.notifier).refresh' lib/src/ui/home_shell.dart \| paste -sd' ' -` | `41:  void didChangeAppLifecycleState(AppLifecycleState state) { 45:      ref.read(healthProvider.notifier).refresh();` | Confirmed |
| P10 | The mascot vocabulary is `idle`/`thinking`/`acting`/`error` in Dart, and no Android XML token mirror exists yet (`res/values` holds only `styles.xml`). | `cd mobile && { grep -n -e 'idle,' -e 'thinking,' -e 'acting,' -e 'error;' lib/design/mascot.dart \| head -4; ls android/app/src/main/res/values; } \| paste -sd' ' -` | `12:  idle, 13:  thinking, 14:  acting, 15:  error; styles.xml` | Confirmed |
| P11 | The design-system magic-number guard scans only Dart `lib/`, so Android XML resources need their own token-parity test. | `cd mobile && grep -n -e listSync -e "startsWith('lib/design/')" test/design_system_test.dart \| paste -sd' ' -` | `34:      .listSync(recursive: true) 37:      .where((file) => !file.path.startsWith('lib/design/'))` | Confirmed |
| P12 | The manifest is `singleTop` with INTERNET and one MAIN/LAUNCHER filter, and `MainActivity` already uses one `MethodChannel` (`cortex/haptics`) — no launch channel exists. | `cd mobile && { grep -n -e launchMode -e INTERNET -e intent-filter android/app/src/main/AndroidManifest.xml; grep -n MethodChannel android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt; } \| paste -sd' ' -` | `3:    <uses-permission android:name="android.permission.INTERNET"/> 14:            android:launchMode="singleTop" 28:            <intent-filter> 31:            </intent-filter> 5:import io.flutter.plugin.common.MethodChannel 13:        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/haptics")` | Confirmed |
| P13 | No widget bridge exists yet in Dart or Kotlin (`cortex/widget` / `AppWidget` hits = 0). | `cd mobile && grep -rn -e cortex/widget -e AppWidget -e appwidget lib android/app/src/main/kotlin \| wc -l` | `0` | Confirmed |
| P14 | No extra Android Gradle dependencies are declared (a native provider must use platform APIs only). | `cd mobile && grep -c 'implementation(' android/app/build.gradle.kts` | `0` | Confirmed |
| P15 | A cross-language source-inspection test precedent already exists (`consent_options_test.dart` reads Python source). | `cd mobile && grep -n -e 'File(' -e CONSENT_OPTIONS test/consent_options_test.dart \| head -3 \| paste -sd' ' -` | ``10:/// `CONSENT_OPTIONS: tuple[str, ...] = ("approve", "approve for this session", 14:    r'CONSENT_OPTIONS\s*:\s*tuple\[str,\s*\.\.\.\]\s*=\s*\(', 16:  expect(declaration, isNotNull, reason: 'CONSENT_OPTIONS not found in access.py');`` | Confirmed |
| P16 | The channel seam convention (`MethodChannel` wrapped in an injectable platform interface) exists in `haptics.dart`. | `cd mobile && grep -n MethodChannel lib/src/platform/haptics.dart \| head -2 \| paste -sd' ' -` | `36:  static const MethodChannel channel = MethodChannel('cortex/haptics');` | Confirmed |
| P17 | The mobile baseline on this branch is green: `flutter analyze` finds no issues and the suite has 122 passing tests. | `cd mobile && (flutter analyze 2>&1 \| tail -1; flutter test 2>&1 \| tail -1) \| paste -sd' ' -` | `No issues found! (ran in 2.7s) 00:15 +122: All tests passed!` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| Widget health status (`notChecked` / `healthy` / `unhealthy` / `offline`) | yes — moves on refresh result and on unpair | required |
| Widget presence (mascot `idle` / `thinking` / `acting` / `error`) | yes — mirrors the loop's `MascotState` and is published to the widget | required |
| Launcher shortcut (`new_chat` / `goals` / `status`) | no — static XML declaration, no state | — |
| Widget snapshot | no — cache of the two above; same lifecycle, not a third entity | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `MainActivity` | module | `com.cortex.cortex_mobile.MainActivity` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` |
| `LaunchIntents` | module | design-time — `com.cortex.cortex_mobile.LaunchIntents` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/LaunchIntents.kt` (design-time) |
| `WidgetChannel` | module | design-time — `com.cortex.cortex_mobile.WidgetChannel` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetChannel.kt` (design-time) |
| `WidgetSnapshot` | entity | design-time — `com.cortex.cortex_mobile.WidgetSnapshot` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt` (design-time) |
| `CortexWidgetProvider` | module | design-time — `com.cortex.cortex_mobile.CortexWidgetProvider` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt` (design-time) |
| `WidgetHealthClient` | module | design-time — `com.cortex.cortex_mobile.WidgetHealthClient` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetHealthClient.kt` (design-time) |
| `cortex_widget` prefs | entity | design-time — Android `SharedPreferences` file `cortex_widget` | data model in `## System Architecture` |
| `cortex/launch` | route | design-time — method channel `cortex/launch` | channel contract in `## System Architecture` |
| `cortex/widget` | route | design-time — method channel `cortex/widget` | channel contract in `## System Architecture` |
| `LaunchSource` | module | design-time — `cortex_mobile/src/platform/launch_source.dart` | `mobile/lib/src/platform/launch_source.dart` (design-time) |
| `WidgetBridge` | module | design-time — `cortex_mobile/src/platform/widget_bridge.dart` | `mobile/lib/src/platform/widget_bridge.dart` (design-time) |
| `LaunchController` | module | design-time — `cortex_mobile/src/state/launch_controller.dart` | `mobile/lib/src/state/launch_controller.dart` (design-time) |
| `WidgetPresenceController` | module | design-time — `cortex_mobile/src/state/widget_presence.dart` | `mobile/lib/src/state/widget_presence.dart` (design-time) |
| `presenceState` | symbol | design-time — `cortex_mobile/src/state/presence.dart` (moved from `ui/presence_mascot.dart`) | `mobile/lib/src/state/presence.dart` (design-time) |
| `tabs.dart` | module | `cortex_mobile/src/state/tabs.dart` | `mobile/lib/src/state/tabs.dart` |
| `home_shell.dart` | module | `cortex_mobile/src/ui/home_shell.dart` | `mobile/lib/src/ui/home_shell.dart` |
| `GET /health` | route | `cortex.api.routes.health.health_check` | `src/cortex/api/routes/health.py:28` |
| `HealthResponse` | symbol | `cortex.api.schemas.HealthResponse` | `src/cortex/api/schemas.py:206` |
| `pairing_store.dart` | module | `cortex_mobile/src/storage/pairing_store.dart` | `mobile/lib/src/storage/pairing_store.dart` |

### Flow

Shortcut launch to a tab:

```mermaid
flowchart LR
  Launcher -->|long-press New chat / Goals / Status| Shortcut[cortex://tab/&lt;tab&gt;]
  Shortcut --> MainActivity
  MainActivity -->|initialTab / openTab| LaunchChannel[cortex/launch]
  LaunchChannel --> LaunchSource[SystemLaunchSource]
  LaunchSource --> LaunchController[LaunchController]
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
  User -->|tap refresh control| Provider[CortexWidgetProvider]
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

### Sequence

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

### State machines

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

## Design answers

nessuna domanda aperta — the owner supplied no separate design answer for #250; every choice
below sits inside the approved plan (three tab shortcuts, a presence widget on mascot state +
last `/health`, token kept keystore-backed, tap-to-refresh preferred, no server change) and is
decided here with its rationale under L-007.

## Implementation decisions

- **D1 — Native Android App Widget, no Flutter plugin.** A small Kotlin `AppWidgetProvider` with
  `RemoteViews`, `HttpURLConnection` and `org.json`, no new dependency in `pubspec.yaml` or
  Gradle. It works with the Flutter engine dead and needs no background isolate. Rejected:
  `home_widget` (new dependency, background Dart isolate per refresh, plugin-owned storage) and
  WorkManager (new dependency plus the polling loop the issue asks to avoid). Rationale L-007:
  smallest base, matches ADR-0032's dependency discipline.
- **D2 — Token boundary.** The widget path never reads, stores or sends the pairing token. Dart
  pushes only the base URL, the mascot state and the health summary over `cortex/widget`;
  native keeps them in its own `cortex_widget` SharedPreferences. `/health` is unauthenticated
  (P4), so the widget sends no `Authorization` header. On unpair Dart pushes a null base URL and
  native clears the server-derived fields, so the widget shows `Not paired` and makes no
  request. Rationale L-007: `FlutterSecureStorage` remains the only home of the token; the
  widget never needs to decrypt or copy it.
- **D3 — Refresh is tap/edge driven, never polled.** `updatePeriodMillis = 0`. A refresh is one
  `GET <baseUrl>/health` (path prefix preserved) fired by the refresh control tap, by system
  `onUpdate` (placement, resize, launcher restart), and re-rendering from the stored snapshot
  when the app pushes a change. Success (2xx with `status`) stores `healthy`/`unhealthy`,
  `version` and the time; timeout (10 s named constant), transport error, non-2xx or malformed
  JSON stores `offline` and the time. No retries, no backoff, single-flight per widget.
  Rationale L-007: the issue names `updatePeriodMillis` as coarse and battery-priced and says
  prefer tap-to-refresh; a 30-minute wakeup would still usually show stale data.
- **D4 — Widget layout and tokens.** Small widget (target 2x2 cells, `minWidth`/`minHeight`
  110 dp): mascot 40 dp (`CortexSize.mascotInline`), status line (`CortexType.label`, 13 sp),
  secondary line (`CortexType.caption`, 12 sp), 48 dp refresh target
  (`CortexSize.touchTarget`). Values mirror `CortexColors.dark` / spacing / radii in
  `res/values/cortex_widget_tokens.xml`: canvas `#12100F`, surface `#1B1817`, outline
  `#3A3230`, textPrimary `#F5EFEA`, textSecondary `#C4B7B0`, textMuted `#9A8E86`, accent
  `#E0867B`, success `#6DC79A`, danger `#EC7A72`, radius 16 dp (`CortexRadius.lg`), horizontal
  padding 8 dp (`CortexSpace.sm`) at the 110 dp minimum and 12 dp (`CortexSpace.md`) when the
  widget is wider, vertical padding 12 dp (`CortexSpace.md`); the status text sits full width
  below the mascot row. Dark is used because it is the app's default and the theme choice is
  process-only (not persisted); a light widget theme is out of scope. Mascot pose and ring
  colour follow `MascotState`: `idle`/`acting` use the resting pose, `thinking`/`error` the
  thinking pose; ring colours outline/accent/success/danger. Status colours map healthy to
  success, unhealthy/offline to danger, and `Not paired` / `Not checked` / `Checking…` to muted.
  Two widget PNG copies derived from the app assets ship under `res/drawable-nodpi/` at 256 px
  on the long edge. Status text:
  `Not paired` (no base URL), `Not checked` (paired, no answer), `healthy` / `unhealthy` with
  secondary `v<version> · HH:mm`, `offline` with secondary `HH:mm` of the attempt. A resource
  test pins token parity (prior art: `consent_options_test.dart` reads Python source).
- **D5 — Two widget targets.** The body opens the app with the plain launcher intent (no forced
  tab switch), so an open conversation is not yanked away; the refresh control sends an
  explicit, package-scoped, immutable broadcast to the provider and refreshes in place without
  opening the app. Rationale L-007: this satisfies both "tapping opens the app" and "refreshed
  when tapped" without making one gesture do two conflicting things.
- **D6 — Static shortcuts.** `res/xml/shortcuts.xml` declares exactly three shortcuts:
  `new_chat` ("New chat") → `cortex://tab/chat`, `goals` ("Goals") → `cortex://tab/goals`,
  `status` ("Status") → `cortex://tab/status`. Each intent is explicit to `MainActivity` with
  `android.intent.action.VIEW` and the data URI; Android allows at most four static shortcuts.
  The manifest adds the `android.app.shortcuts` meta-data to the launcher activity. Labels live
  in string resources; icons reuse `@mipmap/ic_launcher` (no new image assets; a dedicated icon
  set is a phase-2 mockup choice if wanted). "New chat" selects the Chat tab only: it does not
  create a session or discard the open conversation, because shortcuts are navigation and a
  cold-start Chat is already empty. Rationale L-007: no session mutation or race with a
  streaming turn from the launcher.
- **D7 — Launch routing (`cortex/launch`).** `MainActivity` reads the tab from the launch
  intent (`chat` | `goals` | `status`) and exposes it over a `cortex/launch` MethodChannel: cold
  start via `getInitialTab` (consumed once), warm `onNewIntent` (the activity is already
  `singleTop`) via `openTab(tab)` invoked into Dart. Dart maps ids to `HomeTab` in `tabs.dart`
  through an injectable launch source (same pattern as `Haptics` / `cortex/haptics`), selects
  `tabProvider`, ignores unknown/missing ids, and holds a pending tab across an unpaired start
  until the shell appears after pairing. `HomeShell` renders `tabProvider`; no constructor
  plumbing. Rationale L-007: reuses the existing channel seam and covers cold, warm and
  first-run pairing.
- **D8 — Snapshot contract (`cortex/widget`).** Dart → native methods: `setPairing({baseUrl})`
  (null on unpair), `setMascotState({state})`, `setHealth({status, version, at})`; native
  persists them in `cortex_widget` prefs and re-renders. A publisher wired at the app root
  listens to `pairingProvider`, `presenceState(chatProvider)` and `healthProvider` (error →
  `offline`) and pushes the relevant method on each change and on startup. Separate keys mean
  a mascot change during a turn cannot clobber a newer health answer and vice versa. Rationale
  L-007: one native owner of the snapshot schema, partial updates, and the channel seam is
  fakeable in tests.
- **D9 — Provider lifecycle.** Manifest `<receiver>` for `CortexWidgetProvider` with the
  `ACTION_APPWIDGET_UPDATE` filter and `android.appwidget.provider` meta-data pointing to
  `res/xml/cortex_widget_info.xml` (`updatePeriodMillis=0`, `initialLayout`, 110 dp minimums,
  description). The refresh broadcast is explicit and app-internal with an immutable
  PendingIntent. The provider uses `goAsync()` plus a single-thread executor for the one HTTP
  call and always calls `finish()`; with no base URL it renders `Not paired` and makes no call.
- **D10 — Scope guard.** No server endpoint, schema or wire change; `/health` is consumed as
  shipped. The snapshot caches presence/health only, never sessions, goals or messages.

## System Architecture

Classification: client-only feature (Dart client + native Android widget) consuming the existing
unauthenticated `GET /health`; it adds no `cortex.*` server module, no database table, no
migration and no endpoint. Modular-monolith branch: **FEATURE** on the mobile client's existing
layered layout (`design`, `src/api`, `src/platform`, `src/state`, `src/storage`, `src/ui`), whose
only existing fitness contract is `mobile/test/design_system_test.dart`; this phase declares the
module map and the Dart fitness contracts below (the Python `pyproject.toml` import-linter
contracts and `guards/` are untouched).

### Module map

The areas below are the source of the model's area boundaries in `## Model`.

| Module / area | Bounded context / role | Published interface | Owns stored data | Depends on |
|---|---|---|---|---|
| `design` (`mobile/lib/design/`) | Shared presentation kernel: colours, type, spacing, radii, motion, mascot states, components | `CortexColors`, `CortexSpace`, `CortexRadius`, `CortexSize`, `CortexType`, `CortexMotion`, `Mascot`, `MascotState` | — | — (Flutter only) |
| `src/api` (`mobile/lib/src/api/`) | Cortex REST/SSE consumer contract | `CortexApi`, `HttpCortexApi`, `Health`, `Session`, `Goal`, `SseParser`, `TurnEvent` | — | — (`http` only) |
| `src/storage` (`mobile/lib/src/storage/`) | Device pairing | `PairingStore`, `DevicePairingStore`, `Pairing` | `FlutterSharedPreferences` key `cortex.base_url` (plain); `FlutterSecureStorage` key `cortex.token` (keystore) | — (storage plugins only) |
| `src/platform` (`mobile/lib/src/platform/`) | Native platform seams; the only Dart code allowed to hold a `MethodChannel` | `Haptics`, `HapticsPlatform`, `LaunchSource`, `SystemLaunchSource`, `WidgetBridge`, `SystemWidgetBridge`, `WidgetHealth`, `WidgetHealthStatus` | — (delegates to native; no local storage) | `design` (new edge: `MascotState`), Android native widget (`cortex/launch`, `cortex/widget` contracts) |
| `src/state` (`mobile/lib/src/state/`) | Application state and coordinators | Riverpod providers, `HomeTab` + shortcut-id mapping (`tabs.dart`), `presenceState` (moved from `ui/presence_mascot.dart`), `LaunchController`, `WidgetPresenceController`, `HistoryCache` and its `cortex.cache.*` read model (#251) | in-memory providers; the device history cache keys (`cortex.cache.*`, owned by `history_cache.dart`) | `api`, `platform`, `storage`, `design` (new edge: `MascotState`) |
| `src/ui` (`mobile/lib/src/ui/`) | Screens and presentation | `HomeShell`, `ChatScreen`, `StatusScreen`, `PresenceMascot`, … | — | `design`, `api`, `platform`, `state`, `storage` (no new edge) |
| `app.dart`, `main.dart` | Composition root and bootstrap | `CortexApp`, `main()` | — | `design`, `state`, `storage`, `ui` |
| Android native widget (`mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/`) | Launcher intents + App Widget adapter: `MainActivity` (channel host, launch intent), `LaunchIntents` (URI → tab id), `WidgetChannel` (`cortex/widget` handler), `WidgetSnapshot` (prefs model/store), `CortexWidgetProvider` (receiver, RemoteViews, refresh trigger), `WidgetHealthClient` (single `GET /health` + JSON parse) | Android intents `cortex://tab/<id>`; `cortex/launch` and `cortex/widget` MethodChannels; `ACTION_APPWIDGET_UPDATE` / explicit `ACTION_REFRESH` receiver; owns `res/xml/shortcuts.xml`, `res/xml/cortex_widget_info.xml`, `res/layout/cortex_widget.xml`, token XML, widget PNGs, manifest entries | `cortex_widget` SharedPreferences file (exclusive: base URL, mascot state, app/widget health records) | platform APIs (`RemoteViews`, `HttpURLConnection`, `org.json`, `SharedPreferences`), external `GET /health`; no Dart internals, no `FlutterSecureStorage`, no `FlutterSharedPreferences` |
| `Cortex API` (`src/cortex/api/`) | Server API, existing and read-only for this feature | `GET /health` → `HealthResponse` (`status`, `version` read by the widget; `components`, `timestamp` ignored) | server Postgres (unchanged) | — (unchanged) |

```mermaid
flowchart TB
  main[main.dart] --> app[app.dart]
  main --> state[src/state]
  main --> storage[src/storage]
  app --> ui[src/ui]
  app --> state
  app --> design[design]
  ui --> state
  ui --> api[src/api]
  ui --> platform[src/platform]
  ui --> storage
  ui --> design
  state --> api
  state --> platform
  state --> storage
  state --> design
  platform --> design
  platform --> native[Android native widget]
  native --> cortex[GET /health · Cortex API]
```

`presenceState` moves from `lib/src/ui/presence_mascot.dart` to
`lib/src/state/presence.dart` so both the UI mascot and the widget publisher read one mapping and
no `state → ui` edge is created; its two imports (`presence_mascot.dart`, `test/mascot_test.dart`)
are updated with no behaviour change.

### Endpoint contracts

No endpoint is added or changed. The widget is a new consumer of the existing route:

```text
GET {baseUrl}/health            (existing; baseUrl kept without trailing slash, path prefix preserved)
  Auth: none — health_router is mounted before the protected routes and has no get_api_key
        dependency; the widget sends no Authorization header and no token.
  Request: no body.
  Response 200 application/json (HealthResponse):
    { "status": "healthy" | "unhealthy",
      "components": { ... },      // ignored by the widget
      "version": string,          // shown as v<version>
      "timestamp": ISO-8601 }     // ignored; the widget uses its own checked_at clock
  Widget error mapping:
    non-2xx / timeout (10 s connect and read) / transport error / unparsable JSON
      -> offline (never retried, never a stale healthy)
```

### Channel contracts

```text
cortex/launch   (Dart <-> native; MainActivity + SystemLaunchSource)
  Dart -> native  initialTab() -> String?   // one of "chat" | "goals" | "status" | null;
                                            // consumed once per activity instance
  native -> Dart  openTab(tab: String)      // invoked from onNewIntent (singleTop);
                                            // unknown ids are ignored by Dart
  Errors: MissingPluginException / PlatformException -> seam returns null / drops the callback
          (the app still opens on the default Chat tab)

cortex/widget   (Dart -> native, fire-and-forget; WidgetChannel + SystemWidgetBridge)
  setPairing({ "baseUrl": String? })        // null = unpair -> clearServerState()
  setMascotState({ "state": String })       // "idle" | "thinking" | "acting" | "error"
  setHealth({ "status": String,             // "healthy" | "unhealthy" | "offline"
              "version": String?,           // null unless a 2xx answer carried one
              "at": int })                  // epoch milliseconds of the app result
  Returns: void. Native rejects an unknown method with notImplemented and an invalid
  state/status value with PlatformException, leaving the stored snapshot unchanged; the Dart
  seam catches PlatformException/MissingPluginException so the app never crashes.

cortex/haptics  (existing, unchanged): isHapticsEnabled() -> bool
```

### Data model

No server data model changes. One new device store, owned exclusively by the native widget
module, plus the existing Dart pairing stores (unchanged):

```text
Android SharedPreferences file: cortex_widget (MODE_PRIVATE; owned by WidgetSnapshot)
  key                       type      writer (single owning operation)   absent/default
  base_url                  String?   WidgetChannel.setPairing           absent = unpaired
  mascot_state              String    WidgetChannel.setMascotState       absent = "idle"
  app_health_status         String?   WidgetChannel.setHealth            absent = no record
  app_health_version        String?   WidgetChannel.setHealth            null unless 2xx
  app_health_checked_at     Long?     WidgetChannel.setHealth            epoch ms
  widget_health_status      String?   WidgetHealthClient refresh         absent = no record
  widget_health_version     String?   WidgetHealthClient refresh         null unless 2xx
  widget_health_checked_at  Long?     WidgetHealthClient refresh         epoch ms
```

Rules of the store (`WidgetSnapshot`, the only code that touches `cortex_widget`):

- Two health records in disjoint namespaces (`app_health_*` from the Dart `setHealth` call,
  `widget_health_*` from the native refresh). Each record is written as one whole
  `{status, version?, checked_at}` in a single `SharedPreferences.edit().commit()`; a mascot or
  pairing write never rewrites a health record (L-013).
- `effectiveHealth()` returns the whole record with the greater `checked_at` (exact tie → the
  widget refresh record wins); it never mixes fields from the two records.
- `setPairing(null)` calls `clearServerState()`: in one commit it removes `base_url` and both
  health records; `mascot_state` stays. Pairing stores remain Dart-owned and untouched.
- All `WidgetSnapshot` methods (reads included) synchronize on one shared companion lock, so
  the refresh worker's `setWidgetHealth` and an unpair `clearServerState` serialize across
  instances. While holding that lock, `setWidgetHealth` writes nothing when `base_url` is
  absent or empty, so an in-flight refresh cannot leave a `widget_health_*` key after unpair.
- The Dart value type `WidgetHealth` carries `status` (`WidgetHealthStatus`: `healthy`,
  `unhealthy`, `offline`), `version?`, `at`; `WidgetBridge` only ever receives the base URL,
  `MascotState` and `WidgetHealth` — never `Pairing` and never the token.
- The widget never reads `FlutterSharedPreferences` or `FlutterSecureStorage`; the token stays
  in the keystore under `cortex.token`.

### System invariants

| ID | Law | Negation → test | Verified in |
|---|---|---|---|
| N-1 | Each module in the map is one area with one bounded context; the Dart areas under `mobile/lib/` match the map exactly (no undeclared top-level area). | a new area directory appears under `mobile/lib/`, or a map row has no directory | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n1_module_map_matches_lib_layout` |
| N-2 | Mobile modules depend only on the published interfaces of the areas declared in the map; native seams (`Haptics`, `LaunchSource`, `WidgetBridge`) are the only way to the platform. | an import outside the allowed area edges, or a `MethodChannel` outside `lib/src/platform/` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n2_only_allowed_area_edges` |
| N-3 | Each stored datum has one owning module: `src/storage` owns the pairing stores, `src/state/history_cache.dart` owns the `cortex.cache.*` history read model, the native widget module alone reads and writes `cortex_widget`, and no other module touches those stores. | a file outside the owner references `cortex_widget`, `FlutterSecureStorage`, `cortex.base_url`, or `cortex.token`, or touches device storage outside `pairing_store.dart`, `history_cache.dart` or `main.dart` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n3_cortex_widget_owned_by_native_widget` |
| N-4 | The mobile area dependency graph is a DAG with every edge declared in the module map. | any import cycle between areas, or an undeclared edge | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n4_acyclic_area_dependencies` |
| N-5 | Cross-module interaction is call-for-answer over explicit contracts (`cortex/launch` request/response, `cortex/widget` writes, `openTab` activity callback, launcher Intents); no hidden state event and no cross-module transaction exists. | Dart writes native prefs directly, native reads Dart stores, or a second module writes widget state | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n5_cross_module_channels_only` |
| N-6 | The shared kernel `lib/design/` imports no module (Flutter only); no domain logic lives in it beyond presentation vocabulary. | `lib/design/**` imports `src/**`, `app.dart` or `main.dart` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n6_design_imports_no_module` |
| N-7 | Feature behaviour is tested through the published seams: launch/widget tests inject fake `LaunchSource`, `WidgetBridge`, `PairingStore`, `CortexApi`; no feature test constructs a real `MethodChannel`. | a feature test constructs `SystemLaunchSource`, `SystemWidgetBridge` or a `MethodChannel` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n7_feature_tests_inject_platform_seams` |
| N-8 | Security — the pairing token never leaves keystore-backed storage for the widget surface: no token key or value in `cortex_widget` prefs, `cortex/widget` payloads, widget resources or Kotlin widget code; the widget sends no `Authorization` header. | a payload carries a token field/value, or Kotlin references `FlutterSecureStorage`, `cortex.token` or `Authorization` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n8_no_token_in_widget_snapshot` |
| N-9 | Snapshot ownership — `app_health_*` and `widget_health_*` are disjoint key namespaces, each written as one whole record; a mascot or pairing write never rewrites a health record. | a key prefix is written by both paths, or a health write spans records | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n9_snapshot_keys_are_disjoint_by_writer` |
| N-10 | Display health is one whole latest record: the rendered `healthy` / `unhealthy` / `offline` status, version and time come from the record with the greater `checked_at` (tie → widget refresh wins); no field mixing; no record → `Not checked`. | the renderer mixes fields from two records, or shows an older record over a newer one | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n10_effective_health_is_latest_whole_record` |
| N-11 | Pairing gates the widget: with no `base_url` it renders `Not paired`, hides the refresh control and makes no request; unpair clears `base_url` and both health records in one commit while keeping `mascot_state`. | an unpaired widget issues `GET /health`, shows a health value, or leaves a health key after unpair | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n11_pairing_gates_the_widget` |
| N-12 | Refresh is bounded and idempotent: one `GET <baseUrl>/health` per trigger (10 s connect/read timeout, no retry/backoff), single-flight (overlapping trigger ignored), no periodic wakeup (`updatePeriodMillis = 0`), path prefix preserved, no `Authorization`; any failure stores `offline` with the attempt time and never a stale value. | a retry or second request per trigger, overlapping requests, a timed poll, or a failure leaves the previous status | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n12_widget_refresh_is_bounded_single_flight_and_unauthenticated` |
| N-13 | Only the existing unauthenticated `GET /health` is consumed; no server route, schema or migration changes; the widget reads only `status` and `version` from `HealthResponse`. | the widget calls another path or sends auth, or `src/cortex/api` gains a route or field for the widget | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n13_health_route_is_unauthenticated` |
| N-14 | Widget rendering is total over its states: every visible state (`Not paired`, `Not checked`, `Checking…`, `healthy`, `unhealthy`, `offline`) has a resource label and a token colour; `Checking…` appears while a refresh is in flight and resolves to a result; the 48 dp target and ellipsis rule never change state. | a state has no label/colour, a refresh leaves `Checking…` forever, or text wraps/pushes the layout | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n14_every_widget_state_has_label_and_colour` |
| N-15 | Widget visuals mirror the app design tokens: XML colour, spacing, radius and type values equal `CortexColors.dark` / `CortexSpace` / `CortexRadius` / `CortexType`; mascot pose and ring mapping equals `MascotState`. | any XML token differs from `tokens.dart`, or a mascot state maps to another pose/ring | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n15_widget_tokens_match_dart_tokens` |
| N-16 | Shortcut mapping is total and side-effect-free: the three declared shortcuts (`new_chat`, `goals`, `status`) map to `chat` / `goals` / `status`; unknown or missing ids leave the tab unchanged; `New chat` never creates a session or clears the conversation. | a shortcut id or URI is missing or maps to another tab, an unknown id switches tabs, or the shortcut calls `POST /sessions` / `clear()` | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n16_launch_routes_every_shortcut_to_its_tab` |
| N-17 | Launch routing covers cold, warm and unpaired starts: `initialTab` is answered and consumed once, warm `onNewIntent` calls `openTab`, and an unpaired start holds the pending tab and applies it once after pairing. | initial tab applied twice, warm intent ignored, or pending tab lost or duplicated after pairing | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n17_unpaired_launch_waits_then_lands_on_requested_tab` |
| N-18 | The widget snapshot mirrors the app: every change of pairing base URL, `presenceState(chatProvider)` and `healthProvider` result is pushed to `cortex/widget` (`setPairing`, `setMascotState`, `setHealth`); startup publishes current values. | a provider change leaves the pushed snapshot stale, or startup/pairing save misses a call | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n18_publisher_syncs_pairing_mascot_and_health` |
| N-19 | Widget resources respect the touch, asset and declaration rules: both widget PNG copies exist with PNG signature and 256 px long edge, the refresh target is 48 dp, `shortcuts.xml` declares exactly the three entries, and the manifest carries the shortcuts meta-data and widget receiver. | missing or wrong PNG, target below 48 dp, or missing resource declaration | `tests/unit/test_mobile_home_widget_contract.py::test_invariant_n19_widget_assets_and_touch_target` |

### Architecture notes

- **No server module, contract or migration.** The Python module map and its `pyproject.toml`
  import-linter fitness contracts are unchanged; `src/cortex/api/routes/health.py` and
  `schemas.py` are only read. No new dependency is added (`pubspec.yaml` and
  `android/app/build.gradle.kts` unchanged).
- **Mobile fitness function.** The new declarations are pinned by plain Dart source-scan tests
  (same technique as `design_system_test.dart` / `consent_options_test.dart`), run by the
  existing `flutter test` CI job: `mobile/test/architecture_boundaries_test.dart` checks the
  module map, allowed edges, acyclicity, the thin shared kernel, channels only in `src/platform`,
  and that feature tests inject fakes; `widget_boundary_test.dart` and
  `widget_resources_test.dart` pin the Kotlin boundary and the XML/resources. The implement-loop
  writes these guards first and proves each new fitness contract red with a control violation in
  a scratch change (then discards it) before landing the real code.
- **Two health records, not one shared key (L-013).** Dart's `healthProvider` push and the
  native widget's own `/health` fetch would otherwise write the same keys and race; they write
  disjoint `app_health_*` and `widget_health_*` records and the renderer picks the newer whole
  record by `checked_at`. This refines the key layout of D8 without changing the `setHealth`
  method signature or the phase-1 UI contract.
- **Presence mapping moves down one layer.** `presenceState` leaves the UI file for
  `lib/src/state/presence.dart` so the publisher and `PresenceMascot` share the same function and
  the dependency graph stays downward (`ui → state`, no `state → ui`). Only the import in
  `presence_mascot.dart` and `mascot_test.dart` changes.
- **Concurrency and lifecycle.** `cortex/launch` and `cortex/widget` handlers run on the Android
  main thread; `WidgetSnapshot` serializes its commits with a single shared companion lock and
  one `edit().commit()` per operation; `CortexWidgetProvider` performs refresh on a
  `goAsync()` background worker with a single-flight flag, a 10 s connect/read timeout and
  `finish()` in a `finally`, never retrying. App-side pushes update RemoteViews directly through
  `CortexWidgetProvider.updateAll(context)`; the explicit, package-scoped, immutable
  `PendingIntent` refresh broadcast is only for the widget's refresh control.
- **Base URL handling.** The widget uses the normalized base URL published by the pairing store
  (scheme present, no trailing slash, path prefix preserved) and appends `/health`, matching
  `HttpCortexApi._uri` so a server under a path prefix works from both surfaces.
- **Launch intents.** Static shortcuts and the widget body use explicit intents to
  `MainActivity` (`cortex://tab/<id>` for shortcuts, plain launcher intent for the widget body);
  there is no exported deep-link scheme for other apps. `MainActivity` stays `singleTop`; a warm
  `onNewIntent` invokes `openTab` on Dart, a cold start answers `initialTab` once.
- **No ADR / no CONTEXT.md change.** The architecture stays inside ADR-0032 (consume the API,
  one design system, injected seams) and this spec; widget snapshot and health records are
  feature contracts, not new domain glossary terms.

## Tickets

- #263 — Launcher shortcuts to tabs and the mobile module fitness guard. Blocked by: none. Static shortcuts (`New chat`, `Goals`, `Status`) with manifest meta-data, `MainActivity`/`LaunchIntents` and the `cortex/launch` channel, Dart `LaunchSource`/`LaunchController`/`tabs.dart` mapping with the unpaired pending tab, and the Dart architecture-boundary guard; pins L1, L2, L4, L6, L7, D9, D10.
- #264 — Home widget presence mirror and render states. Blocked by: #263. Native `WidgetSnapshot`/`WidgetChannel`/`CortexWidgetProvider`, the `cortex_widget` store and token-free render states (`Not paired`, `Not checked`, `healthy`, `unhealthy`, `offline`), token/mascot/PNG resources, Dart `WidgetBridge`/`WidgetPresenceController` publisher, and the `presenceState` move to `state/`; no refresh control or widget network call yet; pins L3, L5, D1, D8, D11.
- #265 — Widget tap-to-refresh health, loading and offline states. Blocked by: #264. The 48 dp refresh control broadcast, `WidgetHealthClient` single unauthenticated `GET /health` (10 s timeout, single-flight, no retries, `updatePeriodMillis = 0`), the `widget_health_*` record and `effectiveHealth` newest whole record, the `Checking…` state, unpair clearing, and the widget resource/boundary guards; pins D2, D3, D4, D5, D6, D7, D12.

Dependency order is linear (`#263` → `#264` → `#265`): the widget slices share `MainActivity` and the manifest with the shortcuts slice, and the issue asks for shortcuts first. All three are published as sub-issues of #250 with native blocking edges and the `ready-for-agent` label.

## Traceability

The acceptance criteria of tickets #263-#265 are pinned at the Dart app seams by the mobile suite
(`mobile/test/widget_controller_test.dart`, `widget_boundary_test.dart`,
`widget_resources_test.dart`, `architecture_boundaries_test.dart`), which the `mobile` CI job runs
with `flutter test`. The Python contract test `tests/unit/test_mobile_home_widget_contract.py`
reads this table and checks that every Dart test named in the third column exists, reads the
Android/Kotlin/Dart source for the static contracts (shortcuts, manifest, widget resources,
channel payloads, store ownership, refresh bounds), and verifies every system invariant N-1..N-19.
No server route, table or fixture changed.

The NFR ids N-1..N-7 correspond in order to the module laws L1-L7 named in the ticket, and
N-8..N-19 to D1-D12.

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-1]`, `tests/unit/test_mobile_home_widget_contract.py::test_shortcuts_declare_three_tabs_with_explicit_intents` | `mobile/test/widget_controller_test.dart` — "launch_routes_every_shortcut_to_its_tab"; `mobile/test/widget_controller_test.dart` — "unknown_and_missing_ids_leave_the_tab_unchanged"; `mobile/test/widget_controller_test.dart` — "warm_open_tab_switches_tab_in_place"; `mobile/test/widget_resources_test.dart` — "shortcuts.xml declares exactly the three shortcut ids"; `mobile/test/widget_resources_test.dart` — "each shortcut is an explicit VIEW intent to MainActivity for its tab" | — |
| AC-2 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-2]`, `tests/unit/test_mobile_home_widget_contract.py::test_new_chat_is_navigation_only` | `mobile/test/widget_controller_test.dart` — "new_chat_never_creates_a_session_or_clears_the_conversation" | — |
| AC-3 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-3]`, `tests/unit/test_mobile_home_widget_contract.py::test_unpaired_start_holds_pending_tab` | `mobile/test/widget_controller_test.dart` — "unpaired_launch_waits_then_lands_on_requested_tab"; `mobile/test/widget_controller_test.dart` — "unpaired_cold_shortcut_waits_then_lands_on_requested_tab" | — |
| AC-4 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-4]`, `tests/unit/test_mobile_home_widget_contract.py::test_mobile_checks_and_no_new_dependency` | `mobile/test/widget_resources_test.dart` — "shortcuts.xml declares exactly the three shortcut ids"; `mobile/test/widget_resources_test.dart` — "each shortcut label is a string resource with the launcher copy" | — |
| AC-5 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-5]`, `tests/unit/test_mobile_home_widget_contract.py::test_module_guard_and_control_scanner` | `mobile/test/architecture_boundaries_test.dart` — "module_map_matches_lib_layout"; `mobile/test/architecture_boundaries_test.dart` — "only_allowed_area_edges"; `mobile/test/architecture_boundaries_test.dart` — "no_cyclic_area_imports"; `mobile/test/architecture_boundaries_test.dart` — "design_imports_no_module"; `mobile/test/architecture_boundaries_test.dart` — "feature_tests_inject_platform_seams"; `mobile/test/architecture_boundaries_test.dart` — "the scanner can fail" | — |
| AC-6 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-6]`, `tests/unit/test_mobile_home_widget_contract.py::test_ticket_263_invariants_are_pinned` | — | N-1, N-2, N-4, N-6, N-7, N-16, N-17 |
| AC-7 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-7]`, `tests/unit/test_mobile_home_widget_contract.py::test_widget_render_states_cover_presence_and_health` | `mobile/test/widget_controller_test.dart` — "publisher_syncs_pairing_mascot_and_health"; `mobile/test/widget_resources_test.dart` — "widget_strings_and_layout_cover_the_presence_states"; `mobile/test/widget_resources_test.dart` — "widget_tokens_match_dart_tokens"; `mobile/test/widget_resources_test.dart` — "widget_mascot_pose_and_ring_follow_mascot_state" | — |
| AC-8 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-8]`, `tests/unit/test_mobile_home_widget_contract.py::test_widget_body_tap_opens_app_without_forcing_a_tab` | `mobile/test/widget_resources_test.dart` — "widget_receiver_and_provider_info_match_contract" | — |
| AC-9 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-9]`, `tests/unit/test_mobile_home_widget_contract.py::test_no_token_reaches_widget_and_unpair_clears` | `mobile/test/widget_controller_test.dart` — "unpair_clears_widget_server_state_without_token"; `mobile/test/widget_boundary_test.dart` — "no_token_in_widget_snapshot"; `mobile/test/widget_boundary_test.dart` — "cortex_widget_owned_by_native_widget" | — |
| AC-10 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-10]`, `tests/unit/test_mobile_home_widget_contract.py::test_guard_tests_and_no_new_dependency` | `mobile/test/widget_boundary_test.dart` — "snapshot_app_health_keys_are_one_whole_record"; `mobile/test/widget_resources_test.dart` — "widget_assets_are_256px_png_copies" | — |
| AC-11 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-11]`, `tests/unit/test_mobile_home_widget_contract.py::test_ticket_264_invariants_are_pinned` | — | N-3, N-5, N-8, N-15, N-18 |
| AC-12 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-12]`, `tests/unit/test_mobile_home_widget_contract.py::test_refresh_is_one_unauthenticated_get_with_timeout_and_single_flight` | `mobile/test/widget_boundary_test.dart` — "widget_refresh_is_bounded_single_flight_and_unauthenticated" | — |
| AC-13 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-13]`, `tests/unit/test_mobile_home_widget_contract.py::test_health_render_and_record_selection` | `mobile/test/widget_boundary_test.dart` — "effective_health_is_latest_whole_record"; `mobile/test/widget_controller_test.dart` — "publisher_keeps_previous_health_while_loading_and_reports_offline_on_error" | — |
| AC-14 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-14]`, `tests/unit/test_mobile_home_widget_contract.py::test_no_periodic_poll_and_unpair_hides_refresh` | `mobile/test/widget_resources_test.dart` — "widget_declares_no_periodic_update"; `mobile/test/widget_resources_test.dart` — "widget_assets_and_touch_target"; `mobile/test/widget_controller_test.dart` — "unpaired_start_publishes_no_health_record" | — |
| AC-15 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-15]`, `tests/unit/test_mobile_home_widget_contract.py::test_widget_resources_declare_shortcuts_receiver_target_and_token_parity` | `mobile/test/widget_resources_test.dart` — "shortcuts.xml declares exactly the three shortcut ids"; `mobile/test/widget_resources_test.dart` — "the manifest attaches the shortcuts meta-data to MainActivity"; `mobile/test/widget_resources_test.dart` — "widget_receiver_and_provider_info_match_contract"; `mobile/test/widget_resources_test.dart` — "widget_assets_and_touch_target"; `mobile/test/widget_resources_test.dart` — "widget_tokens_match_dart_tokens" | — |
| AC-16 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-16]`, `tests/unit/test_mobile_home_widget_contract.py::test_ticket_265_invariants_are_pinned` | — | N-9, N-10, N-11, N-12, N-13, N-14, N-19 |
| AC-17 | `tests/unit/test_mobile_home_widget_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-17]`, `tests/unit/test_mobile_home_widget_contract.py::test_demo_covers_every_acceptance_criterion_and_offline_refresh` | `mobile/test/widget_boundary_test.dart` — "health_route_is_unauthenticated"; `mobile/test/widget_boundary_test.dart` — "widget_refresh_is_bounded_single_flight_and_unauthenticated"; `mobile/test/widget_resources_test.dart` — "widget_declares_no_periodic_update" | — |

## Testing decisions

- **Dart seams tested in widget/unit tests with fakes** (prior art: `Haptics` and its
  `FakeHapticsPlatform` in `test/support/fakes.dart`; `test/chat_turn_test.dart`): launch
  routing for cold start, `onNewIntent`, unknown id, unpaired pending tab, and consumption once;
  snapshot publisher emits pairing/mascot/health changes and clears on unpair; the payload has
  no token field and never carries the pairing token's value; `presenceState` stays the sole
  source of the mascot state.
- **Resource/source guard test** (prior art: `test/consent_options_test.dart` reads Python
  source; `test/design_system_test.dart` scans sources): `shortcuts.xml` declares exactly the
  three ids, labels and `cortex://tab/...` targets; manifest declares the shortcuts meta-data
  and the widget receiver; `cortex_widget_info.xml` has `updatePeriodMillis="0"`; the widget
  token XML equals the literals in `tokens.dart`; both widget PNGs exist with PNG signature and
  256 px long edge; widget Kotlin sources contain no `FlutterSecureStorage`, no token key and
  no `Authorization` header, and read `cortex_widget` prefs.
- **Native provider boundary.** CI runs `flutter analyze`, `flutter test` and
  `flutter build apk --release` (no instrumented tests); the Kotlin provider is covered by the
  compile step, the source guard above, and the demo run. Tests must assert external behavior
  (the emitted channel calls, the rendered tab, the resource declarations), not private widget
  structure.

## Out of scope

- iOS.
- Animated or breathing mascot inside the widget (RemoteViews renders a static pose and ring).
- Periodic background refresh / WorkManager, and any polling loop for the widget.
- A light-theme widget, widget configuration activity, resizable layouts beyond the small
  default, dynamic shortcuts or recents.
- Deep links from other apps or the browser (`cortex://` is used only by the app's own
  shortcuts and MainActivity handles it explicitly).
- Any server change, new endpoint, server-side presence state, or copying the token into
  widget-readable storage.
- Launcher shortcut icons beyond reusing the app icon.

## Further notes

- Two premises from the ticket did not survive measurement and changed the design: the shell
  entry point does not yet take an initial tab (P2 → D7 adds `cortex/launch`), and a native
  provider cannot read the stored pairing token, nor needs it because `/health` is
  unauthenticated (P3 + P4 → D2/D3 read only the base URL and never touch the token).
- The widget shows the **last published** mascot state: if the app process dies mid-turn, the
  widget keeps the last state until the next app launch or publish; it is not a live server
  state.
- No ADR: the choice stays inside ADR-0032's rules (consume the API, one design system,
  injected seams) and is reversible within `mobile/`; this spec is its home.
- Demo surface is `lib` per the plan; real widget rendering and launcher long-press behaviour
  cannot be verified in CI (no Android device attached), so the demo records the limits the
  same way `mobile-app.md` did.
## Product review

Decision: **run** — the feature adds home-screen UI (launcher shortcut menu and an App Widget,
with loading/offline/empty states) that has not been shown to the user before.

Mockup: `.scratch/product-review/mobile-home-widget/index.html` — self-contained HTML (inline
CSS, no images, no SVG, no JavaScript); palette from `mobile/lib/design/tokens.dart` dark ramp,
wireframe containers in dashed grey.

The mockup renders the problem card, the success criteria checklist, and wireframe panels for:
launcher long-press with the three shortcuts; shortcut routing (cold, warm, unpaired pending); the
widget at its 110 × 110 dp minimum in `healthy` (idle and thinking mascot), `unhealthy`,
`offline`, `Not paired`, `Not checked`, `Checking…` (loading) and long-content states; home-screen
placement with the 48 dp refresh control and body tap; the 320 dp small viewport; and the mascot
state vocabulary (ring + pose).

Success criteria — every persona in the user stories:

- **Cortex user (paired):** long-pressing the icon offers New chat / Goals / Status; each opens
  its tab cold and warm; New chat only selects Chat (no session mutation, no discarding an open
  conversation); the widget shows mascot pose + ring for idle/thinking/acting/error and the last
  `/health` answer (`healthy`/`unhealthy` + version + time) or `offline`; the refresh control
  runs one `GET /health` and updates in place; the body tap opens the app; no timed polling;
  unpair clears to `Not paired` and stops requests.
- **First-run / unpaired Cortex user:** a shortcut opens Pairing and still lands on the requested
  tab after pairing; an unknown/missing tab id stays on default Chat; an unpaired widget shows
  `Not paired` and a paired never-checked widget shows `Not checked`, neither with a fake value or
  a request.
- **Security-conscious owner:** the token stays keystore-backed; the widget path never reads,
  stores or sends it (only base URL, mascot state and health summary in `cortex_widget` prefs,
  no `Authorization` header); tests pin the payload has no token field/value and Kotlin sources
  reference no secure storage or token key; unpair clears the server-derived fields.
- **Accessibility user:** the widget carries a content description with mascot state and health;
  shortcuts expose labels; tokens keep 4.5:1 contrast; the 48 dp refresh target and text
  ellipsis survive small size and text scale.
- **Maintainer:** resource guard tests pin the shortcut XML, manifest meta-data/widget receiver,
  `updatePeriodMillis="0"`, widget XML token parity, and 256 px PNGs; Dart seam tests cover launch
  routing (cold/warm/unknown/unpaired pending) and snapshot publishing/clearing; no new endpoint
  or dependency; `flutter analyze`, `flutter test`, `flutter build apk --release` stay green.

Edge-case states covered by criteria and mockup:

- **Empty:** `Not paired` (no base URL, refresh hidden, no request) and `Not checked` (paired, no
  answer yet).
- **Loading:** an in-flight refresh renders `Checking…`, keeps the mascot, disables re-entry
  (single-flight), and resolves to a result.
- **Error:** timeout, transport failure, non-2xx or malformed JSON renders `offline` with the last
  attempt time — never a stale `healthy`.
- **Long content:** a long version/build string ellipsizes inside the status column without
  wrapping or displacing the mascot or refresh control.
- **Small viewport:** at 320 dp wide the 110 dp widget fits its 2×2 cells, the 48 dp target does
  not shrink, and the three-row shortcut menu remains usable.

Layout findings from wireframing (refine D4/D5 visuals, no requirement change): at the 110 dp
minimum, mascot row (40 dp mascot + 48 dp refresh target) needs 8 dp horizontal padding
(`CortexSpace.sm`); 12 dp (`CortexSpace.md`) applies when the widget is wider. Status text sits
full width below the mascot row; `Checking…` is the transient loading label; status colours map
healthy → success, unhealthy/offline → danger, Not paired / Not checked / Checking… → muted.

## Delivery

- #263 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/273 · Model: docs/models/mobile-home-widget.md · Mutation: n/a — waived at review level med
- #264 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/273 · Model: docs/models/mobile-home-widget.md · Mutation: n/a — waived at review level med
- #265 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/273 · Model: docs/models/mobile-home-widget.md · Mutation: n/a — waived at review level med

## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" | sha256:339fdc0afc2ac55806fa45962a990882a86328473fcca637404afccf756d6e21 | sig:xchXb/m0N02xujntDYMGagpi5GgimmgrOXmBehUoR4d3A+mbCpa/KGlHiYY+IrvMMmrYXyicz2TD1rct6qmfCQ== |