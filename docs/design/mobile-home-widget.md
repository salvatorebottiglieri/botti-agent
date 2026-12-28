# Program design — mobile home widget and launcher shortcuts

> Not a source of truth: the behaviour is specified by issue #250,
> `docs/specs/mobile-home-widget.md` and the ADRs it cites (ADR-0032 the client consumes the API
> and owns one design system; ADR-0022/0023 module layers and doors). This file owns only the
> shapes for the change — signatures, call stacks, exits and the frontier — and expires when the
> implementation lands.

Feature: `mobile-home-widget` · Tracker: #250 (sub-issues #263, #264, #265) · Branch:
`feat-250-mobile-home-widget`

## Why

The app's presence — the mascot for `idle` / `thinking` / `acting` / `error` and the last
`GET /health` answer — is visible only while the app is open. Three tracer-bullet tickets deliver
two home-screen surfaces with no server change and no new dependency:

- **#263** — launcher shortcuts to tabs: static `shortcuts.xml` entries (`new_chat`, `goals`,
  `status`), manifest meta-data, `MainActivity`/`LaunchIntents` and the `cortex/launch` channel,
  the Dart `LaunchSource`/`LaunchController`/`tabs.dart` mapping with the unpaired pending tab,
  and the Dart module-boundary fitness guard.
- **#264** — home widget presence mirror and render states: `presenceState` moved to
  `lib/src/state/presence.dart`, native `WidgetSnapshot`/`WidgetChannel`/`CortexWidgetProvider`,
  the `cortex_widget` store and token-free render states, token/mascot/PNG resources, and the Dart
  `WidgetBridge`/`WidgetPresenceController` publisher. No refresh control or widget network call
  in this slice.
- **#265** — widget tap-to-refresh health, loading and offline: the 48 dp refresh control
  broadcast, `WidgetHealthClient` (one unauthenticated `GET <baseUrl>/health`, 10 s timeout,
  single-flight, no retries, `updatePeriodMillis = 0`), the `widget_health_*` record and
  `effectiveHealth`, the `Checking…` state, unpair clearing and the resource/boundary guards.

## Shape

- **Native widget, no plugin.** A small Kotlin `AppWidgetProvider` draws `RemoteViews` from the
  native-owned `cortex_widget` SharedPreferences file. `MainActivity` hosts the three method
  channels (`cortex/haptics` unchanged, `cortex/launch`, `cortex/widget`). The widget works with
  the Flutter engine dead and never reads `FlutterSecureStorage` or `FlutterSharedPreferences`;
  the token stays where it is and `/health` is unauthenticated.
- **Two one-way seams in Dart.** `LaunchSource` wraps `cortex/launch` (`initialTab` request and
  `openTab` callback); `WidgetBridge` wraps `cortex/widget` (`setPairing`, `setMascotState`,
  `setHealth`). Both swallow `MissingPluginException`/`PlatformException`, so tests and a build
  without the channel keep working. Payloads are built by pure `WidgetWire` functions so a test
  can assert their shape without constructing a channel.
- **One publisher for presence.** `WidgetPresenceController` listens to `pairingProvider`,
  `chatProvider` (through the moved `presenceState` mapping) and `healthProvider`, and pushes the
  changed field on startup and on every change; unpair pushes `setPairing(null)`, which clears
  the server-derived snapshot state on the native side.
- **Two health records, newest whole record wins (L-013).** Dart pushes `app_health_*` from
  `healthProvider`; the native refresh writes `widget_health_*`. The namespaces are disjoint,
  each record is written whole in one `SharedPreferences.edit().commit()`, and
  `WidgetSnapshot.effectiveHealth` returns the record with the greater `checked_at` (exact tie →
  the widget record) without mixing fields.
- **Refresh is one bounded request.** `CortexWidgetProvider` renders the snapshot synchronously
  in `onUpdate`, and schedules `refreshIfPaired` through `goAsync()` plus a single-thread executor
  when paired. A single-flight flag ignores a concurrent trigger; `WidgetHealthClient.fetch`
  performs one `GET <baseUrl>/health` with 10 s connect/read timeouts, no `Authorization` header,
  no retries and `disconnect()` in `finally`; every failure becomes `offline` with the attempt
  time. `ACTION_REFRESH` is an explicit, package-scoped immutable `PendingIntent`; the body tap
  is the plain launcher intent. `updatePeriodMillis = 0`: no timed poll.
- **Launch routing is navigation only.** Static shortcuts encode `cortex://tab/<id>`; the mapping
  `chat|goals|status → HomeTab` lives in `tabs.dart`. `LaunchController` answers `initialTab`
  once, handles `openTab` from `onNewIntent`, ignores unknown/missing ids, and holds the pending
  tab while unpaired; once `pairingProvider` has a value and the shell is shown, it selects the
  pending tab once. `New chat` selects Chat and never creates a session or clears a conversation.
- **Fitness guards in Dart, in the existing CI job.** `architecture_boundaries_test.dart` pins
  the module map, allowed edges, acyclicity, the thin design kernel, channels only under
  `lib/src/platform/`, and injected fakes in the feature tests. `widget_boundary_test.dart`,
  `widget_resources_test.dart` and `widget_controller_test.dart` pin the token boundary, the
  snapshot schema, resource/shortcut declarations, token parity and the transport behaviour
  through the Dart seams.

## Call stack

```diff
 CortexApp.build (mobile/lib/app.dart) — MODIFIED
+  watch launchControllerProvider            # installs the shortcut listener, consumes initialTab
+  watch widgetPresenceControllerProvider    # installs pairing/presence/health listeners

 Launcher shortcut tap (Android)
-  MainActivity.configureFlutterEngine (cortex/haptics only) — MODIFIED
+  MainActivity.configureFlutterEngine
+    pendingTab = LaunchIntents.tabIdFrom(intent)
+    MethodChannel("cortex/launch").setMethodCallHandler
+      "initialTab" -> result.success(pendingTab); pendingTab = null
+    WidgetChannel(applicationContext, messenger).attach()
+  MainActivity.onNewIntent — NEW override
+    LaunchIntents.tabIdFrom(intent)?.let { launchChannel?.invokeMethod("openTab", it) }
+  MainActivity.cleanUpFlutterEngine — MODIFIED
+    launchChannel.setMethodCallHandler(null); widgetChannel.detach()
+  LaunchController.build
+    LaunchSource.setTabHandler(_onOpenTab)
+    _consumeInitialTab -> LaunchSource.initialTab() -> _request(id)
+    listen(pairingProvider) -> paired ? _applyPending() : keep pending
+  LaunchController._request
+    homeTabFromShortcutId(id) -> HomeTab?        # tabs.dart
+    null -> ignore; paired -> tabProvider.select(tab); unpaired -> state.pending = id
+  LaunchController._applyPending
+    pending -> tabProvider.select(homeTabFromShortcutId(pending)); clear pending

 Widget snapshot publish (Dart -> native)
 WidgetPresenceController (new, wired by CortexApp.build)
+  pairing listener -> WidgetBridge.setPairing(baseUrl?)
+  chat listener -> presenceState(chatState) -> WidgetBridge.setMascotState(state)
+  health listener -> AsyncData -> WidgetBridge.setHealth(WidgetHealth)
                     AsyncError -> WidgetBridge.setHealth(offline, at: now)
                     AsyncLoading -> skip (keep previous)
 SystemWidgetBridge -> WidgetWire.{pairing,mascot,health} -> MethodChannel("cortex/widget")
 WidgetChannel.onMethodCall (Kotlin)
   setPairing   -> WidgetSnapshot.setBaseUrl / clearServerState -> CortexWidgetProvider.updateAll
   setMascotState -> validate -> WidgetSnapshot.setMascotState -> updateAll
   setHealth    -> validate -> WidgetSnapshot.setAppHealth -> updateAll

 Widget render and refresh (Kotlin)
 CortexWidgetProvider.onUpdate
   renderWidgets(context, appWidgetIds)          # synchronous snapshot render
 CortexWidgetProvider.onReceive
   ACTION_REFRESH | ACTION_APPWIDGET_UPDATE
+    val pending = goAsync()
+    executor.execute { try { refreshIfPaired(context) } finally { pending.finish() } }
   super.onReceive(...)                          # renders on system update
+  CortexWidgetProvider.refreshIfPaired
+    WidgetSnapshot.read().baseUrl == null -> renderWidgets(Not paired); return
+    singleFlight.compareAndSet(false, true) == false -> return
+    WidgetHealthClient.fetch(baseUrl)
+      HTTP GET <baseUrl>/health (no Authorization, 10 s timeouts, no retry)
+      WidgetHealthClient.parseHealth(body, now) -> healthy | unhealthy | offline
+    WidgetSnapshot.setWidgetHealth(result)
+    renderWidgets(context)
+  CortexWidgetProvider.renderWidgets
+    state = WidgetSnapshot.read()
+    health = WidgetSnapshot.effectiveHealth(state.appHealth, state.widgetHealth)
+    statusText / secondaryText / ringFor / mascotFor -> RemoteViews
+    AppWidgetManager.updateAppWidget(id, views)
+    refreshIntent / bodyIntent -> PendingIntent (immutable)
```

## File tree

```diff
 docs
+├── design/mobile-home-widget.md                 # NEW — this program design
+└── models/mobile-home-widget.md                 # NEW (phase 6) — as-built feature model
 mobile/lib
~├── app.dart                                     # MODIFIED — watch launch and widget controllers
~├── src/state/tabs.dart                          # MODIFIED — HomeTab mapping from shortcut id
~├── src/state/providers.dart                     # MODIFIED — launchSourceProvider, widgetBridgeProvider
~├── src/state/presence.dart                      # NEW — presenceState mapping moved from UI
+├── src/platform/launch_source.dart              # NEW — LaunchSource seam + SystemLaunchSource
+├── src/platform/widget_bridge.dart              # NEW — WidgetBridge seam, WidgetHealth, WidgetWire
+├── src/state/launch_controller.dart             # NEW — initial/warm route and pending tab
+├── src/state/widget_presence.dart               # NEW — WidgetPresenceController publisher
~├── src/ui/presence_mascot.dart                  # MODIFIED — imports presenceState from state/
 mobile/android/app/src/main
~├── AndroidManifest.xml                          # MODIFIED — shortcuts meta-data, widget receiver
~├── kotlin/com/cortex/cortex_mobile/MainActivity.kt   # MODIFIED — launch + widget channels, onNewIntent
+├── kotlin/com/cortex/cortex_mobile/LaunchIntents.kt  # NEW — cortex://tab/<id> parser
+├── kotlin/com/cortex/cortex_mobile/WidgetChannel.kt  # NEW — cortex/widget handler
+├── kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt # NEW — cortex_widget store and model
+├── kotlin/com/cortex/cortex_mobile/WidgetHealthClient.kt # NEW — one GET /health + parse
+├── kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt # NEW — receiver, render, refresh
+├── res/xml/shortcuts.xml                        # NEW — New chat / Goals / Status
+├── res/xml/cortex_widget_info.xml               # NEW — updatePeriodMillis=0, 110 dp min, layout
+├── res/layout/cortex_widget.xml                 # NEW — mascot, status, secondary, refresh target
+├── res/values/strings.xml                       # NEW — shortcut labels, widget strings
+├── res/values/cortex_widget_tokens.xml          # NEW — dark token mirror (colours, sizes, type)
+├── res/drawable/cortex_widget_ring_{idle,thinking,acting,error}.xml # NEW — oval ring drawables
+└── res/drawable-nodpi/cortex_widget_mascot{,_thinking}.png # NEW — 256 px copies of app assets
 mobile/test
+├── architecture_boundaries_test.dart            # NEW — module map, edges, cycles, shared kernel, seams
+├── widget_controller_test.dart                  # NEW — launch routing, publisher, unpair
+├── widget_boundary_test.dart                    # NEW — token boundary, store schema, refresh guards
+├── widget_resources_test.dart                   # NEW — shortcut/widget resources + token parity
~└── mascot_test.dart                             # MODIFIED — import presenceState from state/presence.dart
```


## Premises

- **Premise**: `MainActivity` is `singleTop` and has no `onNewIntent` today, so shortcut intents
  reach a cold `onCreate` and a warm `onNewIntent`.
  - verdict: confirmed
  - evidence: `mobile/android/app/src/main/AndroidManifest.xml:14` (`android:launchMode="singleTop"`),
    `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:7-24` (only
    `configureFlutterEngine`, no `onNewIntent`).
- **Premise**: `presenceState` lives only in the UI layer and its move touches one UI import and
  one test import.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/presence_mascot.dart:15` definition and `:37` use;
    `mobile/test/mascot_test.dart:151,158,176,183` the only other uses
    (`grep -rn presenceState mobile/lib mobile/test` returns those six lines).
- **Premise**: `HomeTab` has four values and `tabProvider` defaults to Chat; no shortcut-id
  mapping exists.
  - verdict: confirmed
  - evidence: `mobile/lib/src/state/tabs.dart:9` `enum HomeTab { chat, sessions, goals, status }`,
    `:12` `tabProvider`, `:18` `HomeTab build() => HomeTab.chat;`; no `homeTabFromShortcutId`
    exists in `lib/`.
- **Premise**: `GET /health` is mounted before the protected routes, has no auth dependency and
  returns `status` (`healthy`/`unhealthy`) and `version`.
  - verdict: confirmed
  - evidence: `src/cortex/api/main.py:100` `app.include_router(health_router)` before
    `# Protected routes` at `:106`; `src/cortex/api/routes/health.py:28` `async def health_check`;
    `src/cortex/api/schemas.py:206-212` `HealthResponse` (`status`, `components`, `version`,
    `timestamp`).
- **Premise**: the pairing token lives only in keystore-backed storage and the URL in plain
  preferences, so a widget that reads its own `cortex_widget` file needs no token access.
  - verdict: confirmed
  - evidence: `mobile/lib/src/storage/pairing_store.dart:66-67` (`cortex.base_url`,
    `cortex.token`), `:84-85` (`prefs.setString` URL, `_secure.write` token); phase 1 premises
    P3/P6/P7/P8 measured `FlutterSecureStorage` as AES-GCM in its own prefs file and
    `FlutterSharedPreferences` as the plain file.
- **Premise**: `healthProvider` is an `AsyncNotifierProvider` whose value and error states are
  observable by a listener, and `HomeShell` already refreshes it on resume; no new app network
  path is needed to push app health to the widget.
  - verdict: confirmed
  - evidence: `mobile/lib/src/state/providers.dart:81-93` (`healthProvider`,
    `HealthController.build/refresh`), `mobile/lib/src/ui/home_shell.dart:41-47`
    (`didChangeAppLifecycleState` refreshes health on resume).
- **Premise**: the app decides paired-vs-pairing in `CortexApp.build`, so holding the pending tab
  on `pairingProvider` lands on it once the shell replaces `PairingScreen`.
  - verdict: confirmed
  - evidence: `mobile/lib/app.dart:21-31` (`pairingProvider` → `PairingScreen` or `HomeShell`).
- **Premise**: a Dart test can read repository files outside `lib/` (Python source, Android
  resources) and the existing `flutter test` CI job runs such source-scan guards.
  - verdict: confirmed
  - evidence: `mobile/test/consent_options_test.dart:1-35` reads `../src/cortex/shared/access.py`;
    `mobile/test/design_system_test.dart:30-39` scans `lib/`;
    `.github/workflows/ci.yml:123-165` runs `flutter analyze`, `flutter test` and
    `flutter build apk --release` in the `mobile` job.
- **Premise**: the native widget can be built with platform APIs only and adds no dependency to
  `pubspec.yaml` or Gradle.
  - verdict: confirmed
  - evidence: `mobile/pubspec.yaml:35-40` lists `http`, `flutter_riverpod`,
    `flutter_secure_storage`, `shared_preferences`, `url_launcher`;
    `mobile/android/app/build.gradle.kts` declares no `implementation(` line (phase 1 P14 = 0);
    `AppWidgetProvider`, `RemoteViews`, `HttpURLConnection`, `org.json` and `SharedPreferences`
    are Android SDK APIs.
- **Premise**: the widget is a pure consumer of the shipped `/health` route; no server change is
  required.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-home-widget.md` § System Architecture, premises P4/P5;
    `src/cortex/api/main.py:100`; no route/schema file is in the file tree above.

## Type signatures

The feature changes no Python function, so the repository's `guards/check_design.py` (which
indexes `def` in Python only) sees no Python signature to compare; the Dart and Kotlin shapes
below are the contract, and the `json design` block carries them with the file tree and call
stack. The call contracts and their four exits are tabulated in the following section.

### Dart (`mobile/lib/`)

```dart
// mobile/lib/src/state/tabs.dart — ADDED
HomeTab? homeTabFromShortcutId(String? id);   // 'chat' | 'goals' | 'status' -> HomeTab, else null

// mobile/lib/src/state/presence.dart — MOVED from ui/presence_mascot.dart (same body)
MascotState presenceState(ChatState chat);

// mobile/lib/src/platform/launch_source.dart — NEW
abstract interface class LaunchSource {
  Future<String?> initialTab();
  void setTabHandler(void Function(String tabId)? handler);
}
class SystemLaunchSource implements LaunchSource {
  const SystemLaunchSource();
  static const MethodChannel channel = MethodChannel('cortex/launch');
  @override Future<String?> initialTab();
  @override void setTabHandler(void Function(String tabId)? handler);
}

// mobile/lib/src/state/launch_controller.dart — NEW
class LaunchState {
  const LaunchState({this.pending});
  final String? pending;
}
final NotifierProvider<LaunchController, LaunchState> launchControllerProvider;
class LaunchController extends Notifier<LaunchState> {
  @override LaunchState build();
  Future<void> _consumeInitialTab();
  void _request(String? id);
  void _onOpenTab(String id);
  void _applyPending();
}

// mobile/lib/src/platform/widget_bridge.dart — NEW
enum WidgetHealthStatus { healthy, unhealthy, offline }
class WidgetHealth {
  const WidgetHealth({required this.status, this.version, required this.at});
  final WidgetHealthStatus status;
  final String? version;
  final DateTime at;
}
abstract interface class WidgetBridge {
  Future<void> setPairing(String? baseUrl);
  Future<void> setMascotState(MascotState state);
  Future<void> setHealth(WidgetHealth health);
}
class SystemWidgetBridge implements WidgetBridge {
  const SystemWidgetBridge();
  static const MethodChannel channel = MethodChannel('cortex/widget');
  @override Future<void> setPairing(String? baseUrl);
  @override Future<void> setMascotState(MascotState state);
  @override Future<void> setHealth(WidgetHealth health);
}
abstract final class WidgetWire {
  static Map<String, Object?> pairing(String? baseUrl);
  static Map<String, Object?> mascot(MascotState state);
  static Map<String, Object?> health(WidgetHealth health);
}

// mobile/lib/src/state/widget_presence.dart — NEW
final Provider<WidgetPresenceController> widgetPresenceControllerProvider;
class WidgetPresenceController {
  WidgetPresenceController(Ref ref);
  void _publishPairing(AsyncValue<Pairing?> pairing);
  void _publishMascot(ChatState chat);
  void _publishHealth(AsyncValue<Health> health);
}

// mobile/lib/src/state/providers.dart — ADDED
final Provider<LaunchSource> launchSourceProvider;   // SystemLaunchSource
final Provider<WidgetBridge> widgetBridgeProvider;   // SystemWidgetBridge

// mobile/lib/app.dart — MODIFIED build body
// watches launchControllerProvider and widgetPresenceControllerProvider; signatures unchanged.
```

### Kotlin (`mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/`)

```kotlin
// MainActivity.kt — MODIFIED
class MainActivity : FlutterActivity() {
    private var pendingTab: String? = null
    private var launchChannel: MethodChannel? = null
    private var widgetChannel: WidgetChannel? = null
    override fun configureFlutterEngine(flutterEngine: FlutterEngine)
    override fun onNewIntent(intent: Intent)
    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine)
}

// LaunchIntents.kt — NEW
object LaunchIntents {
    const val SCHEME = "cortex"
    const val HOST_TAB = "tab"
    private val TAB_IDS = setOf("chat", "goals", "status")
    fun tabIdFrom(intent: Intent?): String?
}

// WidgetChannel.kt — NEW
class WidgetChannel(
    private val context: Context,
    messenger: BinaryMessenger,
) : MethodChannel.MethodCallHandler {
    val channel: MethodChannel
    private val snapshot: WidgetSnapshot
    fun attach()
    fun detach()
    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result)
    private fun pair(call: MethodCall, result: MethodChannel.Result)
    private fun mascot(call: MethodCall, result: MethodChannel.Result)
    private fun health(call: MethodCall, result: MethodChannel.Result)
    companion object {
        const val CHANNEL = "cortex/widget"
    }
}

// WidgetSnapshot.kt — NEW
class WidgetSnapshot(context: Context) {
    enum class HealthStatus(val wire: String) {
        HEALTHY("healthy"), UNHEALTHY("unhealthy"), OFFLINE("offline");
        companion object { fun fromWire(value: String): HealthStatus? }
    }
    data class WidgetHealth(val status: HealthStatus, val version: String?, val checkedAt: Long)
    data class WidgetState(
        val baseUrl: String?,
        val mascotState: String,
        val appHealth: WidgetHealth?,
        val widgetHealth: WidgetHealth?,
    )
    fun setBaseUrl(baseUrl: String)
    fun setMascotState(state: String): Boolean
    fun setAppHealth(health: WidgetHealth)
    fun setWidgetHealth(health: WidgetHealth)
    fun clearServerState()
    fun read(): WidgetState
    private fun writeHealth(
        statusKey: String,
        versionKey: String,
        checkedAtKey: String,
        health: WidgetHealth,
    ): Boolean
    private fun readHealth(prefix: String): WidgetHealth?
    companion object {
        const val PREFS_NAME = "cortex_widget"
        const val KEY_BASE_URL = "base_url"
        const val KEY_MASCOT_STATE = "mascot_state"
        const val PREFIX_APP_HEALTH = "app_health_"
        const val KEY_APP_HEALTH_STATUS = PREFIX_APP_HEALTH + "status"
        const val KEY_APP_HEALTH_VERSION = PREFIX_APP_HEALTH + "version"
        const val KEY_APP_HEALTH_CHECKED_AT = PREFIX_APP_HEALTH + "checked_at"
        const val PREFIX_WIDGET_HEALTH = "widget_health_"
        const val KEY_WIDGET_HEALTH_STATUS = PREFIX_WIDGET_HEALTH + "status"
        const val KEY_WIDGET_HEALTH_VERSION = PREFIX_WIDGET_HEALTH + "version"
        const val KEY_WIDGET_HEALTH_CHECKED_AT = PREFIX_WIDGET_HEALTH + "checked_at"
        const val DEFAULT_MASCOT_STATE = "idle"
        val MASCOT_STATES = setOf("idle", "thinking", "acting", "error")
        private val LOCK = Any()
        fun effectiveHealth(app: WidgetHealth?, widget: WidgetHealth?): WidgetHealth?
    }
}

// WidgetHealthClient.kt — NEW
class WidgetHealthClient(
    private val connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,
    private val readTimeoutMs: Int = READ_TIMEOUT_MS,
) {
    fun fetch(baseUrl: String): WidgetSnapshot.WidgetHealth
    internal fun parseHealth(body: String, now: Long): WidgetSnapshot.WidgetHealth
    private fun offline(now: Long): WidgetSnapshot.WidgetHealth
    companion object {
        private const val TAG = "CortexWidget"
        private const val CONNECT_TIMEOUT_MS = 10_000
        private const val READ_TIMEOUT_MS = 10_000
        private const val HEALTH_PATH = "/health"
        private const val REQUEST_METHOD = "GET"
        private val HTTP_SUCCESS_RANGE = 200..299
    }
}

// CortexWidgetProvider.kt — NEW
class CortexWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray)
    override fun onReceive(context: Context, intent: Intent)
    companion object {
        const val ACTION_REFRESH = "com.cortex.cortex_mobile.action.REFRESH_WIDGET"
        fun updateAll(context: Context)
        internal fun refreshIfPaired(context: Context)
        internal fun renderWidgets(context: Context, ids: IntArray? = null)
        internal fun statusText(context: Context, state: WidgetSnapshot.WidgetState, refreshing: Boolean): String
        internal fun statusColor(state: WidgetSnapshot.WidgetState, refreshing: Boolean): Int
        internal fun secondaryText(context: Context, state: WidgetSnapshot.WidgetState): String
        internal fun formatTime(context: Context, epochMs: Long): String
        internal fun mascotFor(mascotState: String): Int
        internal fun ringFor(mascotState: String): Int
        internal fun semanticsFor(context: Context, mascotState: String): String
        fun refreshIntent(context: Context): PendingIntent
        fun bodyIntent(context: Context): PendingIntent
        private fun buildViews(context: Context, state: WidgetSnapshot.WidgetState): RemoteViews
    }
}
```

## Contracts and exits

All four exit kinds are declared for every new or modified call in the call stack. `handled_at`
names the function/branch that dispatches the exit; external calls carry a `residual` below.

| Site → callee | returns (handled_at) | absent (handled_at) | raises (handled_at) | effect |
|---|---|---|---|---|
| `MainActivity.configureFlutterEngine` → `LaunchIntents.tabIdFrom` | `String?` — stored in `pendingTab` | null for no/foreign/unknown URI → `pendingTab = null`, default Chat (`LaunchController._request`) | none (pure URI parse) — caught in `MainActivity.configureFlutterEngine` | none |
| `MainActivity.onNewIntent` → `cortex/launch.openTab` | `void` — `launchChannel.invokeMethod("openTab", tab)` | null tab → no call; no Dart handler → `notImplemented` reply ignored (`CortexWidgetProvider` unrelated) | platform channel errors are swallowed by the `MethodChannel` reply path (`MainActivity.onNewIntent`) | delivers the warm tab to Dart |
| `LaunchController._consumeInitialTab` → `SystemLaunchSource.initialTab` | `Future<String?>` — passed to `_request` | null when no pending shortcut or no channel; `_request(null)` returns (`LaunchController._request`) | `MissingPluginException`/`PlatformException` caught in `SystemLaunchSource.initialTab` → null | one `initialTab` request |
| `LaunchController._request` → `homeTabFromShortcutId` | `HomeTab?` — known id selects `tabProvider` if paired, else stores `pending` (`LaunchController._request`) | null → return, tab unchanged (`LaunchController._request`) | none (pure switch) — no catch needed | none (or a tab selection) |
| `LaunchController._applyPending` → `tabProvider.notifier.select` | `void` — selection applied once, pending cleared (`LaunchController._applyPending`) | no pending → return; unknown id → cleared and ignored (`LaunchController._applyPending`) | none (Riverpod notifier call) — `_applyPending` runs only while mounted | selects the tab after pairing |
| `LaunchController._onOpenTab` → `_request` | `void` — routed to `_request` (`LaunchController._onOpenTab`) | empty/unknown id → `_request` ignores (`LaunchController._request`) | none — `setTabHandler` callback wraps `_onOpenTab` | pending or selection |
| `CortexApp.build` → `LaunchController.build` | `LaunchState` — provider watched, controller alive (`CortexApp.build`) | provider always constructs; no initial tab is not an error | none — build sets listener and starts `_consumeInitialTab`; channel errors caught in seam | registers shortcut listener |
| `CortexApp.build` → `WidgetPresenceController` | controller instance — provider watched (`CortexApp.build`) | always constructed; no pairing yet is `setPairing(null)` on AsyncData null (`WidgetPresenceController._publishPairing`) | listener errors caught inside each `_publish*` call (`WidgetPresenceController._publishPairing/_publishMascot/_publishHealth`) | registers presence/health listeners |
| `WidgetPresenceController._publishPairing` → `WidgetBridge.setPairing` | `Future<void>` — pushed on startup/save/unpair (`_publishPairing`) | `AsyncLoading` without value → skipped (keeps snapshot); `null` value → `setPairing(null)` clearing server state (`_publishPairing`) | `MissingPluginException`/`PlatformException` caught in `SystemWidgetBridge.setPairing` | writes `base_url`/clears records |
| `WidgetPresenceController._publishMascot` → `WidgetBridge.setMascotState` | `Future<void>` — pushed on every `ChatState` change (`_publishMascot`) | `presenceState` always returns a state (no turns → idle) (`presenceState`) | `MissingPluginException`/`PlatformException` caught in `SystemWidgetBridge.setMascotState` | writes `mascot_state` |
| `WidgetPresenceController._publishHealth` → `WidgetBridge.setHealth` | `Future<void>` — pushed for `AsyncData` and `AsyncError` (`_publishHealth`) | `AsyncLoading` without value/error → skipped (`_publishHealth`) | `MissingPluginException`/`PlatformException` caught in `SystemWidgetBridge.setHealth` | writes `app_health_*` |
| `SystemWidgetBridge` → `WidgetWire.*` → `cortex/widget` | `Future<void>` per call (seam ignores return) | channel absent → caught, no-op (`SystemWidgetBridge`) | `PlatformException`/`MissingPluginException` caught in `SystemWidgetBridge`; native invalid payload returns `PlatformException(INVALID_ARGUMENT)` | channel call |
| `WidgetChannel.onMethodCall` → `WidgetSnapshot.setBaseUrl` / `clearServerState` | `void` — non-null URL stored then `CortexWidgetProvider.updateAll` (`WidgetChannel.pair`) | `setPairing(null)` → `clearServerState` one commit (`WidgetSnapshot.clearServerState`) | invalid/absent `baseUrl` → `result.error("INVALID_ARGUMENT")`, snapshot unchanged (`WidgetChannel.pair`) | writes `base_url`; clears records |
| `WidgetChannel.onMethodCall` → `WidgetSnapshot.setMascotState` | `Boolean` — true stored, then `updateAll` (`WidgetChannel.mascot`) | unknown enum value → `INVALID_ARGUMENT`, snapshot unchanged (`WidgetChannel.mascot`) | none after validation — `setMascotState` returns false on unknown (`WidgetSnapshot.setMascotState`) | writes `mascot_state` |
| `WidgetChannel.onMethodCall` → `WidgetSnapshot.setAppHealth` | `void` — record stored, then `updateAll` (`WidgetChannel.health`) | missing/invalid status or `at` → `INVALID_ARGUMENT`, snapshot unchanged (`WidgetChannel.health`) | none after validation — `FormatException`/`JSONException` not involved (`WidgetChannel.health`) | writes `app_health_*` |
| `CortexWidgetProvider.onReceive` → `goAsync` worker `refreshIfPaired` | `void` — worker runs and calls `finish()` (`CortexWidgetProvider.onReceive`) | action not `ACTION_REFRESH`/`ACTION_APPWIDGET_UPDATE` or no base URL → no worker/request; renders Not paired (`refreshIfPaired`) | every exception caught in worker and logged, `finish()` in `finally` (`CortexWidgetProvider.onReceive`) | may trigger one fetch |
| `CortexWidgetProvider.refreshIfPaired` → `WidgetHealthClient.fetch` | `WidgetSnapshot.WidgetHealth` — stored via `setWidgetHealth`, then `renderWidgets` (`refreshIfPaired`) | single-flight already held or base URL null → no call (`refreshIfPaired`) | single-flight reset in `finally`; `fetch` converts all failures to `offline` (`WidgetHealthClient.fetch`) | one HTTP GET |
| `WidgetHealthClient.fetch` → `parseHealth` | `WidgetHealth` (healthy/unhealthy/offline) — returned to `refreshIfPaired` (`WidgetHealthClient.fetch`) | missing/invalid `status` → `offline` (`parseHealth`) | `JSONException`, `IOException`, timeout, malformed URL caught in `fetch` → `offline` (`WidgetHealthClient.fetch`) | none (external GET) |
| `WidgetSnapshot.effectiveHealth` → app/widget records | `WidgetHealth?` — newer `checked_at`; tie → widget (`WidgetSnapshot.effectiveHealth`) | both null → null → `Not checked` (`renderWidgets`/`statusText`) | none (pure comparison) — no catch needed | none |
| `CortexWidgetProvider.renderWidgets` → `RemoteViews`/`AppWidgetManager` | `void` — all widget ids updated (`renderWidgets`) | no widget ids → no-op (`renderWidgets`); unpaired hides refresh (`renderWidgets`) | `RemoteViews`/binding errors caught per widget and logged (`renderWidgets`) | updates home screen |
| `CortexWidgetProvider.statusText` / `secondaryText` / `ringFor` / `mascotFor` | deterministic strings / resource ids (`statusText`, `secondaryText`, `ringFor`, `mascotFor`) | null health → `Not checked`; empty version → omit `v` prefix (`secondaryText`); unknown mascot string → idle defaults (`ringFor`/`mascotFor`) | none (pure mapping; checked parameters) — no catch needed | none |
| `CortexWidgetProvider.refreshIntent` / `bodyIntent` | immutable `PendingIntent` (`refreshIntent`, `bodyIntent`) | no widget context → not called (`renderWidgets` only reaches intents when building a view) | none (`FLAG_UPDATE_CURRENT or FLAG_IMMUTABLE`) | explicit refresh broadcast / app launch |
| `WidgetSnapshot` writes → `SharedPreferences.edit().commit()` | `Boolean` — true committed; logged (`WidgetSnapshot.setBaseUrl/setMascotState/setAppHealth/setWidgetHealth/clearServerState`) | prefs file absent → defaults (`read`); `clearServerState` on empty store is idempotent (`clearServerState`); `setWidgetHealth` with no `base_url` writes nothing (`synchronized(LOCK)` in `setWidgetHealth`) | `ClassCastException`/I/O error caught in `WidgetSnapshot.read` → defaults, logged (`WidgetSnapshot.read`) | persists snapshot in one commit per operation under one shared companion `LOCK`, so a refresh cannot leave `widget_health_*` after unpair |

### Frontier residual

- **MethodChannel (`cortex/launch`, `cortex/widget`)**: Dart seams catch `MissingPluginException`
  and `PlatformException` and become no-ops (`initialTab` → null, setters → nothing); native
  unknown methods return `notImplemented`; invalid payloads return `PlatformException` and leave
  the snapshot unchanged. A missing Dart `openTab` handler receives `notImplemented` on the
  native reply, which is ignored.
- **`HttpURLConnection` / `GET <baseUrl>/health`**: `MalformedURLException`, connect/read
  timeouts (10 s each), any `IOException`, non-2xx, or `JSONException`/wrong JSON types are
  converted to `offline` at `System.currentTimeMillis()`; the connection is disconnected in a
  `finally`; there is no retry and no `Authorization` header. Anything outside that set that
  escapes the worker is caught and logged in `CortexWidgetProvider.refreshIfPaired`'s caller,
  and `PendingResult.finish()` always runs.
- **Android storage (`cortex_widget`)**: `SharedPreferences` failures (rare disk/`commit()`
  false) are logged and the previous committed snapshot remains the source for the next render;
  `clearServerState` is a single commit and idempotent, so a retried/duplicated unpair leaves
  no health records either way.
- **`RemoteViews` / `AppWidgetManager`**: a missing widget id is a no-op; a render error for one
  widget is logged and skipped, never thrown through the receiver; the launcher's own process
  death/re-add is handled by the next `onUpdate` render.
- **Launcher intents**: missing or foreign URI scheme/host/path → `tabIdFrom` returns null and
  the app opens on its default tab; no exception escapes `MainActivity`.
- **Process death of the Flutter app**: the widget renders the last committed snapshot; it does
  not claim live loop state until the next app push or refresh.

## Tests (the exits above are the list)

- `mobile/test/architecture_boundaries_test.dart` — module map matches `mobile/lib/` areas;
  only allowed area edges; no cycles; `lib/design` imports no module; `MethodChannel` only under
  `lib/src/platform/`; feature tests inject fakes (no `SystemLaunchSource`/`SystemWidgetBridge`/
  real `MethodChannel` in tests).
- `mobile/test/widget_controller_test.dart` — shortcuts map to their tabs cold/warm; unknown and
  missing ids ignored; unpaired start waits for pairing then applies the pending tab once;
  `New chat` never calls `createSession` or clears `chatProvider`; publisher pushes pairing,
  mascot states and health values (value/error/loading); unpair pushes `setPairing(null)` and no
  token ever appears in a bridge call.
- `mobile/test/widget_boundary_test.dart` — token boundary (payloads, `WidgetWire` serialization,
  Kotlin sources/resources contain no token/secure-storage/Authorization); `cortex_widget` owned
  exclusively by the native widget module; disjoint `app_health_*`/`widget_health_*` keys and
  one-whole-record writes; `effectiveHealth` latest-record rule; refresh bounded/single-flight/
  unauthenticated/no-retry source guards; `/health` route unauthenticated (reads Python route
  source); Dart never touches `cortex_widget` prefs; Kotlin never reads Dart stores.
- `mobile/test/widget_resources_test.dart` — three shortcut ids/labels/URIs and manifest
  meta-data; widget receiver/info (`updatePeriodMillis = 0`, 110 dp minimums); every widget
  state has a string label and token colour; widget token XML equals `tokens.dart` dark values
  and mascot pose/ring mapping equals `MascotState`; two widget PNGs with PNG signature and
  256 px long edge; 48 dp refresh target.
- `mobile/test/mascot_test.dart` — import updated for the moved `presenceState`; existing
  behaviour remains green.
- Commands: `cd mobile && flutter analyze && flutter test && flutter build apk --release` stay
  green with no new dependency; each new fitness contract is proven red with a control violation
  in a scratch change before it is kept.

## Decision — native AppWidgetProvider with method channels and a device-local snapshot store

- **Choice**: a native Kotlin `AppWidgetProvider`/`RemoteViews` renders the widget from the
  app-internal `cortex_widget` SharedPreferences file; Dart talks to it and to the launcher
  through `cortex/widget` and `cortex/launch` method channels. No Flutter plugin, Gradle
  dependency or server endpoint is added; the widget-only data is base URL, mascot state and two
  health records, and the pairing token is never read by the widget path.
- **Alternatives rejected**: `home_widget` plugin — adds a dependency and a background Dart
  isolate per refresh, owns the storage layout, and still needs native layout resources;
  WorkManager/periodic refresh — adds a dependency and the polling loop the issue forbids; a
  Flutter-engine background task for refresh — starts the engine for one request; a widget that
  reads the token or `FlutterSecureStorage` — copies the credential out of the keystore and is
  unnecessary because `/health` is unauthenticated.
- **Consequences**: the widget renders with the Flutter engine dead; the native module gains the
  `cortex_widget` file and four small Kotlin classes, guarded by source/resource tests; the
  snapshot is a last-known cache (not live server state); `pubspec.yaml` and
  `android/app/build.gradle.kts` stay unchanged.
- **Owner sign-off**: 2026-12-28 — "Approva piani, review suggerito (Recommended)" (approved plan:
  launcher shortcuts and a home-screen presence widget, token stays keystore-backed, tap-to-refresh,
  no server change).

## Decision — separate app and widget health records; the newest whole record wins

- **Choice**: Dart's `setHealth` push writes `app_health_*` and the widget's own refresh writes
  `widget_health_*`; the two namespaces never share a key, each record is written whole with
  `checked_at` in one commit, and `WidgetSnapshot.effectiveHealth` renders the whole record with
  the greater `checked_at` (exact tie → the widget record). Unpair clears both records and
  `base_url` in one commit while keeping `mascot_state`.
- **Alternatives rejected**: one shared `health_*` pair written by both Dart and native — two
  actors racing on the same keys, an older app result could overwrite a newer refresh and a
  status could be paired with another source's version; Dart-only health — the widget cannot
  refresh when the app is not running; native-only health — the app's own `/health` result would
  not reach the widget until a tap.
- **Consequences**: the renderer is deterministic and never mixes records; the store has nine
  small keys rather than five; the `setHealth` channel method and phase-1 UI contract are
  unchanged; L-013 (separate before serializing) is respected while the single store serializes
  each commit.
- **Owner sign-off**: 2026-12-28 — "Approva piani, review suggerito (Recommended)" (approved plan:
  the widget shows the last `/health` answer or `offline`, refreshed by tap with no polling loop).

## Decision — shortcuts navigate only; an unpaired launch holds its pending tab

- **Choice**: the three static shortcuts use explicit `cortex://tab/<chat|goals|status>` intents
  to the existing `singleTop` `MainActivity`; `tabs.dart` owns the id → `HomeTab` mapping and
  `LaunchController` consumes `initialTab` once and `openTab` on warm `onNewIntent`. Unknown or
  missing ids leave the tab unchanged; `New chat` selects Chat only (no session POST, no
  conversation clear); an unpaired start opens `PairingScreen` and applies the pending tab once
  after pairing is saved.
- **Alternatives rejected**: a `BROWSABLE` deep-link scheme — a second externally reachable
  surface with no second consumer; having `New chat` POST `/sessions` or call `clear()` — a
  launcher gesture mutating or racing an active turn; dropping the intent while unpaired — the
  shortcut would be dead on first run; passing an initial tab only to `HomeShell`'s constructor
  — misses a warm `onNewIntent` and the pairing transition without rebuilding the shell.
- **Consequences**: launcher gestures are side-effect free navigation; the shortcut intent and
  channel payload are contract pinned by tests; a warm tap switches tabs in place; the pending
  tab is consumed once and never re-applied on resume.
- **Owner sign-off**: 2026-12-28 — "Approva piani, review suggerito (Recommended)" (approved plan:
  New chat/Goals/Status shortcuts landing on their tab, `New chat` as navigation).

## External fixtures

None. The widget's only external system is the existing unauthenticated `GET /health` route,
whose contract is read from the route/schema source by tests and exercised with synthetic JSON
in `WidgetHealthClient.parseHealth` tests; no captured external sample or fixture file is used.

## JSON design

```json design
{
  "feature": "mobile-home-widget",
  "note": "No Python function is added or changed; guards/check_design.py indexes Python defs only, so this block carries the Dart/Kotlin signatures, call stack and file tree, and the four-exit contracts are tabulated in the document",
  "call_stack": {
    "name": "CortexApp.build",
    "note": "mobile/lib/app.dart — MODIFIED",
    "children": [
      {"name": "LaunchController.build", "note": "installs LaunchSource handler, consumes initialTab, listens to pairing", "children": [
        {"name": "LaunchIntents.tabIdFrom", "note": "Kotlin pure URI parser", "children": []},
        {"name": "homeTabFromShortcutId", "note": "tabs.dart mapping", "children": []}
      ]},
      {"name": "WidgetPresenceController", "note": "pairing/presence/health listeners", "children": [
        {"name": "presenceState", "note": "moved to state/presence.dart", "children": []},
        {"name": "SystemWidgetBridge", "note": "cortex/widget channel via WidgetWire payloads", "children": [
          {"name": "WidgetChannel.onMethodCall", "note": "Kotlin handler", "children": [
            {"name": "WidgetSnapshot.setBaseUrl", "note": "non-null base URL; null routes to clearServerState", "children": []},
            {"name": "WidgetSnapshot.setMascotState", "note": "whole state write", "children": []},
            {"name": "WidgetSnapshot.setAppHealth", "note": "app_health record", "children": []}
          ]},
          {"name": "CortexWidgetProvider.updateAll", "note": "re-render RemoteViews", "children": []}
        ]}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "docs/design/mobile-home-widget.md", "note": "this program design"},
    {"kind": "add", "path": "docs/models/mobile-home-widget.md", "note": "as-built model (phase 6)"},
    {"kind": "mod", "path": "mobile/lib/app.dart", "note": "watch launch and widget controllers"},
    {"kind": "mod", "path": "mobile/lib/src/state/tabs.dart", "note": "homeTabFromShortcutId mapping"},
    {"kind": "mod", "path": "mobile/lib/src/state/providers.dart", "note": "launchSourceProvider and widgetBridgeProvider"},
    {"kind": "add", "path": "mobile/lib/src/state/presence.dart", "note": "presenceState moved from ui/presence_mascot.dart"},
    {"kind": "add", "path": "mobile/lib/src/platform/launch_source.dart", "note": "LaunchSource seam + SystemLaunchSource"},
    {"kind": "add", "path": "mobile/lib/src/platform/widget_bridge.dart", "note": "WidgetBridge seam, WidgetHealth, WidgetWire"},
    {"kind": "add", "path": "mobile/lib/src/state/launch_controller.dart", "note": "initial/warm route + pending tab"},
    {"kind": "add", "path": "mobile/lib/src/state/widget_presence.dart", "note": "WidgetPresenceController publisher"},
    {"kind": "mod", "path": "mobile/lib/src/ui/presence_mascot.dart", "note": "import presenceState from state/"},
    {"kind": "mod", "path": "mobile/android/app/src/main/AndroidManifest.xml", "note": "shortcuts meta-data and widget receiver"},
    {"kind": "mod", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt", "note": "launch and widget channels, onNewIntent"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/LaunchIntents.kt", "note": "cortex://tab/<id> parser"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetChannel.kt", "note": "cortex/widget handler"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt", "note": "cortex_widget store and model"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetHealthClient.kt", "note": "single GET /health + parse"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt", "note": "receiver, render, refresh"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/xml/shortcuts.xml", "note": "New chat / Goals / Status"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/xml/cortex_widget_info.xml", "note": "updatePeriodMillis=0, 110 dp min, layout"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/layout/cortex_widget.xml", "note": "mascot, status, secondary, refresh target"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/values/strings.xml", "note": "shortcut labels and widget strings"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/values/cortex_widget_tokens.xml", "note": "dark token mirror"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable/cortex_widget_ring_idle.xml", "note": "oval ring drawable"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable/cortex_widget_ring_thinking.xml", "note": "oval ring drawable"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable/cortex_widget_ring_acting.xml", "note": "oval ring drawable"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable/cortex_widget_ring_error.xml", "note": "oval ring drawable"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable-nodpi/cortex_widget_mascot.png", "note": "256 px copy of app resting asset"},
    {"kind": "add", "path": "mobile/android/app/src/main/res/drawable-nodpi/cortex_widget_mascot_thinking.png", "note": "256 px copy of app thinking asset"},
    {"kind": "add", "path": "mobile/test/architecture_boundaries_test.dart", "note": "module map, edges, cycles, shared kernel, seams"},
    {"kind": "add", "path": "mobile/test/widget_controller_test.dart", "note": "launch routing, publisher, unpair"},
    {"kind": "add", "path": "mobile/test/widget_boundary_test.dart", "note": "token boundary, store schema, refresh guards"},
    {"kind": "add", "path": "mobile/test/widget_resources_test.dart", "note": "resources and token parity"},
    {"kind": "mod", "path": "mobile/test/mascot_test.dart", "note": "import presenceState from state/presence.dart"}
  ],
  "signatures": [
    {"module": "mobile/lib/src/state/tabs.dart", "language": "dart", "code": "HomeTab? homeTabFromShortcutId(String? id)"},
    {"module": "mobile/lib/src/state/presence.dart", "language": "dart", "code": "MascotState presenceState(ChatState chat)"},
    {"module": "mobile/lib/src/platform/launch_source.dart", "language": "dart", "code": "abstract interface class LaunchSource {\n  Future<String?> initialTab();\n  void setTabHandler(void Function(String tabId)? handler);\n}\n\nclass SystemLaunchSource implements LaunchSource {\n  const SystemLaunchSource();\n  static const MethodChannel channel = MethodChannel('cortex/launch');\n  @override Future<String?> initialTab();\n  @override void setTabHandler(void Function(String tabId)? handler);\n}"},
    {"module": "mobile/lib/src/state/launch_controller.dart", "language": "dart", "code": "class LaunchState {\n  const LaunchState({this.pending});\n  final String? pending;\n}\n\nfinal NotifierProvider<LaunchController, LaunchState> launchControllerProvider;\n\nclass LaunchController extends Notifier<LaunchState> {\n  @override LaunchState build();\n  Future<void> _consumeInitialTab();\n  void _request(String? id);\n  void _onOpenTab(String id);\n  void _applyPending();\n}"},
    {"module": "mobile/lib/src/platform/widget_bridge.dart", "language": "dart", "code": "enum WidgetHealthStatus { healthy, unhealthy, offline }\n\nclass WidgetHealth {\n  const WidgetHealth({required this.status, this.version, required this.at});\n  final WidgetHealthStatus status;\n  final String? version;\n  final DateTime at;\n}\n\nabstract interface class WidgetBridge {\n  Future<void> setPairing(String? baseUrl);\n  Future<void> setMascotState(MascotState state);\n  Future<void> setHealth(WidgetHealth health);\n}\n\nclass SystemWidgetBridge implements WidgetBridge {\n  const SystemWidgetBridge();\n  static const MethodChannel channel = MethodChannel('cortex/widget');\n  @override Future<void> setPairing(String? baseUrl);\n  @override Future<void> setMascotState(MascotState state);\n  @override Future<void> setHealth(WidgetHealth health);\n}\n\nabstract final class WidgetWire {\n  static Map<String, Object?> pairing(String? baseUrl);\n  static Map<String, Object?> mascot(MascotState state);\n  static Map<String, Object?> health(WidgetHealth health);\n}"},
    {"module": "mobile/lib/src/state/widget_presence.dart", "language": "dart", "code": "final Provider<WidgetPresenceController> widgetPresenceControllerProvider;\n\nclass WidgetPresenceController {\n  WidgetPresenceController(Ref ref);\n  void _publishPairing(AsyncValue<Pairing?> pairing);\n  void _publishMascot(ChatState chat);\n  void _publishHealth(AsyncValue<Health> health);\n}"},
    {"module": "mobile/lib/src/state/providers.dart", "language": "dart", "code": "final Provider<LaunchSource> launchSourceProvider;\nfinal Provider<WidgetBridge> widgetBridgeProvider;"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt", "language": "kotlin", "code": "class MainActivity : FlutterActivity() {\n    private var pendingTab: String? = null\n    private var launchChannel: MethodChannel? = null\n    private var widgetChannel: WidgetChannel? = null\n    override fun configureFlutterEngine(flutterEngine: FlutterEngine)\n    override fun onNewIntent(intent: Intent)\n    override fun cleanUpFlutterEngine(flutterEngine: FlutterEngine)\n}"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/LaunchIntents.kt", "language": "kotlin", "code": "object LaunchIntents {\n    const val SCHEME = \"cortex\"\n    const val HOST_TAB = \"tab\"\n    private val TAB_IDS = setOf(\"chat\", \"goals\", \"status\")\n    fun tabIdFrom(intent: Intent?): String?\n}"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetChannel.kt", "language": "kotlin", "code": "class WidgetChannel(\n    private val context: Context,\n    messenger: BinaryMessenger,\n) : MethodChannel.MethodCallHandler {\n    val channel: MethodChannel\n    private val snapshot: WidgetSnapshot\n    fun attach()\n    fun detach()\n    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result)\n    private fun pair(call: MethodCall, result: MethodChannel.Result)\n    private fun mascot(call: MethodCall, result: MethodChannel.Result)\n    private fun health(call: MethodCall, result: MethodChannel.Result)\n    companion object {\n        const val CHANNEL = \"cortex/widget\"\n    }\n}"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetSnapshot.kt", "language": "kotlin", "code": "class WidgetSnapshot(context: Context) {\n    enum class HealthStatus(val wire: String) {\n        HEALTHY(\"healthy\"), UNHEALTHY(\"unhealthy\"), OFFLINE(\"offline\");\n        companion object { fun fromWire(value: String): HealthStatus? }\n    }\n    data class WidgetHealth(val status: HealthStatus, val version: String?, val checkedAt: Long)\n    data class WidgetState(\n        val baseUrl: String?,\n        val mascotState: String,\n        val appHealth: WidgetHealth?,\n        val widgetHealth: WidgetHealth?,\n    )\n    fun setBaseUrl(baseUrl: String)\n    fun setMascotState(state: String): Boolean\n    fun setAppHealth(health: WidgetHealth)\n    fun setWidgetHealth(health: WidgetHealth)\n    fun clearServerState()\n    fun read(): WidgetState\n    private fun writeHealth(\n        statusKey: String,\n        versionKey: String,\n        checkedAtKey: String,\n        health: WidgetHealth,\n    ): Boolean\n    private fun readHealth(prefix: String): WidgetHealth?\n    companion object {\n        const val PREFS_NAME = \"cortex_widget\"\n        const val KEY_BASE_URL = \"base_url\"\n        const val KEY_MASCOT_STATE = \"mascot_state\"\n        const val PREFIX_APP_HEALTH = \"app_health_\"\n        const val KEY_APP_HEALTH_STATUS = PREFIX_APP_HEALTH + \"status\"\n        const val KEY_APP_HEALTH_VERSION = PREFIX_APP_HEALTH + \"version\"\n        const val KEY_APP_HEALTH_CHECKED_AT = PREFIX_APP_HEALTH + \"checked_at\"\n        const val PREFIX_WIDGET_HEALTH = \"widget_health_\"\n        const val KEY_WIDGET_HEALTH_STATUS = PREFIX_WIDGET_HEALTH + \"status\"\n        const val KEY_WIDGET_HEALTH_VERSION = PREFIX_WIDGET_HEALTH + \"version\"\n        const val KEY_WIDGET_HEALTH_CHECKED_AT = PREFIX_WIDGET_HEALTH + \"checked_at\"\n        const val DEFAULT_MASCOT_STATE = \"idle\"\n        val MASCOT_STATES = setOf(\"idle\", \"thinking\", \"acting\", \"error\")\n        private val LOCK = Any()\n        fun effectiveHealth(app: WidgetHealth?, widget: WidgetHealth?): WidgetHealth?\n    }\n}"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/WidgetHealthClient.kt", "language": "kotlin", "code": "class WidgetHealthClient(\n    private val connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,\n    private val readTimeoutMs: Int = READ_TIMEOUT_MS,\n) {\n    fun fetch(baseUrl: String): WidgetSnapshot.WidgetHealth\n    internal fun parseHealth(body: String, now: Long): WidgetSnapshot.WidgetHealth\n    private fun offline(now: Long): WidgetSnapshot.WidgetHealth\n    companion object {\n        private const val TAG = \"CortexWidget\"\n        private const val CONNECT_TIMEOUT_MS = 10_000\n        private const val READ_TIMEOUT_MS = 10_000\n        private const val HEALTH_PATH = \"/health\"\n        private const val REQUEST_METHOD = \"GET\"\n        private val HTTP_SUCCESS_RANGE = 200..299\n    }\n}"},
    {"module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt", "language": "kotlin", "code": "class CortexWidgetProvider : AppWidgetProvider() {\n    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray)\n    override fun onReceive(context: Context, intent: Intent)\n    companion object {\n        const val ACTION_REFRESH = \"com.cortex.cortex_mobile.action.REFRESH_WIDGET\"\n        fun updateAll(context: Context)\n        internal fun refreshIfPaired(context: Context)\n        internal fun renderWidgets(context: Context, ids: IntArray? = null)\n        internal fun statusText(context: Context, state: WidgetSnapshot.WidgetState, refreshing: Boolean): String\n        internal fun statusColor(state: WidgetSnapshot.WidgetState, refreshing: Boolean): Int\n        internal fun secondaryText(context: Context, state: WidgetSnapshot.WidgetState): String\n        internal fun formatTime(context: Context, epochMs: Long): String\n        internal fun mascotFor(mascotState: String): Int\n        internal fun ringFor(mascotState: String): Int\n        internal fun semanticsFor(context: Context, mascotState: String): String\n        fun refreshIntent(context: Context): PendingIntent\n        fun bodyIntent(context: Context): PendingIntent\n        private fun buildViews(context: Context, state: WidgetSnapshot.WidgetState): RemoteViews\n    }\n}"}
  ]
}
```
