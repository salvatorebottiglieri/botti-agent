---
feature: mobile-theme-health
area: mobile
entities: [ThemeMode, HealthComponent, HealthHistory]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/255
---

# Model: mobile-theme-health

The phone owner's persisted theme choice and the per-component health history shown under
Status, as built through tickets #266 and #267. Spec:
[`docs/specs/mobile-theme-health.md`](../specs/mobile-theme-health.md); design:
[`docs/design/mobile-theme-health.md`](../design/mobile-theme-health.md); decision:
[ADR-0032](../adr/0032-flutter-mobile-client.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `ThemeMode` | yes — dark default, restored from `cortex.theme_mode` at bootstrap, toggled in Status and written back in the background | required, see [ThemeMode](#thememode) |
| `HealthComponent` | yes — sampled on each successful `/health` answer with `healthy` / `unhealthy` / `unknown` and latency | required, see [HealthComponent](#healthcomponent) |
| `HealthHistory` | no — bounded in-memory sample buffer capped at 12 per component, cleared on a pairing change; it has no state machine of its own | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| Main | external | `mobile/lib/main.dart` | `mobile/lib/main.dart:16` |
| SharedPreferences | external | `mobile/pubspec.yaml` | `mobile/pubspec.yaml:39` |
| ThemeStore | external | `mobile/lib/src/storage/theme_store.dart` | `mobile/lib/src/storage/theme_store.dart:10` |
| ThemeMode | external | `mobile/lib/src/storage/theme_store.dart` | `mobile/lib/src/storage/theme_store.dart:21` |
| ThemeModeController | external | `mobile/lib/src/state/tabs.dart` | `mobile/lib/src/state/tabs.dart:44` |
| CortexApp | external | `mobile/lib/app.dart` | `mobile/lib/app.dart:24` |
| CortexTheme | external | `mobile/lib/design/theme.dart` | `mobile/lib/design/theme.dart:18` |
| StatusScreen | external | `mobile/lib/src/ui/status_screen.dart` | `mobile/lib/src/ui/status_screen.dart:22` |
| ComponentRow | external | `mobile/lib/src/ui/status_screen.dart` | `mobile/lib/src/ui/status_screen.dart:240` |
| trendCaption | external | `mobile/lib/src/ui/format.dart` | `mobile/lib/src/ui/format.dart:11` |
| HealthHistory | external | `mobile/lib/src/state/health_history.dart` | `mobile/lib/src/state/health_history.dart:46` |
| HealthController | external | `mobile/lib/src/state/providers.dart` | `mobile/lib/src/state/providers.dart:142` |
| PairingController | external | `mobile/lib/src/state/providers.dart` | `mobile/lib/src/state/providers.dart:76` |
| HealthComponent | external | `mobile/lib/src/api/models.dart` | `mobile/lib/src/api/models.dart:18` |
| CortexApi | external | `mobile/lib/src/api/cortex_api.dart` | `mobile/lib/src/api/cortex_api.dart:43` |

The rows carry kind `external` on purpose: the vendored model checker reads the **Python** facts
adapter (`guards/model_facts_python.py`), and the Android client is Dart rather than Python. Each
`Code` cell names the real file so `guards/check_model.py --gate` verifies it exists, and
`Source` is the `path:line` of the entry point; `guards/system_map.py` therefore lists this
feature with no server module and one `no-elements` finding, which is the truth — the Flutter
client is not a module of the server's import graph.

## Flow

Theme bootstrap and toggle:

```mermaid
flowchart LR
  SharedPreferences -->|one awaited instance| Main
  Main --> ThemeStore
  Main --> ThemeMode
  ThemeStore --> ThemeMode
  ThemeMode --> ThemeModeController
  ThemeModeController --> CortexApp
  ThemeModeController -->|toggle saves in background| ThemeStore
  CortexApp -->|first frame + overlay| CortexTheme
  StatusScreen -->|Appearance switch| ThemeModeController
  CortexApp --> StatusScreen
```

Health sampling and the Status caption:

```mermaid
flowchart LR
  StatusScreen -->|first build, pull, resume| HealthController
  HealthController --> CortexApi
  CortexApi -->|GET /health| HealthController
  HealthController -->|record on success only| HealthHistory
  HealthHistory -->|one sample per| HealthComponent
  HealthHistory -->|trend from 2+ samples| ComponentRow
  trendCaption --> ComponentRow
  ComponentRow --> StatusScreen
  PairingController -->|save or unpair clears| HealthHistory
```

## Sequence

```mermaid
sequenceDiagram
  participant SP as SharedPreferences
  participant Main
  participant TS as ThemeStore
  participant TM as ThemeMode
  participant TC as ThemeModeController
  participant App as CortexApp
  participant SS as StatusScreen
  participant HC as HealthController
  participant HH as HealthHistory
  participant API as CortexApi
  participant PC as PairingController

  SP-->>Main: one awaited instance
  Main->>TS: DeviceThemeStore(preferences) + pair store
  Main->>Main: setSystemUIOverlayStyle(overlayStyle(stored))
  Main->>App: ProviderScope overrides both stores, runApp
  App->>TC: watch themeModeProvider
  TC->>TS: load() synchronously
  TS->>TM: light when stored light, else dark
  TM-->>App: first frame themeMode + AnnotatedRegion overlay
  SS->>HC: refresh()
  HC->>API: health()
  API-->>HC: Health { components }
  HC->>HH: record(health) on success only
  HH-->>SS: trendFor(component.name) when 2+ samples
  SS->>SS: ComponentRow renders trendCaption(trend)
  PC->>HH: clear() on pairing save or unpair
```

## State machines

### ThemeMode

Dark is the default; only a stored `light` (or an explicit user choice) moves to light, and a
toggle or set writes the chosen value back to `cortex.theme_mode` in the background.

```mermaid
stateDiagram-v2
  %% ThemeMode
  [*] --> Dark : no stored value / unknown / storage unavailable
  [*] --> Light : stored cortex.theme_mode = light
  Dark --> Light : user selects light / toggle
  Light --> Dark : user selects dark / toggle
```

### HealthComponent

One component's observed status moves as `/health` answers arrive; it is sampled per check and
the history caption reports the last buffered transition.

```mermaid
stateDiagram-v2
  %% HealthComponent
  [*] --> unknown : component absent or unparsable
  unknown --> healthy : sample reports healthy
  unknown --> unhealthy : sample reports unhealthy
  healthy --> unhealthy : sample reports unhealthy
  unhealthy --> healthy : sample reports healthy
  healthy --> unknown : sample reports unknown
  unhealthy --> unknown : sample reports unknown
```

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

No semantic delta from the `## Model` of `docs/specs/mobile-theme-health.md`: every lifecycle
entity, flow step and state-machine transition above matches the specified model. The as-built
model expands the design-time elements to the real files under `mobile/lib`, and marks them
`external` for the Python-only facts checker.

## Notes

- **No server part.** The feature adds no route, schema, migration or dependency; `GET /health` is
  consumed as shipped and the health history lives only in process memory, never on disk.
- **Theme storage is device-local.** `cortex.theme_mode` (`light` / `dark`) shares the existing
  `SharedPreferences` instance with `cortex.base_url`, but unpairing removes only the pairing keys
  (`cortex.base_url` and the keystore `cortex.token`), so the chosen appearance survives.
- **First frame and overlay.** `ThemeModeController.build()` reads the store synchronously, and
  `CortexApp` wraps `MaterialApp` in an `AnnotatedRegion` whose `SystemUiOverlayStyle` comes from
  `CortexTheme.overlayStyle(brightness)`; `main.dart` applies the same style before `runApp`.
- **History ownership.** `HealthController.build()` and `refresh()` record only after a successful
  answer; `PairingController.save()` and `unpair()` clear the history so two servers never mix.
  `HealthHistory` caps every component list at `CortexHealthHistory.capacity` (12) and the latency
  threshold is the named `CortexHealthHistory.minLatencyDeltaMs` (0.5 ms).
- **Dart-only checks.** Behaviour is pinned by `mobile/test/theme_persistence_test.dart`,
  `mobile/test/health_history_test.dart` and `mobile/test/theme_health_demo_test.dart`, plus the
  static contract in `tests/unit/test_mobile_theme_health_contract.py`.
