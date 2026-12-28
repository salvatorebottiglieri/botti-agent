# Program design — share text and links into Cortex

> Not a source of truth: the behaviour is specified by issue #252,
> `docs/specs/mobile-share-intent.md` (decisions D1–D14, product review, model) and
> `docs/adr/0032-flutter-mobile-client.md`. This file owns only the shapes for the change —
> call stacks, signatures, exits and the frontier — and expires when the implementation lands.

Feature: `mobile-share-intent` · Tracker: #252 · Branch: `feat-252-mobile-share-intent`

## Why

An Android user who is reading a page, a chat message or a note cannot send it to Cortex: the app
has one entry point (`MAIN`/`LAUNCHER`), its activity never reads the intent that launched it, and
the composer's text is widget-local. One tracer-bullet ticket (#252) delivers the whole slice: the
`ACTION_SEND` + `text/plain` filter on the activity, a pending share held natively and drained
over a method channel, a pure Dart gate, the pending-share state, the composer prefill (with the
Chat tab selected and the ended/idle conversation giving way to a fresh one), the pairing notice,
and the tests. Nothing on the server changes.

## Shape

- **One new channel, no new dependency.** `cortex/share`, method `takeSharedContent`, shaped
  exactly like the shipped `cortex/haptics`: a `SharePlatform` interface, a `SystemSharePlatform`
  implementation that answers `null` on `MissingPluginException`/`PlatformException`, and a
  provider overridden by a fake in widget tests (D1).
- **Native holds the pending share; Dart drains it (pull, not push).** `MainActivity` keeps one
  private `pendingShare`, set from the launch intent in `configureFlutterEngine` and replaced in
  `onNewIntent`; `takeSharedContent` answers the payload and clears the field, so a share is
  delivered once (D3). `pendingShare` is a `Map<String, String?>?` of `mimeType` and `text` lifted
  from `intent.type` and `EXTRA_TEXT` (D2).
- **One pure gate.** `sharedTextOf(Map<Object?, Object?>?) -> String?` accepts a mime type that
  starts with `text/plain` and a non-blank text, and returns the text verbatim; everything else is
  `null`. No trimming, no joining, no `EXTRA_SUBJECT` (D2).
- **One pending slot, one consumer.** `pendingShareProvider` (a `NotifierProvider<String?>`) is
  written by `drain()` and cleared by `take()`. `ChatScreen` is its only consumer: it listens,
  applies the text to the composer's `TextEditingController`, puts the cursor at the end, selects
  the Chat tab, and — when the open session is `ended` or `idle` — calls `ChatController.clear()`
  first so the composer exists at all (D6–D8). The pairing screen only *watches* the provider for
  its notice; it never takes (D10).
- **One app-level drain.** The new `ShareIntake` widget wraps the pairing-or-shell decision in
  `CortexApp` and drains at start and on every `AppLifecycleState.resumed` (it hosts the lifecycle
  observer that today lives only in `HomeShell`, which exists only when paired) (D3).
- **Never auto-send.** Nothing in this path calls `ChatController.send`; sending stays reachable
  only from the Send button and the keyboard's submit (D9).
- **No new permission, no new dependency, no server change.** `INTERNET` stays the only permission;
  `pubspec.yaml` is untouched; `src/` is untouched (D12, D13).

## Call stack

Client (Dart, `mobile/lib/`):

```diff
 CortexApp.build (mobile/lib/app.dart) — MODIFIED
+  ShareIntake(child: home)                          # the pairing-or-shell decision, wrapped
     ShareIntake.initState (mobile/lib/src/ui/share_intake.dart) — NEW
+      WidgetsBinding.instance.addObserver(this)
+      _drain()                                       # ref.read(pendingShareProvider.notifier).drain()
~      didChangeAppLifecycleState(state)              # resumed -> _drain()
         PendingShareController.drain() — NEW
~          sharePlatformProvider (SystemSharePlatform)
+            SystemSharePlatform.takeSharedContent()  # cortex/share -> takeSharedContent
+          sharedTextOf(payload)                      # the pure gate
+          state = accepted text                      # a null answer leaves the state unchanged

 ChatScreen (mobile/lib/src/ui/chat/chat_screen.dart) — MODIFIED
~  _ChatScreenState.initState()
+      ref.listenManual(pendingShareProvider, ...)    # consume when a share arrives later
+      WidgetsBinding.instance.addPostFrameCallback((_) => _consumeShare())
~  _ChatScreenState._consumeShare() — NEW
+      final text = ref.read(pendingShareProvider.notifier).take()   # null -> return, untouched
+      if (text != null) _applySharedText(text)
~  _ChatScreenState._applySharedText(text) — NEW
+      if (chat.ended || chat.sessionState == 'idle') ref.read(chatProvider.notifier).clear()
+      _composer.value = TextEditingValue(text: text, selection: collapsed(text.length))
+      ref.read(tabProvider.notifier).select(HomeTab.chat)
       # never ref.read(chatProvider.notifier).send(...)

 PairingScreen.build (mobile/lib/src/ui/pairing_screen.dart) — MODIFIED
+  _PairingScreenState._waitingNotice() — NEW
+      ref.watch(pendingShareProvider) != null ? const CortexBanner(message: ..., tone: BannerTone.info) : null
       # the banner sits above the mascot; the pairing fields, the test and Pair are unchanged
```

Android component (Kotlin, `mobile/android/`):

```diff
 MainActivity : FlutterActivity (MainActivity.kt) — MODIFIED
+  private var pendingShare: Map<String, String?>? = null
~  configureFlutterEngine(flutterEngine) — MODIFIED
+      pendingShare = shareFrom(intent)               # cold start: the share IS the launch intent
+      registerShareChannel(flutterEngine)
+  onNewIntent(intent: Intent) — NEW override
+      super.onNewIntent(intent)
+      pendingShare = shareFrom(intent)               # singleTop: a running app receives the share
+  shareFrom(intent: Intent?): Map<String, String?>? — NEW
+      null unless intent.action == Intent.ACTION_SEND
+      mapOf("mimeType" to intent.type, "text" to intent.getStringExtra(Intent.EXTRA_TEXT))
+  registerShareChannel(flutterEngine: FlutterEngine) — NEW
+      MethodChannel(..., "cortex/share").setMethodCallHandler { call, result ->
+          "takeSharedContent" -> { result.success(pendingShare); pendingShare = null }
+          else -> result.notImplemented()
+      }
```

AndroidManifest (`mobile/android/app/src/main/AndroidManifest.xml`) — MODIFIED: one more
`<intent-filter>` on `MainActivity` (`ACTION_SEND` + `CATEGORY_DEFAULT` +
`<data android:mimeType="text/plain"/>`). Nothing else in the manifest changes.

## File tree

```diff
 mobile
 ├── lib
 │   ├── app.dart                                   # MODIFIED — wrap home in ShareIntake
 │   ├── src
 │   │   ├── platform
 │   │   │   └── share_intent.dart                  # NEW — SharePlatform, SystemSharePlatform, sharedTextOf
 │   │   ├── state
 │   │   │   └── share.dart                         # NEW — sharePlatformProvider, pendingShareProvider
 │   │   └── ui
 │   │       ├── share_intake.dart                  # NEW — the start/resume drain widget
 │   │       ├── pairing_screen.dart                # MODIFIED — the waiting notice
 │   │       └── chat
 │   │           └── chat_screen.dart               # MODIFIED — composer consume/apply
 │   ├── android/app/src/main/AndroidManifest.xml   # MODIFIED — ACTION_SEND text/plain filter
 │   └── android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt   # MODIFIED — pending share + channel
 ├── test
 │   ├── share_intent_test.dart                     # NEW — pure gate + the real channel contract
 │   ├── share_prefill_test.dart                    # NEW — widget tests at the CortexApp seam
 │   ├── android_manifest_test.dart                 # NEW — manifest pin
 │   └── support/fakes.dart                         # MODIFIED — FakeSharePlatform
 docs
 ├── specs/mobile-app.md                            # MODIFIED — share-sheet entry + Not done line
 └── models/mobile-share-intent.md                  # NEW (phase 6) — as-built feature model
```

## Premises

- **Premise**: `CortexApp.build` chooses one `home` widget for `MaterialApp` and declares no named
  routes, so wrapping that widget in one `ShareIntake` is the whole app-level hook.
  - verdict: confirmed
  - evidence: `mobile/lib/app.dart:21-40` (`home = ...; MaterialApp(..., home: home)`).
- **Premise**: `ChatScreen` is mounted whenever the app is paired — all four tabs live in one
  `IndexedStack` — so the composer's listener runs whichever tab is on screen.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/home_shell.dart:55-62`.
- **Premise**: the composer's text lives in a widget-local `TextEditingController`, so the widget is
  the only place a share can be written.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/chat/chat_screen.dart:25`.
- **Premise**: the ended and idle states hide the composer behind `_EndedBar` / `_IdleBar`, and
  `ChatController.clear()` returns the screen to an empty conversation with the composer visible.
  - verdict: confirmed
  - evidence: `mobile/lib/src/ui/chat/chat_screen.dart:166-176`, `mobile/lib/src/state/chat_controller.dart:136`,
    `mobile/lib/src/state/chat_state.dart:297-304`.
- **Premise**: `CortexBanner` has an `info` tone and a const constructor, so the waiting notice needs
  no new component.
  - verdict: confirmed
  - evidence: `mobile/lib/design/components.dart:250-259`.
- **Premise**: a `MethodChannel` wrapper with a `MissingPluginException` fallback and an injectable
  platform interface is already the app's pattern.
  - verdict: confirmed
  - evidence: `mobile/lib/src/platform/haptics.dart:26-45`; the fake at
    `mobile/test/support/fakes.dart:216-226`.
- **Premise**: `FlutterActivity.onNewIntent` is `protected` and overridable, so a `singleTop`
  activity can capture a share delivered while it is running.
  - verdict: confirmed
  - evidence: `$FLUTTER_ROOT/engine/src/flutter/shell/platform/android/io/flutter/embedding/android/FlutterActivity.java:931`.
- **Premise**: the design-system guard scans every `lib/` file outside `lib/design/` for raw
  construction numbers, so the new widget code must take every spacing/radius from `CortexSpace` /
  `CortexRadius`.
  - verdict: confirmed
  - evidence: `mobile/test/design_system_test.dart:30-51, 134-165`.
- **Premise**: widget tests pump `CortexApp` with provider overrides, so a fake `SharePlatform`
  injected through a provider is the test seam (and `TestDefaultBinaryMessengerBinding` mocks the
  real channel for the contract test).
  - verdict: confirmed
  - evidence: `mobile/test/pairing_test.dart:20-42`.
- **Premise**: `ChatController.send` is the only path that opens a turn stream, and nothing calls it
  but the Send button and the keyboard's submit — so "never auto-send" is a property of the new path
  not calling it.
  - verdict: confirmed
  - evidence: `mobile/lib/src/state/chat_controller.dart:67,151`, `mobile/lib/src/ui/chat/chat_screen.dart:67-70`.
- **Premise**: the Android module has no test source set, so the Kotlin half cannot be covered by a
  test in this repo.
  - verdict: confirmed
  - evidence: `ls mobile/android/app/src` → `debug main profile`.
- **Premise**: a test can read the repo's own manifest as text, as `consent_options_test.dart`
  already reads the Python source.
  - verdict: confirmed
  - evidence: `mobile/test/consent_options_test.dart:25`.

## Type signatures

### Dart (`mobile/lib/`)

```dart
// mobile/lib/src/platform/share_intent.dart — NEW, pure Dart behind the seam
/// The one gate: a text/plain body, non-blank, returned verbatim; else null.
String? sharedTextOf(Map<Object?, Object?>? payload);

/// The pending share as Android saw it: {mimeType, text}.
abstract interface class SharePlatform {
  /// The pending share, drained once; null when there is none.
  Future<Map<Object?, Object?>?> takeSharedContent();
}

class SystemSharePlatform implements SharePlatform {
  const SystemSharePlatform();
  static const MethodChannel channel = MethodChannel('cortex/share');
  @override
  Future<Map<Object?, Object?>?> takeSharedContent();   // null on MissingPluginException / PlatformException
}

// mobile/lib/src/state/share.dart — NEW
final Provider<SharePlatform> sharePlatformProvider;          // overridden with a fake in widget tests
final NotifierProvider<PendingShareController, String?> pendingShareProvider;

class PendingShareController extends Notifier<String?> {
  @override
  String? build();                       // null
  Future<void> drain();                  // platform -> sharedTextOf -> state (never throws)
  String? take();                        // the pending text, cleared in the same call
}

// mobile/lib/src/ui/share_intake.dart — NEW
class ShareIntake extends ConsumerStatefulWidget {
  const ShareIntake({required this.child, super.key});
  final Widget child;
}
// _ShareIntakeState: initState() adds the observer and drains; dispose() removes it;
// didChangeAppLifecycleState(state) drains on AppLifecycleState.resumed; build() -> widget.child.

// mobile/lib/src/ui/chat/chat_screen.dart — MODIFIED (_ChatScreenState)
void _consumeShare();                    // take() -> null returns; else _applySharedText
void _applySharedText(String text);      // ended/idle -> clear(); composer value + end cursor; Chat tab

// mobile/lib/src/ui/pairing_screen.dart — MODIFIED (_PairingScreenState)
Widget? _waitingNotice();                // the info-tone CortexBanner while a share is pending, else null
```

Unchanged signatures this change calls (reference only): `ChatController.send(String message)`,
`ChatController.clear()` in `mobile/lib/src/state/chat_controller.dart`; `TabController.select(HomeTab)`
in `mobile/lib/src/state/tabs.dart`; `CortexBanner({required String message, BannerTone tone, ...})`
in `mobile/lib/design/components.dart`.

### Kotlin (`mobile/android/`)

```kotlin
// mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt — MODIFIED
class MainActivity : FlutterActivity() {
    private var pendingShare: Map<String, String?>? = null

    override fun configureFlutterEngine(flutterEngine: FlutterEngine)   // MODIFIED — launch share + channel
    override fun onNewIntent(intent: Intent)                            // NEW — singleTop: replace the pending share
    private fun shareFrom(intent: Intent?): Map<String, String?>?       // NEW — {mimeType, text} for ACTION_SEND
    private fun registerShareChannel(flutterEngine: FlutterEngine)      // NEW — cortex/share -> takeSharedContent
}
```

### Machine part

```json design
{
  "feature": "mobile-share-intent",
  "call_stack": {
    "name": "ShareIntake.drain",
    "note": "the Dart path from the share to the composer; the composer is the only consumer",
    "children": [
      {"name": "PendingShareController.drain", "note": "pendingShareProvider.drain()", "children": [
        {"name": "SystemSharePlatform.takeSharedContent", "note": "cortex/share -> takeSharedContent", "children": []},
        {"name": "sharedTextOf", "note": "the pure text/plain gate", "children": []}
      ]},
      {"name": "_ChatScreenState._consumeShare", "note": "listener + first frame", "children": [
        {"name": "PendingShareController.take", "note": "reads and clears the pending slot", "children": []},
        {"name": "_ChatScreenState._applySharedText", "note": "clear when ended/idle, composer value, Chat tab", "children": []}
      ]},
      {"name": "_PairingScreenState._waitingNotice", "note": "watches, never takes", "children": []},
      {"name": "MainActivity.registerShareChannel", "note": "answers takeSharedContent from pendingShare", "children": []},
      {"name": "MainActivity.onNewIntent", "note": "singleTop delivery", "children": [
        {"name": "MainActivity.shareFrom", "note": "{mimeType, text} or null", "children": []}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "mobile/lib/src/platform/share_intent.dart", "note": "SharePlatform, SystemSharePlatform, sharedTextOf"},
    {"kind": "add", "path": "mobile/lib/src/state/share.dart", "note": "sharePlatformProvider, PendingShareController, pendingShareProvider"},
    {"kind": "add", "path": "mobile/lib/src/ui/share_intake.dart", "note": "the start/resume drain widget"},
    {"kind": "mod", "path": "mobile/lib/app.dart", "note": "wrap the pairing-or-shell home in ShareIntake"},
    {"kind": "mod", "path": "mobile/lib/src/ui/chat/chat_screen.dart", "note": "consume and apply a pending share"},
    {"kind": "mod", "path": "mobile/lib/src/ui/pairing_screen.dart", "note": "the waiting notice"},
    {"kind": "mod", "path": "mobile/android/app/src/main/AndroidManifest.xml", "note": "ACTION_SEND + CATEGORY_DEFAULT + text/plain filter"},
    {"kind": "mod", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt", "note": "pendingShare, shareFrom, onNewIntent, cortex/share"},
    {"kind": "add", "path": "mobile/test/share_intent_test.dart", "note": "pure gate + the real channel contract"},
    {"kind": "add", "path": "mobile/test/share_prefill_test.dart", "note": "widget tests at the CortexApp seam"},
    {"kind": "add", "path": "mobile/test/android_manifest_test.dart", "note": "manifest pin"},
    {"kind": "mod", "path": "mobile/test/support/fakes.dart", "note": "FakeSharePlatform"},
    {"kind": "mod", "path": "docs/specs/mobile-app.md", "note": "share-sheet entry and Not done line"},
    {"kind": "add", "path": "docs/models/mobile-share-intent.md", "note": "as-built feature model (phase 6)"}
  ],
  "signatures": [
    {
      "module": "mobile/lib/src/platform/share_intent.dart",
      "language": "dart",
      "code": "String? sharedTextOf(Map<Object?, Object?>? payload);\n\nabstract interface class SharePlatform {\n  Future<Map<Object?, Object?>?> takeSharedContent();\n}\n\nclass SystemSharePlatform implements SharePlatform {\n  const SystemSharePlatform();\n  static const MethodChannel channel = MethodChannel('cortex/share');\n  @override\n  Future<Map<Object?, Object?>?> takeSharedContent();\n}"
    },
    {
      "module": "mobile/lib/src/state/share.dart",
      "language": "dart",
      "code": "final Provider<SharePlatform> sharePlatformProvider;\nfinal NotifierProvider<PendingShareController, String?> pendingShareProvider;\n\nclass PendingShareController extends Notifier<String?> {\n  @override\n  String? build();\n  Future<void> drain();\n  String? take();\n}"
    },
    {
      "module": "mobile/lib/src/ui/share_intake.dart",
      "language": "dart",
      "code": "class ShareIntake extends ConsumerStatefulWidget {\n  const ShareIntake({required this.child, super.key});\n  final Widget child;\n}"
    },
    {
      "module": "mobile/lib/src/ui/chat/chat_screen.dart",
      "language": "dart",
      "code": "class _ChatScreenState extends ConsumerState<ChatScreen> {\n  void _consumeShare();\n  void _applySharedText(String text);\n}"
    },
    {
      "module": "mobile/lib/src/ui/pairing_screen.dart",
      "language": "dart",
      "code": "class _PairingScreenState extends ConsumerState<PairingScreen> {\n  Widget? _waitingNotice();\n}"
    },
    {
      "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt",
      "language": "kotlin",
      "code": "class MainActivity : FlutterActivity() {\n    private var pendingShare: Map<String, String?>? = null\n    override fun configureFlutterEngine(flutterEngine: FlutterEngine)\n    override fun onNewIntent(intent: Intent)\n    private fun shareFrom(intent: Intent?): Map<String, String?>?\n    private fun registerShareChannel(flutterEngine: FlutterEngine)\n}"
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "mobile/lib/src/platform/share_intent.dart sharedTextOf", "kind": "add", "module": "mobile/lib/src/platform/share_intent.dart"},
      {"id": "mobile/lib/src/platform/share_intent.dart SystemSharePlatform takeSharedContent", "kind": "add", "module": "mobile/lib/src/platform/share_intent.dart"},
      {"id": "mobile/lib/src/state/share.dart PendingShareController drain", "kind": "add", "module": "mobile/lib/src/state/share.dart"},
      {"id": "mobile/lib/src/state/share.dart PendingShareController take", "kind": "add", "module": "mobile/lib/src/state/share.dart"},
      {"id": "mobile/lib/src/state/share.dart pendingShareProvider", "kind": "add", "module": "mobile/lib/src/state/share.dart"},
      {"id": "mobile/lib/src/ui/share_intake.dart ShareIntake drain", "kind": "add", "module": "mobile/lib/src/ui/share_intake.dart"},
      {"id": "mobile/lib/src/ui/chat/chat_screen.dart composer consumeShare", "kind": "add", "module": "mobile/lib/src/ui/chat/chat_screen.dart"},
      {"id": "mobile/lib/src/ui/chat/chat_screen.dart composer applySharedText", "kind": "add", "module": "mobile/lib/src/ui/chat/chat_screen.dart"},
      {"id": "mobile/lib/src/ui/pairing_screen.dart pairing waitingNotice", "kind": "add", "module": "mobile/lib/src/ui/pairing_screen.dart"},
      {"id": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity shareFrom", "kind": "add", "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt"},
      {"id": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity onNewIntent", "kind": "add", "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt"},
      {"id": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity registerShareChannel", "kind": "add", "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt"}
    ],
    "edges": [
      {"from": "mobile/lib/src/ui/share_intake.dart ShareIntake drain", "to": "mobile/lib/src/state/share.dart PendingShareController drain"},
      {"from": "mobile/lib/src/state/share.dart PendingShareController drain", "to": "mobile/lib/src/platform/share_intent.dart SystemSharePlatform takeSharedContent"},
      {"from": "mobile/lib/src/state/share.dart PendingShareController drain", "to": "mobile/lib/src/platform/share_intent.dart sharedTextOf"},
      {"from": "mobile/lib/src/state/share.dart PendingShareController drain", "to": "mobile/lib/src/state/share.dart pendingShareProvider"},
      {"from": "mobile/lib/src/ui/chat/chat_screen.dart composer consumeShare", "to": "mobile/lib/src/state/share.dart PendingShareController take"},
      {"from": "mobile/lib/src/state/share.dart PendingShareController take", "to": "mobile/lib/src/state/share.dart pendingShareProvider"},
      {"from": "mobile/lib/src/ui/chat/chat_screen.dart composer consumeShare", "to": "mobile/lib/src/ui/chat/chat_screen.dart composer applySharedText"},
      {"from": "mobile/lib/src/ui/pairing_screen.dart pairing waitingNotice", "to": "mobile/lib/src/state/share.dart pendingShareProvider"},
      {"from": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity onNewIntent", "to": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity shareFrom"}
    ]
  },
  "contracts": [
    {
      "site": "mobile/lib/src/ui/share_intake.dart ShareIntake drain",
      "callee": "mobile/lib/src/state/share.dart PendingShareController drain",
      "exits": [
        {"kind": "returns", "type": "the platform was asked once; an accepted text (or nothing) is now in the pending slot", "handled_at": "mobile/lib/src/ui/share_intake.dart: _drain() unawaited on initState and on resumed; drain never throws"},
        {"kind": "absent", "type": "widget not mounted (disposed before the answer) -> the read is skipped", "handled_at": "mobile/lib/src/ui/share_intake.dart: _drain() returns when !mounted"},
        {"kind": "raises", "type": "never — PendingShareController.drain catches every platform error", "handled_at": "mobile/lib/src/state/share.dart: drain wraps the platform read in try/catch and stores only on success"},
        {"kind": "effect", "type": "one pending slot write when the gate accepts a text", "handled_at": null}
      ],
      "residual": "The only exception this call could meet is a Riverpod disposed-ref error if the widget is torn down mid-read; the !mounted guard covers it and drain has no other throwing path."
    },
    {
      "site": "mobile/lib/src/state/share.dart PendingShareController drain",
      "callee": "mobile/lib/src/platform/share_intent.dart SystemSharePlatform takeSharedContent",
      "exits": [
        {"kind": "returns", "type": "Map<Object?, Object?>? — {mimeType, text} as the activity saw it, or null when nothing is pending", "handled_at": "mobile/lib/src/state/share.dart: drain passes the answer to sharedTextOf and stores the accepted text"},
        {"kind": "absent", "type": "null — nothing pending, the channel is missing (MissingPluginException), or the handler failed (PlatformException)", "handled_at": "mobile/lib/src/platform/share_intent.dart: SystemSharePlatform.takeSharedContent catches both and returns null"},
        {"kind": "raises", "type": "never — a non-Map answer is dropped by the gate", "handled_at": "mobile/lib/src/state/share.dart: drain treats any non-Map or thrown error as 'no share'"},
        {"kind": "effect", "type": "one platform call; the native pending share is cleared on the answer", "handled_at": null}
      ],
      "residual": "Platform-channel exceptions are MissingPluginException (no handler: widget tests, desktop) and PlatformException (handler failure); both are caught and read as 'no share'. Codec failures surface as PlatformException and are caught there too."
    },
    {
      "site": "mobile/lib/src/state/share.dart PendingShareController drain",
      "callee": "mobile/lib/src/platform/share_intent.dart sharedTextOf",
      "exits": [
        {"kind": "returns", "type": "String? — the shared text verbatim when mimeType starts with text/plain and the text is not blank; null otherwise", "handled_at": "mobile/lib/src/state/share.dart: a non-null text sets state, a null leaves state unchanged"},
        {"kind": "absent", "type": "null for a non-text/plain mimeType, a missing or non-String text, or whitespace-only text", "handled_at": "mobile/lib/src/platform/share_intent.dart: sharedTextOf returns null in each case"},
        {"kind": "raises", "type": "never — the gate reads the map with `is String` checks only", "handled_at": "mobile/lib/src/platform/share_intent.dart: sharedTextOf performs no casting that can throw"},
        {"kind": "effect", "type": "none (pure)", "handled_at": null}
      ],
      "residual": "sharedTextOf is pure over the decoded map: it reads only the `mimeType` and `text` keys, ignores every other key and has no I/O."
    },
    {
      "site": "mobile/lib/src/state/share.dart PendingShareController drain",
      "callee": "mobile/lib/src/state/share.dart pendingShareProvider",
      "exits": [
        {"kind": "returns", "type": "state holds the accepted text; the provider's listeners (ChatScreen, PairingScreen) rebuild", "handled_at": "mobile/lib/src/state/share.dart: state = text at the end of drain"},
        {"kind": "absent", "type": "gate answered null -> state is left exactly as it was (an earlier pending share is not cleared by an empty read)", "handled_at": "mobile/lib/src/state/share.dart: drain returns before assigning when the gate rejects"},
        {"kind": "raises", "type": "never from the assignment itself; a disposed notifier is skipped", "handled_at": "mobile/lib/src/state/share.dart: drain checks ref.mounted before assigning"},
        {"kind": "effect", "type": "one provider write per accepted share", "handled_at": null}
      ],
      "residual": "Riverpod raises only on a disposed ref; the ref.mounted guard precedes the write, so the assignment cannot escape."
    },
    {
      "site": "mobile/lib/src/ui/chat/chat_screen.dart composer consumeShare",
      "callee": "mobile/lib/src/state/share.dart PendingShareController take",
      "exits": [
        {"kind": "returns", "type": "String? — the pending text, with the slot cleared in the same call", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: _consumeShare hands a non-null text to _applySharedText"},
        {"kind": "absent", "type": "null when nothing is pending (the common case) -> the composer is left exactly as it was", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: _consumeShare returns on null without touching the field or the tab"},
        {"kind": "raises", "type": "never — take reads and clears in-memory state only", "handled_at": "mobile/lib/src/state/share.dart: take is a synchronous read-and-clear"},
        {"kind": "effect", "type": "the pending slot is emptied, so a second consume answers null", "handled_at": null}
      ],
      "residual": "take touches no I/O and cannot raise; consumeShare runs from a listener and a post-frame callback, both inside the widget's mounted window."
    },
    {
      "site": "mobile/lib/src/state/share.dart PendingShareController take",
      "callee": "mobile/lib/src/state/share.dart pendingShareProvider",
      "exits": [
        {"kind": "returns", "type": "String? — the value the slot held before the clear", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: _consumeShare applies a non-null answer"},
        {"kind": "absent", "type": "null when the slot is empty, and the state stays null", "handled_at": "mobile/lib/src/state/share.dart: take answers the state and clears it in one step"},
        {"kind": "raises", "type": "never", "handled_at": "mobile/lib/src/state/share.dart: take is a read plus an assignment to null"},
        {"kind": "effect", "type": "one provider write (state = null)", "handled_at": null}
      ],
      "residual": "No I/O and no throwing call; if the notifier is disposed the state is already gone with the provider."
    },
    {
      "site": "mobile/lib/src/ui/chat/chat_screen.dart composer consumeShare",
      "callee": "mobile/lib/src/ui/chat/chat_screen.dart composer applySharedText",
      "exits": [
        {"kind": "returns", "type": "the composer shows the text with the cursor at the end, on the Chat tab; an ended/idle conversation was cleared first; nothing was sent", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: _applySharedText sets _composer.value, selects HomeTab.chat and clears an ended/idle conversation"},
        {"kind": "absent", "type": "not called when the pending slot is empty — an empty read does not touch the draft", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: the null branch of _consumeShare"},
        {"kind": "raises", "type": "never — TextEditingValue assignment and provider calls cannot throw for a non-empty String", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart: _applySharedText has no I/O and no await"},
        {"kind": "effect", "type": "the composer field and selection change; an ended/idle conversation clears on screen (the server session is untouched); the Chat tab is selected", "handled_at": null}
      ],
      "residual": "The calls it makes are existing synchronous provider reads/writes (ChatController.clear, tabProvider.select); none performs I/O, and ChatController.send is deliberately not among them."
    },
    {
      "site": "mobile/lib/src/ui/pairing_screen.dart pairing waitingNotice",
      "callee": "mobile/lib/src/state/share.dart pendingShareProvider",
      "exits": [
        {"kind": "returns", "type": "Widget? — the info-tone CortexBanner while a share is pending, null otherwise", "handled_at": "mobile/lib/src/ui/pairing_screen.dart: _waitingNotice returns null or the banner, placed above the mascot"},
        {"kind": "absent", "type": "null — no pending share -> the pairing screen is exactly as it was", "handled_at": "mobile/lib/src/ui/pairing_screen.dart: build omits the notice when _waitingNotice answers null"},
        {"kind": "raises", "type": "never — a watched provider read cannot throw", "handled_at": "mobile/lib/src/ui/pairing_screen.dart: ref.watch inside _waitingNotice"},
        {"kind": "effect", "type": "none — the notice reads the pending share and never takes it", "handled_at": null}
      ],
      "residual": "The pairing screen only watches; PendingShareController.take is not reachable from it, so a banner rebuild cannot consume the share."
    },
    {
      "site": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity onNewIntent",
      "callee": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity shareFrom",
      "exits": [
        {"kind": "returns", "type": "pendingShare holds {mimeType, text} for the ACTION_SEND intent, or null for any other intent", "handled_at": "MainActivity.kt: onNewIntent waits for super.onNewIntent and assigns shareFrom(intent)"},
        {"kind": "absent", "type": "null — a non-ACTION_SEND intent or an intent without EXTRA_TEXT leaves a null pending share (the gate rejects it)", "handled_at": "MainActivity.kt: shareFrom returns null unless action == Intent.ACTION_SEND"},
        {"kind": "raises", "type": "never — intent.type and getStringExtra are null-safe platform getters", "handled_at": "MainActivity.kt: shareFrom uses getStringExtra and reads intent.type as String?"},
        {"kind": "effect", "type": "replaces the pending share; an earlier unconsumed share is dropped (last one wins)", "handled_at": null}
      ],
      "residual": "Android's Intent getters never throw for a missing extra; a malformed intent yields null fields, which the Dart gate rejects."
    },
    {
      "site": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt MainActivity registerShareChannel",
      "call": "MethodChannel 'cortex/share' on the Flutter engine's binary messenger: the Dart side's takeSharedContent call is answered with pendingShare and the field is cleared, any other method answers notImplemented",
      "exits": [
        {"kind": "returns", "type": "result.success(pendingShare) — the Map or null — and pendingShare is set to null in the same handler", "handled_at": "MainActivity.kt: the 'takeSharedContent' branch of the handler"},
        {"kind": "absent", "type": "no pending share -> result.success(null); an unknown method -> result.notImplemented(), which Dart sees as MissingPluginException", "handled_at": "MainActivity.kt: the else branch and SystemSharePlatform's MissingPluginException catch"},
        {"kind": "raises", "type": "never — the channel handler catches nothing because it calls no throwing API; a failure inside the codec surfaces as PlatformException on the Dart side", "handled_at": "mobile/lib/src/platform/share_intent.dart: takeSharedContent catches PlatformException and returns null"},
        {"kind": "effect", "type": "clears the native pending share on delivery (delivered exactly once)", "handled_at": null}
      ],
      "residual": "The Kotlin side has no Android test source set, so this handler is verified by the Dart channel-contract test (channel name, method, payload keys) and on a device only; a missing handler is answered null by SystemSharePlatform."
    },
    {
      "site": "mobile/lib/src/platform/share_intent.dart SystemSharePlatform takeSharedContent",
      "call": "MethodChannel('cortex/share').invokeMethod<Map>('takeSharedContent') against the Android activity",
      "exits": [
        {"kind": "returns", "type": "the decoded Map<Object?, Object?>? (mimeType, text) or null", "handled_at": "mobile/lib/src/state/share.dart: drain gates the payload through sharedTextOf"},
        {"kind": "absent", "type": "null — nothing pending, no handler (MissingPluginException: widget tests, desktop), or a failed handler (PlatformException)", "handled_at": "mobile/lib/src/platform/share_intent.dart: both exceptions are caught and answered null"},
        {"kind": "raises", "type": "never to the caller", "handled_at": "mobile/lib/src/platform/share_intent.dart: catch of MissingPluginException and PlatformException"},
        {"kind": "effect", "type": "one platform-channel round trip; the native side clears its pending share", "handled_at": null}
      ],
      "residual": "MethodChannel surfaces a missing handler as MissingPluginException and a handler exception as PlatformException; both are caught here. A codec type mismatch arrives as PlatformException too."
    }
  ]
}
```

## Decision — the share entry is an `ACTION_SEND` `text/plain` filter plus a pull-only `cortex/share` channel inside `mobile/`

- **Choice**: the Android entry point is one `ACTION_SEND` + `CATEGORY_DEFAULT` + `text/plain`
  intent-filter on the existing `MainActivity` (`launchMode="singleTop"`, `exported="true"`
  unchanged); the activity holds one pending `{mimeType, text}` payload and answers a Dart-initiated
  `cortex/share` → `takeSharedContent` call that clears it; Dart drains it at start and on resume,
  gates it to `text/plain` non-blank text verbatim, and puts it in the composer. No plugin, no new
  permission, no route, no field, no frame, no server change.
- **Alternatives rejected**: a share-intent plugin (`receive_sharing_intent`, `share_plus`) — a
  fifth dependency, its own delivery model and a plugin lifecycle the app does not control, for
  about twenty lines of Kotlin, and ADR-0032 keeps the dependency set to what the platform cannot
  do in the app's own component; a native-to-Dart push (`invokeMethod('shared')` on `onNewIntent`)
  — a second delivery path to keep in sync with the resume drain, for a case the resume already
  covers; accepting `text/*` or concatenating `EXTRA_SUBJECT` with `EXTRA_TEXT` — a body the user
  never reviewed, and a URL that no longer arrives intact; any server-side change — `POST
  /chat/stream` already carries the message.
- **Consequences**: the app gains one external entry surface (any app may hand it `text/plain`) and
  one external contract of its own (the intent-filter and the `cortex/share` payload), both pinned by
  tests; the Kotlin half has no automated test in this repo (no Android test source set) and is
  named as device-unverified; a share is lost if the process dies before the composer takes it; the
  dependency set and the server are unchanged.
- **Owner sign-off**: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"
  (approved phase plan and review level for the feature; the ticket's "What to build" is the
  owner's own text: "an `intent-filter` (`ACTION_SEND`, `text/plain`) on the activity" and "Keep it
  inside `mobile/`: no server change, no endpoint").

## External fixtures

None. The platform channel is faked through the internal `SharePlatform` seam plus a
`TestDefaultBinaryMessengerBinding` mock handler in one contract test; the manifest pin test reads
the repo's own `AndroidManifest.xml`. No external system's response or file is captured, so there
is no provenance entry to add to `tests/fixtures/PROVENANCE.md`.

## Tests (the exits above are the list)

- **Pure gate** (`mobile/test/share_intent_test.dart`): `sharedTextOf` accepts `text/plain` and
  `text/plain; charset=utf-8`, rejects `text/html`, `image/png`, a missing type, a null payload, a
  non-String text and whitespace-only text, and returns the text verbatim — a real URL with a query
  and a fragment is not trimmed, reordered or joined with a subject. The real channel: a
  `TestDefaultBinaryMessengerBinding` handler on `cortex/share` pins the channel name, the method
  `takeSharedContent` and the payload keys `mimeType`/`text`; a missing handler answers null; a
  `PlatformException` answers null.
- **Prefill** (`mobile/test/share_prefill_test.dart`, `CortexApp` with a fake `SharePlatform` and
  the existing `cortexApiProvider`/`pairingStoreProvider` overrides): a paired share fills the
  composer with the exact text, leaves the cursor at the end, enables Send, selects the Chat tab,
  creates no session and calls no `streamChat`; a blank or non-`text/plain` payload leaves the
  composer empty; an ended and an idle session each become an empty conversation with the composer
  prefilled (no resume, no create); a second share replaces the draft; a share during a streaming
  turn fills the field with Send disabled; unpaired shows the info-tone banner on the pairing
  screen and keeps the text pending, and pairing then hands it to the composer; the pairing screen
  never empties the pending slot on its own.
- **Manifest** (`mobile/test/android_manifest_test.dart`): reads `AndroidManifest.xml` and pins the
  `ACTION_SEND` filter with `CATEGORY_DEFAULT` and `mimeType="text/plain"` on `MainActivity`, plus
  `exported="true"` and `launchMode="singleTop"`, and that `INTERNET` is still the only permission.
- **Design system** (`mobile/test/design_system_test.dart`, unchanged): the new widget code keeps
  every spacing/radius a token, so the no-magic-numbers scan stays green.
- **Not covered** (named, per the spec): the Kotlin half (`shareFrom`, `onNewIntent`, the channel
  handler) — no Android test source set — is verified on a device only.
