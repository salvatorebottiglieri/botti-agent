---
feature: mobile-theme-health
repo: salvatorebottiglieri/botti-agent
branch: feat-255-mobile-theme-health
tracker: #255
---

# Mobile theme persistence and per-component health history

> Tracker: issue #255. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | status screen history UI and persisted theme choice | — | — |
| 3 · System architecture | skip | small client-only persistence and UI change; no new contract | — | — |
| 4 · Tickets | run | theme persistence, health history, tests | — | — |
| 5 · Program design | run | persistence seam and status view state | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-theme-health.md`, `mobile/lib/`, `mobile/test/` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-theme-health.md, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/lib/ is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Problem Statement

Two small gaps remain in the Android client:

- The light theme chosen from Status lasts only for the process. On every cold start
  `themeModeProvider` resets to dark, so a user who prefers light re-selects it on every launch.
  The first frame is always dark even when the choice was saved earlier.
- Status shows only the last `/health` snapshot. A component that flapped between two refreshes,
  or whose latency has been creeping while it still reports `healthy`, looks identical to a
  component that has been steady all along — the history the phone already saw is thrown away on
  every refresh.

## Solution

Two client-only changes inside `mobile/lib` and `mobile/test`; the server contract, the
`Health`/`HealthComponent` models and the dependency list are unchanged.

### Persisted theme choice

- The theme is stored in shared preferences under `cortex.theme_mode` (`dark` | `light`), the
  same `SharedPreferences` instance and `cortex.*` namespace as the base URL, through its own
  small store seam (`ThemeStore`, device implementation over `SharedPreferences`) injected at
  bootstrap so tests use an in-memory double.
- `main.dart` already awaits `SharedPreferences.getInstance()` before `runApp`; it reads the
  stored value there and the `ThemeModeController` starts from it, so the **first frame is
  already in the stored theme** (no dark flash).
- Choosing light/dark in Status updates the provider immediately and writes the preference in
  the background; the UI never waits on disk.
- Missing key, unknown value, or unavailable storage all resolve to dark, the existing default.
- Unpairing removes the pairing keys (`cortex.base_url`, `cortex.token`) and leaves
  `cortex.theme_mode` untouched: the theme belongs to the phone, not to the paired server.
- The system overlay (status-bar/navigation-bar icon brightness) follows the active theme
  instead of the fixed `Brightness.light` set at launch, so icons stay legible on light.

### Per-component health history

- Every successful `GET /health` answer records one sample per component (`status`,
  `latencyMs`, observation time) into a bounded per-component history: the **last 12 samples**
  (named constant `CortexHealthHistory.capacity` beside the behaviour, not a number in a widget).
  Samples live in memory for the life of the process — no local cache across cold starts, as
  `mobile-app.md` states — and reset when the pairing changes (unpair or a new pair), so
  histories of two servers never mix.
- Recording lives beside the health fetch, not inside the `AsyncValue<Health>`: `refresh()`
  replaces the health state with `loading` before the answer, so history is kept in its own
  state and appended only after a successful answer; a failed request keeps the history and
  shows the existing error card.
- Status (`ComponentRow`) keeps its current dot/name/latency row and adds one muted caption line
  per component when at least two samples exist:
  - **last status change**: latest transition found in the buffer, e.g.
    `last change: unhealthy → healthy, 2 checks ago`, or `stable healthy for 5 checks` when no
    transition is in the buffer;
  - **latency trend**: movement against the previous sample, e.g. `3 ms faster` / `4 ms slower`
    / `unchanged` (delta below a named threshold reads `unchanged`), omitted when either sample
    has no server latency.
- The caption uses only design-system tokens (`context.cortexText.labelSmall`, colours from
  `context.cortex` roles); any new value is added to `mobile/lib/design/tokens.dart`, never as a
  literal in the widget, so `test/design_system_test.dart` keeps passing.

### Decisions taken inside the approved plan

| # | Decision | Rationale |
|---|---|---|
| D1 | Theme gets its own `ThemeStore` seam instead of adding methods to `PairingStore` | `PairingStore.clear()` is unpairing; the theme is device appearance, not pairing state, and must survive unpairing. Keeps the pairing contract untouched and the same `SharedPreferences` instance is shared at bootstrap. |
| D2 | Synchronous read at bootstrap, asynchronous write on change | `main.dart` already awaits `SharedPreferences` before `runApp` (P3), so reading the key there costs no new await and guarantees the first frame is correct; a failed write leaves the in-memory choice for the process. |
| D3 | History is per-process in-memory, capacity 12 | Issue allows memory or storage; `mobile-app.md` explicitly says no local cache of history; 12 checks covers a practical Status session without unbounded growth. |
| D4 | History state separate from `healthProvider`'s `AsyncValue<Health>` | `HealthController.refresh()` emits `AsyncValue.loading()` before the answer (P11); deriving history from the current value would lose it. |
| D5 | History clears on pairing change | Component names and latencies belong to one server; keeping them across unpair/re-pair would show another Cortex's trend. |
| D6 | History caption is textual last-change + latency delta, no chart | Satisfies "or at least the last change" with the smallest surface: no CustomPaint, no new drawing tokens, testable by widget finders. |
| D7 | System overlay style follows the active theme | Persisting light without fixing the hardcoded light-icon style (P10) would leave dark-on-dark status bar icons in light theme. |

## User Stories

1. As the phone owner, I choose light in Status, close the app and reopen it, and the first frame is already light, so my choice is respected without a flash of dark.
2. As the phone owner, I switch back to dark and the next cold start opens in dark.
3. As a first-time user with nothing stored, the app opens in dark.
4. As the phone owner, if device storage is unavailable or the stored value is unrecognised, the app still starts in dark and never crashes.
5. As the phone owner, status-bar and navigation-bar icons stay legible in both the dark and the light theme.
6. As the phone owner, when I unpair the phone my theme choice is preserved, because unpairing removes the server credential and not my appearance preference.
7. As the phone owner watching Status, I see under each component how long its current status has held, so a component that flapped between refreshes is not hidden by one lucky snapshot.
8. As the phone owner, after a component changes status I see the last change (old → new and how many checks ago) under its row.
9. As the phone owner, I see whether latency got faster or slower than the previous check, so creeping latency is visible even while the status stays healthy.
10. As the phone owner, pulling to refresh or returning to the app adds a new sample and updates the trend; a failed check shows the error while keeping the history I already had.
11. As the phone owner, only the last 12 samples per component are kept, so a long session does not grow memory without bound.
12. As the phone owner, after unpairing and pairing a different server, the previous server's component history is gone.
13. As the developer, the feature adds no dependency and no server change, keeps the design-system token rule enforced, and is covered by `flutter analyze`, `flutter test` and the existing widget suite.

## Premises

Measured on 2026-12-28 against `feat-255-mobile-theme-health` (HEAD `4ec6bcc`); every command is
read-only except the two baseline runs.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | `themeModeProvider` is in-memory only: starts dark, no store read | `grep -n "ThemeModeController\|ThemeMode.dark\|toggle" mobile/lib/src/state/tabs.dart` | `24:final NotifierProvider<ThemeModeController, ThemeMode> themeModeProvider =` · `28:class ThemeModeController extends Notifier<ThemeMode> {` · `30:  ThemeMode build() => ThemeMode.dark;` · `33:    state = state == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark;` | Confirmed |
| P2 | No theme preference key exists; the only shared_preferences write is the base URL | `grep -rn "cortex\.theme\|theme_mode\|setString" mobile/lib` | `mobile/lib/src/storage/pairing_store.dart:84:    await prefs.setString(urlKey, pairing.baseUrl);` | Confirmed |
| P3 | `shared_preferences` is already a dependency and the bootstrap already awaits it for the pairing store | `grep -n "shared_preferences" mobile/pubspec.yaml; grep -n "SharedPreferences\|DevicePairingStore\|pairingStoreProvider" mobile/lib/main.dart` | `mobile/pubspec.yaml:39:  shared_preferences: ^2.5.6` · `28:    store = DevicePairingStore(preferences: await SharedPreferences.getInstance());` · `36:      overrides: [pairingStoreProvider.overrideWithValue(store)],` | Confirmed |
| P4 | Status holds a single `Health` snapshot and the app has no health history, sample buffer or trend state | `grep -n "healthProvider\|AsyncNotifierProvider<HealthController" mobile/lib/src/state/providers.dart; grep -rniE "health.?history\|samples\|trend" mobile/lib` | `81:final AsyncNotifierProvider<HealthController, Health> healthProvider =` · `82:    AsyncNotifierProvider<HealthController, Health>(HealthController.new);` · `NO_MATCHES` | Confirmed |
| P5 | `HealthComponent` already carries `status` and `latency_ms`, and `Health` carries `timestamp`; no model change is needed | `grep -n "class HealthComponent\|latencyMs\|latency_ms\|class Health \|timestamp" mobile/lib/src/api/models.dart; head -12` | `18:class HealthComponent {` · `25:      latencyMs: _double(json['latency_ms']),` · `34:  final double? latencyMs;` · `39:class Health {` · `44:    this.timestamp,` · `73:  final DateTime? timestamp;` | Confirmed |
| P6 | `/health` is requested only on Status build, manual refresh/pull and app resume | `grep -rn "healthProvider" mobile/lib` | `providers.dart:81` declaration; `status_screen.dart:25,36,42,120`; `home_shell.dart:45:      ref.read(healthProvider.notifier).refresh();` | Confirmed |
| P7 | The no-raw-numbers rule is enforced by a test that scans every non-design Dart file under `lib/` | `grep -n "nonDesignSources\|no magic numbers\|magicNumberPatterns" mobile/test/design_system_test.dart` | `31:List<File> nonDesignSources() {` · `42:final List<RegExp> magicNumberPatterns = <RegExp>[` · `134:  group('no magic numbers outside lib/design', () {` · `137:      for (final file in nonDesignSources()) {` | Confirmed |
| P8 | Baseline gate is green on this branch | `cd mobile && flutter analyze 2>&1 \| tail -1; flutter test 2>&1 \| tail -1` | `No issues found! (ran in 5.1s)` · `00:20 +122: All tests passed!` | Confirmed |
| P9 | No existing test covers theme persistence, the Status theme toggle or the Status screen itself | `grep -rn "Light theme\|themeModeProvider\|StatusScreen" mobile/test \|\| echo NO_MATCHES` | `NO_MATCHES` | Confirmed |
| P10 | The launch overlay style hardcodes light status/navigation-bar icons regardless of theme | `grep -n "statusBarIconBrightness\|systemNavigationBarIconBrightness" mobile/lib/main.dart` | `21:      statusBarIconBrightness: Brightness.light,` · `22:      systemNavigationBarIconBrightness: Brightness.light,` | Confirmed |
| P11 | `HealthController.refresh()` emits a loading state before the answer, so a value-derived history would be lost | `sed -n '81,93p' mobile/lib/src/state/providers.dart` | `class HealthController extends AsyncNotifier<Health> { ... Future<void> refresh() async { state = const AsyncValue<Health>.loading(); state = await AsyncValue.guard(() => ref.read(cortexApiProvider).health()); } }` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `ThemeMode` (appearance choice) | yes — two persisted values, explicit `toggle()` / `set()` transitions, restored at bootstrap | required |
| `HealthComponent` (observed status) | yes — `healthy` / `unhealthy` / `unknown` sampled across checks; the feature surfaces the last transition | required |
| `HealthHistory` (per-component sample buffer) | no — bounded append-only list with no state of its own | — |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `ThemeModeController` | symbol | `ThemeModeController` | `mobile/lib/src/state/tabs.dart:28` |
| `themeModeProvider` | symbol | `themeModeProvider` | `mobile/lib/src/state/tabs.dart:24` |
| `ThemeStore` | module | `mobile/lib/src/storage/theme_store.dart` | `mobile/lib/src/storage/theme_store.dart:10` |
| `DevicePairingStore` | symbol | `DevicePairingStore` | `mobile/lib/src/storage/pairing_store.dart:58` |
| `SharedPreferences` | external | `shared_preferences` plugin | `mobile/pubspec.yaml:39` |
| `CortexApp` | symbol | `CortexApp` | `mobile/lib/app.dart:16` |
| `HealthController` | symbol | `HealthController` | `mobile/lib/src/state/providers.dart:85` |
| `healthProvider` | symbol | `healthProvider` | `mobile/lib/src/state/providers.dart:81` |
| `HealthHistory` | module | `mobile/lib/src/state/health_history.dart` | `mobile/lib/src/state/health_history.dart:46` |
| `StatusScreen` | symbol | `StatusScreen` | `mobile/lib/src/ui/status_screen.dart:20` |
| `ComponentRow` | symbol | `ComponentRow` | `mobile/lib/src/ui/status_screen.dart:221` |
| `GET /health` | route | `CortexApi.health` / `HttpCortexApi.health` | `mobile/lib/src/api/cortex_api.dart:43,132` |
| `CortexColors` | module | design tokens | `mobile/lib/design/tokens.dart` |

### Flow — theme bootstrap and toggle

```mermaid
flowchart LR
    Boot[main: awaited SharedPreferences] --> Read{Stored cortex.theme_mode}
    Read -->|light| Light[First frame light]
    Read -->|dark / missing / unreadable| Dark[First frame dark]
    Light --> Status[Status: Appearance switch]
    Dark --> Status
    Status -->|toggle| Provider[Update themeModeProvider]
    Provider --> Repaint[MaterialApp themeMode + overlay style]
    Provider --> Write[Write cortex.theme_mode]
    Write -->|failure ignored| Provider
```

### Flow — health sampling and history display

```mermaid
flowchart LR
    Trigger[First build / pull / resume] --> Fetch[GET /health]
    Fetch -->|failure| Err[Error card; history kept]
    Fetch -->|success| Sample[Per component: status + latency]
    Sample --> Append[Append sample per component]
    Append --> Cap[Keep last 12 per component]
    Cap --> Row[ComponentRow: dot, name, latency]
    Row --> Caption[Caption: last change + latency delta]
```

### State machine — ThemeMode

```mermaid
stateDiagram-v2
    %% ThemeMode
    [*] --> Dark : no stored value / unknown / storage unavailable
    [*] --> Light : stored cortex.theme_mode = light
    Dark --> Light : user selects light
    Light --> Dark : user selects dark
```

### State machine — HealthComponent observed status

```mermaid
stateDiagram-v2
    %% HealthComponent (status values from GET /health)
    [*] --> unknown : component absent or unparsable
    unknown --> healthy : sample reports healthy
    unknown --> unhealthy : sample reports unhealthy
    healthy --> unhealthy : sample reports unhealthy
    unhealthy --> healthy : sample reports healthy
    healthy --> unknown : sample reports unknown
    unhealthy --> unknown : sample reports unknown
```

## Design answers

nessuna domanda aperta — the plan was approved without a separate design answer; every open choice (theme store seam, bootstrap read, history capacity, caption shape, overlay style) sits inside the approved plan and is decided under `## Solution` → "Decisions taken inside the approved plan".
## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" | sha256:bdaa84ca3e0bd0bdf4fe8b5d2e81379c64a315d0486949c3030f32d922e50477 | sig:ojyahq+JoFhno9Ozbgw75nMWMqOgygVPXmAxP0QXHK/37+SiBC9vwOd5RuOsWQlWXXQ16B2+ouqMfS643Ra6Dg== |

## Product review

Decision: **run** — the feature changes what the Status screen shows (history captions under each component row, persisted appearance at cold start) and adds no new screen.

Mockup: `.scratch/product-review/mobile-theme-health/index.html` — self-contained HTML, palette derived from `mobile/lib/design/tokens.dart` (`CortexColors` dark/light), no external CSS/JS/images.

What the mockup shows:

- **Problem card** and **success criteria** grouped by persona (phone owner, first-time user, developer) plus the edge-case states (loading, error after earlier checks, first check / empty history, server with no components, long component name at 320 dp and 2.0× text scale, legibility in both themes) and a regression-guard group for behaviour already true today.
- **Delta — component history:** Status before (one snapshot, dark) and after (muted caption line per component from the second check: `stable healthy for 5 checks · 1 ms faster`, `last change: unhealthy → healthy, 1 check ago · 38 ms slower`, caption omitted for a single sample), at 375 dp.
- **Delta — persisted theme:** cold start after choosing light before (opens dark) and after (first frame already light, status-bar icons dark, `cortex.theme_mode` read before `runApp`, switch on), 375 dp.
- **Edge-case panels:** loading (`Asking your Cortex how it is…`), error card with history preserved, first check with no caption, server reporting no components, 320 dp long-name/large-text wrap in both themes.

## Tickets

- #266 — Persist the theme choice and apply it from the first frame. Blocked by: none. Covers the theme store seam (shared preferences `cortex.theme_mode`), reading the value at bootstrap before the first frame, toggle/save with dark fallback, theme survival across unpairing, overlay-style brightness following the theme, and tests.
- #267 — Show per-component health history in Status. Blocked by: none. Covers the in-memory per-component sample buffer (last 12 checks), recording on successful `/health` answers only, clearing on pairing change, the `stable` / last-change / latency-delta caption under `ComponentRow` using design tokens, and tests.

## System Architecture

Classification: client-only feature inside the Flutter client (`mobile/lib`, `mobile/test`); it adds no
`cortex.*` server module, no route, no database table and no dependency. The app's existing layered
layout (`design`, `src/api`, `src/platform`, `src/state`, `src/storage`, `src/ui`) is unchanged:
`ThemeStore` lives in `src/storage`, `HealthHistory` and the controllers and providers in
`src/state`, and the caption rendering in `src/ui` with tokens from `design`. The only stored datum
is the device-local `cortex.theme_mode` preference; the health history is process memory only.

### System invariants

| ID | Invariant (law) | Negation → test | Verified in | Scope |
|---|---|---|---|---|
| N-1 | The theme choice survives unpairing and is restored on the first frame from `cortex.theme_mode`; the bootstrap reads one `SharedPreferences` instance for the pairing and theme stores, overrides both providers and derives the initial system overlay style from the stored theme. | unpair deletes the theme key, a cold start opens dark despite stored light, or a second `SharedPreferences.getInstance()` or missing provider override lets the first frame disagree with storage | `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame` | local |
| N-2 | A missing, unknown or unreadable stored value resolves dark; a failed theme write keeps the in-memory choice and never crashes; the feature adds no dependency (`shared_preferences` was already declared). | a missing or unknown value resolves light, unavailable storage crashes, a throwing save reverts the in-memory mode, or a dependency list changes | `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n2_dark_fallback_and_failed_write_keeps_choice` | local |
| N-3 | Health history keeps at most 12 samples per component, records only on a successful `/health` answer, and clears on pairing save or unpair. | a 13th sample is kept, a failed answer appends or wipes history, or a pairing change leaves the old component history | `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing` | local |
| N-4 | The history caption appears only from two samples, uses the exact `stable … for N checks` / `last change: … → …, N checks ago` forms with `faster` / `slower` / `unchanged` (omitted without server latency), and is styled from design tokens only with no raw widget numbers. | a caption shows under two samples, a caption form drifts, or the caption carries a raw widget number or non-token style | `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n4_caption_threshold_exact_forms_and_tokens_only` | local |

## Traceability

The acceptance criteria `AC-1`..`AC-6` come from ticket #266 and `AC-7`..`AC-12` from
ticket #267. The Dart behaviour is pinned by `mobile/test/theme_persistence_test.dart`,
`mobile/test/health_history_test.dart`, the design-system scanner in
`mobile/test/design_system_test.dart` and the demo in `mobile/test/theme_health_demo_test.dart`,
all run by the `mobile` CI job with `flutter test`. The workflow harness's
`check_traceability.py` guard (not vendored in this repository) resolves Python test nodeids
only, so every row names the Python contract test in
`tests/unit/test_mobile_theme_health_contract.py`: `test_the_acceptance_criterion_names_a_mobile_test_that_exists`
reads this table and asserts that every Dart test named in the mobile-test column exists as a
`test(...)`/`testWidgets(...)` in the named file, and that the `mobile` CI job runs
`flutter analyze`, `flutter test` and `flutter build apk --release`. The four system invariants
`N-1`..`N-4` are checked directly against the real `mobile/lib` sources by the same module.

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-1]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame` | `mobile/test/theme_persistence_test.dart` — "stored light restores light"; `mobile/test/theme_persistence_test.dart` — "a store holding light opens the first frame in light"; `mobile/test/theme_persistence_test.dart` — "saving light writes light and a fresh store reads it back" | N-1 |
| AC-2 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-2]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n2_dark_fallback_and_failed_write_keeps_choice` | `mobile/test/theme_persistence_test.dart` — "saving dark persists dark over a stored light"; `mobile/test/theme_persistence_test.dart` — "first launch with nothing stored opens dark"; `mobile/test/theme_persistence_test.dart` — "set and toggle update the state and write light/dark to the store" | N-1, N-2 |
| AC-3 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-3]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n2_dark_fallback_and_failed_write_keeps_choice` | `mobile/test/theme_persistence_test.dart` — "missing key resolves to dark"; `mobile/test/theme_persistence_test.dart` — "unknown stored value resolves to dark"; `mobile/test/theme_persistence_test.dart` — "a storage write failure is swallowed"; `mobile/test/theme_persistence_test.dart` — "a failed async save keeps the in-memory mode and leaks no error"; `mobile/test/theme_persistence_test.dart` — "a synchronously throwing save keeps the in-memory mode"; `mobile/test/theme_persistence_test.dart` — "default provider is the in-memory fallback and starts dark"; `mobile/test/theme_persistence_test.dart` — "loadBootstrapStores falls back to the in-memory dark theme when storage is unavailable" | N-2 |
| AC-4 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-4]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame` | `mobile/test/theme_persistence_test.dart` — "unpair removes the pairing URL and token but keeps the theme preference" | N-1 |
| AC-5 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-5]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame` | `mobile/test/theme_persistence_test.dart` — "light theme gets dark status and navigation icons on transparent bars"; `mobile/test/theme_persistence_test.dart` — "dark theme gets light status and navigation icons on transparent bars"; `mobile/test/theme_persistence_test.dart` — "each theme carries its overlay style on the app bar"; `mobile/test/theme_persistence_test.dart` — "CortexApp applies the overlay style matching each mode"; `mobile/test/theme_persistence_test.dart` — "a first launch in dark applies light overlay icons" | N-1 |
| AC-6 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-6]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n1_theme_survives_unpair_and_restores_first_frame`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n2_dark_fallback_and_failed_write_keeps_choice`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n4_caption_threshold_exact_forms_and_tokens_only` | `mobile/test/theme_persistence_test.dart` — "a store holding light opens the first frame in light"; `mobile/test/theme_persistence_test.dart` — "toggling Light theme updates the mode and writes the store"; `mobile/test/theme_persistence_test.dart` — "unknown stored value resolves to dark"; `mobile/test/theme_persistence_test.dart` — "unpair removes the pairing URL and token but keeps the theme preference"; `mobile/test/design_system_test.dart` — "no widget file carries a raw construction number"; `mobile/test/theme_health_demo_test.dart` — "AC-6 — theme restore, toggle, fallback and unpair tests and the design-system scanner exist" | N-1, N-2, N-4 |
| AC-7 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-7]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing` | `mobile/test/health_history_test.dart` — "appends one sample per named component with status, latency and time"; `mobile/test/health_history_test.dart` — "HealthController.build records a sample for every component of a successful answer"; `mobile/test/health_history_test.dart` — "HealthController.refresh appends a sample on a successful answer"; `mobile/test/health_history_test.dart` — "a failed refresh appends nothing and preserves the prior history"; `mobile/test/health_history_test.dart` — "a failed initial answer records no sample"; `mobile/test/health_history_test.dart` — "a fail-then-recover refresh keeps the earlier sample and shows the trend" | N-3 |
| AC-8 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-8]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing` | `mobile/test/health_history_test.dart` — "capacity and latency threshold are the named constants"; `mobile/test/health_history_test.dart` — "caps each component list at 12 samples, dropping the oldest" | N-3 |
| AC-9 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-9]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n4_caption_threshold_exact_forms_and_tokens_only` | `mobile/test/health_history_test.dart` — "returns null with fewer than two samples or an unknown name"; `mobile/test/health_history_test.dart` — "no caption is shown with fewer than two samples" | N-4 |
| AC-10 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-10]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n4_caption_threshold_exact_forms_and_tokens_only` | `mobile/test/health_history_test.dart` — "reports the check count and latest status when all statuses match"; `mobile/test/health_history_test.dart` — "finds a change against the previous check as one check ago"; `mobile/test/health_history_test.dart` — "scans older transitions and reports how many checks ago it was"; `mobile/test/health_history_test.dart` — "reports a faster latency delta against the previous check"; `mobile/test/health_history_test.dart` — "reports a slower latency delta against the previous check"; `mobile/test/health_history_test.dart` — "treats a sub-half-millisecond movement as unchanged"; `mobile/test/health_history_test.dart` — "treats exactly half a millisecond as faster or slower, not unchanged"; `mobile/test/health_history_test.dart` — "omits the latency trend when either of the last two samples lacks latency"; `mobile/test/health_history_test.dart` — "stable status uses the check count with singular and plural"; `mobile/test/health_history_test.dart` — "last change names the previous and current status with one check ago"; `mobile/test/health_history_test.dart` — "last change uses checks ago when older than one check"; `mobile/test/health_history_test.dart` — "appends a faster delta formatted with the duration helper"; `mobile/test/health_history_test.dart` — "appends a slower delta formatted with the duration helper"; `mobile/test/health_history_test.dart` — "renders unchanged literally without a duration"; `mobile/test/health_history_test.dart` — "formats second-scale deltas through formatDuration"; `mobile/test/health_history_test.dart` — "omits the latency suffix when delta or trend is missing"; `mobile/test/health_history_test.dart` — "the caption appears after refresh with two samples" | N-4 |
| AC-11 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-11]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n3_history_capped_records_on_success_and_clears_on_pairing` | `mobile/test/health_history_test.dart` — "PairingController.save clears the component history and keeps the pairing"; `mobile/test/health_history_test.dart` — "PairingController.unpair clears the component history and the pairing" | N-3 |
| AC-12 | `tests/unit/test_mobile_theme_health_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-12]`, `tests/unit/test_mobile_theme_health_contract.py::test_invariant_n4_caption_threshold_exact_forms_and_tokens_only` | `mobile/test/health_history_test.dart` — "a failed refresh preserves history and recovery shows the trend"; `mobile/test/health_history_test.dart` — "the caption appears after refresh with two samples"; `mobile/test/design_system_test.dart` — "no widget file carries a raw construction number"; `mobile/test/theme_health_demo_test.dart` — "AC-12 — the caption uses tokens and wraps at 320 dp with 2.0x text" | N-4 |

## Delivery

- #266 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/277 · Model: docs/models/mobile-theme-health.md · Mutation: n/a — waived at review level med
- #267 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/277 · Model: docs/models/mobile-theme-health.md · Mutation: n/a — waived at review level med
