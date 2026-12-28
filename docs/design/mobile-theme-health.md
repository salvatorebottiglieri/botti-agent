# Program design — mobile theme persistence and health history

> Not a source of truth: the behaviour is specified by issue #255, `docs/specs/mobile-theme-health.md`
> and the product mockup `.scratch/product-review/mobile-theme-health/index.html`. This file owns
> only the shapes for the change and expires when the implementation lands.

Feature: `mobile-theme-health` · Tracker: #255 · Branch: `feat-255-mobile-theme-health`
Tickets: #266 (persisted theme choice, first frame), #267 (per-component health history in Status).

_CLASSIFY: modifies existing Flutter UI + state (new store seam, new pure history state, modified
providers and Status widget); two vertical tickets, no new dependency, no server change._

## Why

Two deferred gaps in the Android client (`mobile/`):

- `ThemeModeController` starts at `ThemeMode.dark` and keeps the choice only in memory; every cold
  start loses light, and the first frame is always dark. The device preference must be written
  through the same `SharedPreferences` seam as the base URL and read at bootstrap before `runApp`.
- `healthProvider` holds a single `/health` answer and `refresh()` replaces it with a loading
  `AsyncValue` first; a component that flapped between checks or whose latency is creeping is
  invisible. The last 12 checks per component are kept in memory and summarised under each
  component row in Status.

## Premises

- **Premise**: the theme choice is in-memory only (`ThemeModeController.build()` returns dark, no
  store read/write).
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P1 (`ThemeModeController.build() => ThemeMode.dark`,
    `mobile/lib/src/state/tabs.dart:30`; no theme key in `mobile/lib`).
- **Premise**: `SharedPreferences` is already a dependency and the bootstrap already awaits it for
  the pairing store, so a synchronous theme read costs no new await.
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P3 (`mobile/lib/main.dart:28`,
    `mobile/pubspec.yaml:39`).
- **Premise**: `HealthController.refresh()` emits `AsyncValue.loading()` before the answer, so
  history cannot be derived from the current `AsyncValue<Health>`.
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P11 (`mobile/lib/src/state/providers.dart:89`).
- **Premise**: Status renders only the latest snapshot per component; no health history/sample
  state exists.
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P4 (grep `health.?history|samples|trend` in
    `mobile/lib` → no matches).
- **Premise**: the design-system no-raw-numbers rule is enforced by a test scanning every
  non-design Dart file under `mobile/lib`.
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P7 (`mobile/test/design_system_test.dart:31,134`)
    and baseline `flutter analyze` / `flutter test` green (P8: 122 tests passed).
- **Premise**: the launch system overlay style is hardcoded light, independent of the saved theme.
  - verdict: confirmed
  - evidence: docs/specs/mobile-theme-health.md P10 (`mobile/lib/main.dart:21-22`).
- **Premise**: `guards/check_design.py` indexes Python `def`s only (`rglob("*.py")`) and skips
  non-Python signature entries, so the Dart signatures below cannot be signature-checked by the
  tool; its coherence check would also reject Dart `data_flow` nodes that resolve to no Python def.
  - verdict: confirmed
  - evidence: `guards/check_design.py:125` (`for path in root.rglob("*.py")`), `:164`
    (`if (entry.get("language") or "python") != "python": continue`). The machine block therefore
    carries `call_stack`, `file_tree` and Dart `signatures`; the Dart contracts and their exits are
    written as the tables below instead of `data_flow`/`contracts`.

## Shape

### Theme persistence (#266)

- **One new storage seam**: `ThemeStore` with `load()` (synchronous) and `save(ThemeMode)`;
  `DeviceThemeStore` wraps the already-loaded `SharedPreferences` (`cortex.theme_mode`, values
  `light` / `dark`, anything else → dark); `MemoryThemeStore` is the no-storage fallback and the
  test double. A separate seam from `PairingStore` keeps unpairing from touching the theme.
- **Bootstrap**: `main.dart` awaits `SharedPreferences.getInstance()` once, builds both
  `DevicePairingStore` and `DeviceThemeStore` from it, overrides `themeStoreProvider` beside
  `pairingStoreProvider`, and sets the initial system overlay style from the stored mode; the
  `catch` branch uses `MemoryThemeStore()` (dark, no crash).
- **Controller**: `ThemeModeController.build()` returns `themeStoreProvider.load()` so the first
  frame is already in the stored theme; `set`/`toggle` update the state synchronously and call
  `store.save(mode)` without awaiting (error swallowed in the device store; the in-memory choice
  stands).
- **Overlay style**: `CortexTheme.overlayStyle(Brightness)` builds the `SystemUiOverlayStyle`
  (dark icons on light, light icons on dark) and is used by `main.dart` at launch, by
  `AppBarTheme.systemOverlayStyle`, and by an `AnnotatedRegion` wrapping `MaterialApp` in
  `CortexApp` so it follows runtime toggles.

### Health history (#267)

- **Pure history model** in `state/health_history.dart`: `HealthSample` (`status`, `latencyMs`,
  `observedAt`), `ComponentTrend` (derived summary) and immutable `HealthHistory`. Constants beside
  the behaviour: `CortexHealthHistory.capacity = 12`, `CortexHealthHistory.minLatencyDeltaMs = 0.5`.
- **Recording**: `HealthHistory.record(Health health, {DateTime? observedAt})` maps the answer to
  one sample per component named in `health.components`, keyed by name; missing components keep
  their existing list; each list is trimmed from the oldest past 12. `observedAt` defaults to the
  clock; tests pass a fixed time. `clear()` returns an empty history.
- **Trend derivation**: `trendFor(name)` returns `null` with fewer than 2 samples; otherwise a
  `ComponentTrend` with `checks`, latest `status`, `lastChangeAgo` (1 for latest-vs-previous,
  scanning older transitions; `null` when all buffered statuses are equal), `previousStatus`
  (status before that transition), `latencyDeltaMs` (latest − previous when both non-null),
  `latencyTrend` (`faster` / `slower` / `unchanged` when `|delta| < minLatencyDeltaMs`, `null`
  without a delta).
- **State wiring**: `healthHistoryProvider` (`HealthHistoryController` with `record` / `clear`)
  lives beside `healthProvider`; `HealthController.build()` and `refresh()` record only after a
  successful `cortexApiProvider.health()` answer (failure leaves the history untouched);
  `PairingController.save` and `unpair` call `clear()`.
- **Status UI**: `StatusScreen` watches `healthHistoryProvider` and passes
  `history.trendFor(component.name)` to `ComponentRow`; `ComponentRow` draws one extra muted
  `labelSmall` line when the trend is non-null, formatted by `trendCaption(ComponentTrend)` in
  `ui/format.dart` (`stable <status> for N checks` or `last change: <from> → <to>, N checks ago`,
  plus ` · <duration> faster|slower|unchanged`). Every spacing/colour/type comes from
  `CortexSpace` / `context.cortex` / `context.cortexText`; no raw construction numbers.

### Contracts and exits (Dart — the implementer's test list)

`guards/check_design.py` does not parse Dart (see Premises), so the four exits per call are
declared here and in the ticket sections.

| Site → call | returns (handled at) | absent (handled at) | raises (handled at) | effect |
|---|---|---|---|---|
| `DeviceThemeStore.load()` | `ThemeMode` — Status switch + `CortexApp.themeMode` (tests: first frame light/dark) | missing key / unknown value → `ThemeMode.dark` (store unit test) | none — `getString` on a loaded instance cannot throw | none |
| `DeviceThemeStore.save(mode)` | `Future<void>` completes after `setString` (test asserts value written) | write failure / plugin error → swallowed, in-memory state stands (test with failing store) | `PlatformException` caught inside `save` | writes `cortex.theme_mode` |
| `main` load stores | `main()` sets `pairingStoreProvider` + `themeStoreProvider` + initial overlay style (widget/app smoke test) | `SharedPreferences.getInstance()` throws → `catch` builds `MemoryThemeStore()` + default pairing store, app starts dark (test: unavailable storage) | `getInstance` exception caught by the existing `try/catch` | overrides two providers |
| `ThemeModeController.build()` | stored `ThemeMode` (widget test: first frame light with stored light) | no store value → dark (unit/widget test) | none — `ThemeStore.load()` is synchronous and pure | none |
| `ThemeModeController.set(mode)` / `toggle()` | updates state then calls `store.save(mode)` (widget test: toggle writes `light`/`dark`; unpair keeps key) | store write fails → state remains changed for the process (test) | none — save error swallowed in store | persists the preference |
| `CortexTheme.overlayStyle(brightness)` | `SystemUiOverlayStyle` with dark icons on light (unit test on the returned brightness) | n/a — both `Brightness` values covered (test) | none — pure switch | none |
| `HealthHistory.record(health, observedAt)` | new history with one sample per named component, trimmed to 12 (unit tests: append, cap, per-name isolation) | component absent from answer → its list kept; empty components → history unchanged (unit test) | none — pure Dart over parsed `Health` models | none (immutable) |
| `HealthHistory.trendFor(name)` | `ComponentTrend` when ≥2 samples (unit tests: stable count, last change scan, latency faster/slower/unchanged) | `<2` samples or unknown name → `null` → no caption (widget test: first check has no caption) | none — list indexing guarded | none |
| `HealthHistory.clear()` | empty `HealthHistory` (unit test) | already empty → empty (idempotent) | none | none |
| `HealthHistoryController.record(health)` | replaces `state` with `state.record(health)` (provider test) | no-op shape returns same content when no components (unit test) | none | updates provider state |
| `HealthController.build()/refresh()` → `health()` | `Health` → `record(health)` → `AsyncData` (widget test: caption appears after refresh) | API failure → `AsyncError` → error card, no sample recorded, history preserved (widget test: fail then recover shows pre-failure samples) | `CortexApiException` / transport error caught by `AsyncValue.guard` in `refresh`, propagated by `AsyncNotifier` in `build`; handled by Status error card | appends samples on success |
| `PairingController.save()/unpair()` → `clear()` | history emptied on save/unpair (provider test: unpair then pair new server has no old trend) | no history to clear → still empty (idempotent) | none — pure state reset | clears `healthHistoryProvider` |
| `trendCaption(trend)` | one caption string (unit test: stable/changed/latency delta/omitted latency) | no latency delta → status part only (unit test) | none — pure string formatting | none |

## Call stack

```diff
 main()                                                        # MODIFIED — one SharedPreferences for both stores
   final preferences = await SharedPreferences.getInstance()
+  DeviceThemeStore(preferences: preferences)
+  SystemChrome.setSystemUIOverlayStyle(CortexTheme.overlayStyle(...))
   runApp(ProviderScope(overrides: [pairingStoreProvider, + themeStoreProvider], child: CortexApp))

 CortexApp.build(context, ref)                                 # MODIFIED — themeMode + AnnotatedRegion overlay
   themeModeProvider
~    ThemeModeController.build()                              # MODIFIED — reads ThemeStore.load()
~      ThemeStore.load()
   AnnotatedRegion<SystemUiOverlayStyle>(CortexTheme.overlayStyle(...))
   MaterialApp(themeMode: mode, ...)

 StatusScreen.build(context, ref)                              # MODIFIED — watches history, passes trend
   healthProvider
~  healthHistoryProvider
~  if (health.hasError) -> error card                         # MODIFIED — failed refresh surfaces the error while history is preserved
~  for component in health.components: ComponentRow(component, roundTrip, trend: history.trendFor(name))
~  ComponentRow.build(context)                                 # MODIFIED — renders caption line
     StatusDot / latency text
+    if (trend != null) Text(trendCaption(trend))

 HealthController.build() / refresh()                          # MODIFIED — records on success only
   cortexApiProvider.health()
+  if success: healthHistoryProvider.notifier.record(health)
   return / AsyncValue.guard(...)

 PairingController.save(pairing) / unpair()                    # MODIFIED — clears component history
+  healthHistoryProvider.notifier.clear()
   pairingStore.save / clear
```

## File tree

```diff
 mobile/lib
~  main.dart                                   # MODIFIED — themeStoreProvider override + initial overlay style
~  app.dart                                    # MODIFIED — AnnotatedRegion overlay style from themeMode
+  lib/src/storage/theme_store.dart            # NEW — ThemeStore, DeviceThemeStore, MemoryThemeStore
~  lib/design/theme.dart                       # MODIFIED — CortexTheme.overlayStyle(brightness)
~  lib/design/components.dart                  # MODIFIED — StatusDot LayoutBuilder + conditional Flexible (320 dp / 2.0x)
+  lib/src/state/health_history.dart           # NEW — HealthSample, ComponentTrend, HealthHistory, constants
~  lib/src/state/providers.dart                # MODIFIED — themeStoreProvider, healthHistoryProvider, record/clear wiring
~  lib/src/state/tabs.dart                     # MODIFIED — ThemeModeController loads from store, saves on set/toggle
~  lib/src/ui/status_screen.dart               # MODIFIED — ComponentRow trend param + caption line
~  lib/src/ui/format.dart                      # MODIFIED — trendCaption(ComponentTrend)
 mobile/test
+  theme_persistence_test.dart                 # NEW — store mapping, first-frame restore, toggle write, fallback, unpair survival, overlay
+  health_history_test.dart                    # NEW — pure history/trend/cap/caption, Status widget captions, error preserves history, 320 dp wrap
```

## Type signatures

```dart
// NEW mobile/lib/src/storage/theme_store.dart
abstract interface class ThemeStore {
  ThemeMode load();
  Future<void> save(ThemeMode mode);
}

class DeviceThemeStore implements ThemeStore {
  DeviceThemeStore({required SharedPreferences preferences});
  static const String themeKey = 'cortex.theme_mode';
  static const String lightValue = 'light';
  static const String darkValue = 'dark';
  @override
  ThemeMode load();
  @override
  Future<void> save(ThemeMode mode);
}

class MemoryThemeStore implements ThemeStore {
  MemoryThemeStore({ThemeMode initial = ThemeMode.dark});
  @override
  ThemeMode load();
  @override
  Future<void> save(ThemeMode mode);
}

// NEW mobile/lib/src/state/health_history.dart
abstract final class CortexHealthHistory {
  static const int capacity = 12;
  static const double minLatencyDeltaMs = 0.5;
}

class HealthSample {
  const HealthSample({required this.status, this.latencyMs, required this.observedAt});
  final String status;
  final double? latencyMs;
  final DateTime observedAt;
}

enum LatencyTrend { faster, slower, unchanged }

class ComponentTrend {
  const ComponentTrend({
    required this.checks,
    required this.status,
    this.lastChangeAgo,
    this.previousStatus,
    this.latencyDeltaMs,
    this.latencyTrend,
  });
  final int checks;
  final String status;
  final int? lastChangeAgo;
  final String? previousStatus;
  final double? latencyDeltaMs;
  final LatencyTrend? latencyTrend;
}

class HealthHistory {
  const HealthHistory([Map<String, List<HealthSample>> byComponent = const <String, List<HealthSample>>{}]);
  List<HealthSample> samplesFor(String name);
  HealthHistory record(Health health, {DateTime? observedAt});
  HealthHistory clear();
  ComponentTrend? trendFor(String name);
}

// MODIFIED mobile/lib/design/theme.dart
abstract final class CortexTheme {
  static SystemUiOverlayStyle overlayStyle(Brightness brightness);
  static ThemeData dark();
  static ThemeData light();
  static ThemeData _build(CortexColors colors, Brightness brightness);   // sets appBarTheme.systemOverlayStyle
}

// MODIFIED mobile/lib/src/state/tabs.dart
class ThemeModeController extends Notifier<ThemeMode> {
  @override
  ThemeMode build();          // reads ref.read(themeStoreProvider).load()
  void toggle();
  void set(ThemeMode mode);   // sets state, calls store.save(mode) fire-and-forget
}

// MODIFIED mobile/lib/src/state/providers.dart
final Provider<ThemeStore> themeStoreProvider = Provider<ThemeStore>((ref) => MemoryThemeStore());
final NotifierProvider<HealthHistoryController, HealthHistory> healthHistoryProvider =
    NotifierProvider<HealthHistoryController, HealthHistory>(HealthHistoryController.new);

class HealthHistoryController extends Notifier<HealthHistory> {
  @override
  HealthHistory build();
  void record(Health health, {DateTime? observedAt});
  void clear();
}

class HealthController extends AsyncNotifier<Health> {
  @override
  Future<Health> build();     // records on success
  Future<void> refresh();     // records only when the guarded result has a value
}

class PairingController extends AsyncNotifier<Pairing?> {
  Future<void> save(Pairing pairing);   // also clears health history
  Future<void> unpair();                // also clears health history
}

// MODIFIED mobile/lib/src/ui/status_screen.dart
class StatusScreen extends ConsumerWidget {
  const StatusScreen({super.key});
  @override
  Widget build(BuildContext context, WidgetRef ref);
}

class ComponentRow extends StatelessWidget {
  const ComponentRow({required this.component, this.roundTrip, this.trend, super.key});
  final HealthComponent component;
  final Duration? roundTrip;
  final ComponentTrend? trend;
  @override
  Widget build(BuildContext context);
}

// MODIFIED mobile/lib/src/ui/format.dart
String trendCaption(ComponentTrend trend);
String formatDuration(double? milliseconds);
```

## External fixtures

None — the `/health` payload is this repository's own route (`src/cortex/api/routes/health.py`);
tests keep using the existing hand-written `FakeCortexApi` double and the in-memory
`MemoryThemeStore` seam, not a captured external payload.

## Decisions

No load-bearing choice: the persisted preference key `cortex.theme_mode` is a device-local UI
preference read only by this app; the feature changes no agent behaviour, run cost, CLI, server
config key or wire format, and adds no dependency or server change. The only persistent datum is
the device-local `cortex.theme_mode` UI preference; new files and additions stay inside `mobile/`
and `docs/` and add no dependency. The in-plan decisions D1–D7 are recorded in
`docs/specs/mobile-theme-health.md` under `## Solution`.

```json design
{
  "feature": "mobile-theme-health",
  "call_stack": {
    "name": "main",
    "children": [
      {"name": "SharedPreferences.getInstance", "note": "awaited once, feeds both stores", "children": []},
      {"name": "DeviceThemeStore(preferences)", "note": "new store seam, key cortex.theme_mode", "children": []},
      {"name": "CortexTheme.overlayStyle(brightness)", "note": "initial system overlay style from stored theme", "children": []},
      {"name": "ProviderScope", "note": "overrides pairingStoreProvider and themeStoreProvider", "children": [
        {"name": "CortexApp", "note": "AnnotatedRegion overlay style + MaterialApp themeMode", "children": [
          {"name": "ThemeModeController.build", "note": "reads ThemeStore.load synchronously", "children": []}
        ]}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "mobile/lib/src/storage/theme_store.dart", "note": "ThemeStore, DeviceThemeStore, MemoryThemeStore"},
    {"kind": "add", "path": "mobile/lib/src/state/health_history.dart", "note": "HealthSample, ComponentTrend, HealthHistory, capacity constants"},
    {"kind": "mod", "path": "mobile/lib/main.dart", "note": "one SharedPreferences for both stores, themeStoreProvider override, initial overlay style"},
    {"kind": "mod", "path": "mobile/lib/app.dart", "note": "AnnotatedRegion overlay style follows themeMode"},
    {"kind": "mod", "path": "mobile/lib/design/theme.dart", "note": "CortexTheme.overlayStyle(brightness) + appBarTheme.systemOverlayStyle"},
    {"kind": "mod", "path": "mobile/lib/design/components.dart", "note": "StatusDot LayoutBuilder + conditional Flexible for 320 dp / 2.0x labels"},
    {"kind": "mod", "path": "mobile/lib/src/state/providers.dart", "note": "themeStoreProvider, healthHistoryProvider, HealthController records, PairingController clears"},
    {"kind": "mod", "path": "mobile/lib/src/state/tabs.dart", "note": "ThemeModeController loads from store and saves on set/toggle"},
    {"kind": "mod", "path": "mobile/lib/src/ui/status_screen.dart", "note": "watches history, ComponentRow trend param, caption line"},
    {"kind": "mod", "path": "mobile/lib/src/ui/format.dart", "note": "trendCaption(ComponentTrend)"},
    {"kind": "add", "path": "mobile/test/theme_persistence_test.dart", "note": "store mapping, first-frame restore, toggle write, fallbacks, unpair survival, overlay"},
    {"kind": "add", "path": "mobile/test/health_history_test.dart", "note": "pure history/trend/cap/caption + Status widget captions, error preserves history, 320 dp wrap"}
  ],
  "signatures": [
    {
      "module": "mobile/lib/src/storage/theme_store.dart",
      "language": "dart",
      "code": "abstract interface class ThemeStore {\n  ThemeMode load();\n  Future<void> save(ThemeMode mode);\n}\n\nclass DeviceThemeStore implements ThemeStore {\n  DeviceThemeStore({required SharedPreferences preferences});\n  static const String themeKey = 'cortex.theme_mode';\n  static const String lightValue = 'light';\n  static const String darkValue = 'dark';\n  @override\n  ThemeMode load() { ... }\n  @override\n  Future<void> save(ThemeMode mode) async { ... }\n}\n\nclass MemoryThemeStore implements ThemeStore {\n  MemoryThemeStore({ThemeMode initial = ThemeMode.dark});\n  @override\n  ThemeMode load() { ... }\n  @override\n  Future<void> save(ThemeMode mode) async { ... }\n}"
    },
    {
      "module": "mobile/lib/src/state/health_history.dart",
      "language": "dart",
      "code": "abstract final class CortexHealthHistory {\n  static const int capacity = 12;\n  static const double minLatencyDeltaMs = 0.5;\n}\n\nclass HealthSample {\n  const HealthSample({required this.status, this.latencyMs, required this.observedAt});\n  final String status;\n  final double? latencyMs;\n  final DateTime observedAt;\n}\n\nenum LatencyTrend { faster, slower, unchanged }\n\nclass ComponentTrend {\n  const ComponentTrend({required this.checks, required this.status, this.lastChangeAgo, this.previousStatus, this.latencyDeltaMs, this.latencyTrend});\n  final int checks;\n  final String status;\n  final int? lastChangeAgo;\n  final String? previousStatus;\n  final double? latencyDeltaMs;\n  final LatencyTrend? latencyTrend;\n}\n\nclass HealthHistory {\n  const HealthHistory([Map<String, List<HealthSample>> byComponent = const <String, List<HealthSample>>{}]);\n  List<HealthSample> samplesFor(String name) { ... }\n  HealthHistory record(Health health, {DateTime? observedAt}) { ... }\n  HealthHistory clear() { ... }\n  ComponentTrend? trendFor(String name) { ... }\n}"
    },
    {
      "module": "mobile/lib/design/theme.dart",
      "language": "dart",
      "code": "abstract final class CortexTheme {\n  static SystemUiOverlayStyle overlayStyle(Brightness brightness) { ... }\n  static ThemeData dark() { ... }\n  static ThemeData light() { ... }\n  static ThemeData _build(CortexColors colors, Brightness brightness) { ... }\n}"
    },
    {
      "module": "mobile/lib/src/state/tabs.dart",
      "language": "dart",
      "code": "class ThemeModeController extends Notifier<ThemeMode> {\n  @override\n  ThemeMode build() { ... }\n  void toggle() { ... }\n  void set(ThemeMode mode) { ... }\n}"
    },
    {
      "module": "mobile/lib/src/state/providers.dart",
      "language": "dart",
      "code": "final Provider<ThemeStore> themeStoreProvider = Provider<ThemeStore>((ref) => MemoryThemeStore());\nfinal NotifierProvider<HealthHistoryController, HealthHistory> healthHistoryProvider = NotifierProvider<HealthHistoryController, HealthHistory>(HealthHistoryController.new);\n\nclass HealthHistoryController extends Notifier<HealthHistory> {\n  @override\n  HealthHistory build() { ... }\n  void record(Health health, {DateTime? observedAt}) { ... }\n  void clear() { ... }\n}\n\nclass HealthController extends AsyncNotifier<Health> {\n  @override\n  Future<Health> build() async { ... }\n  Future<void> refresh() async { ... }\n}\n\nclass PairingController extends AsyncNotifier<Pairing?> {\n  Future<void> save(Pairing pairing) async { ... }\n  Future<void> unpair() async { ... }\n}"
    },
    {
      "module": "mobile/lib/src/ui/status_screen.dart",
      "language": "dart",
      "code": "class StatusScreen extends ConsumerWidget {\n  const StatusScreen({super.key});\n  @override\n  Widget build(BuildContext context, WidgetRef ref) { ... }\n}\n\nclass ComponentRow extends StatelessWidget {\n  const ComponentRow({required this.component, this.roundTrip, this.trend, super.key});\n  final HealthComponent component;\n  final Duration? roundTrip;\n  final ComponentTrend? trend;\n  @override\n  Widget build(BuildContext context) { ... }\n}"
    },
    {
      "module": "mobile/lib/src/ui/format.dart",
      "language": "dart",
      "code": "String trendCaption(ComponentTrend trend) { ... }\nString formatDuration(double? milliseconds) { ... }"
    }
  ],
  "data_flow": {
    "nodes": [],
    "edges": []
  },
  "contracts": []
}
```
