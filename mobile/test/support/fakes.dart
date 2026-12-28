/// Test doubles shared by the widget tests: an API that answers from memory, a
/// pairing store that is a map, and haptics that count their pulses.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/platform/payload.dart';
import 'package:cortex_mobile/src/platform/haptics.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/presence.dart';
import 'package:cortex_mobile/src/platform/share_intent.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/platform/voice.dart';
import 'package:cortex_mobile/src/state/health_history.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/storage/push_subscription_store.dart';
import 'package:cortex_mobile/src/storage/theme_store.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

/// The pairing the Status and demo tests use.
const Pairing testPairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

/// The fixed observation time the health-history tests pass to `record`.
final DateTime testObservedAt = DateTime.utc(2026, 12, 28, 12, 30);

/// An in-memory `PairingStore`.
class MemoryPairingStore implements PairingStore {
  MemoryPairingStore([this._pairing]);

  Pairing? _pairing;

  Pairing? get pairing => _pairing;

  @override
  Future<Pairing?> load() async => _pairing;

  @override
  Future<void> save(Pairing pairing) async => _pairing = pairing;

  @override
  Future<void> clear() async => _pairing = null;
}

/// An in-memory `HistoryCache`.
class MemoryHistoryCache implements HistoryCache {
  MemoryHistoryCache([this._history]);

  CachedHistory? _history;
  int saves = 0;
  int clears = 0;

  CachedHistory? get history => _history;

  @override
  Future<CachedHistory?> load() async => _history;

  @override
  Future<void> save(CachedHistory history) async {
    _history = history;
    saves++;
  }

  @override
  Future<void> clear() async {
    _history = null;
    clears++;
  }
}

/// The API, answering from canned data and driven by the test for the stream.
class FakeCortexApi implements CortexApi {
  FakeCortexApi({
    this.session = const Session(id: 'session-1', state: 'active'),
    this.healthResponse = const Health(
      status: 'healthy',
      components: <String, HealthComponent>{
        'database': HealthComponent(name: 'database', status: 'healthy', latencyMs: 3.2),
        'llm': HealthComponent(name: 'llm', status: 'healthy', latencyMs: 0.4),
        'mqtt': HealthComponent(name: 'mqtt', status: 'unknown'),
      },
      version: '0.1.0',
    ),
    this.sessions = const <Session>[],
    this.goals = const <Goal>[],
    this.storedMessages = const <ChatMessage>[],
  });

  Session session;
  Health healthResponse;
  List<Session> sessions;
  List<Goal> goals;

  /// What `getSession` answers with: a reopened session's stored messages.
  List<ChatMessage> storedMessages;

  /// The messages and sessions the screen sent, in order.
  final List<String> sentMessages = <String>[];
  final List<String> sentSessions = <String>[];

  /// Set to fail the next session creation, to test the error path.
  CortexApiException? createSessionError;

  /// Set to fail session reads, to simulate being offline.
  CortexApiException? getSessionError;

  /// How many times each session call was made.
  int createSessionCalls = 0;
  int endSessionCalls = 0;
  int resumeSessionCalls = 0;

  /// Set to fail the sessions list, to simulate being offline.
  CortexApiException? listSessionsError;

  /// The push registrations seen, in order (upsert by endpoint keeps one row).
  final Map<String, PushSubscription> subscriptionsByEndpoint = <String, PushSubscription>{};
  final List<String> registeredEndpoints = <String>[];

  /// The subscription ids removed, in order.
  final List<String> removedSubscriptionIds = <String>[];

  /// Set to fail the next subscription registration / removal.
  CortexApiException? registerSubscriptionError;
  CortexApiException? removeSubscriptionError;

  /// What `pendingConsent` answers with; null is the 404 (none pending).
  PendingConsent? pendingConsentResponse;

  /// Set to fail the pending-consent read.
  CortexApiException? pendingConsentError;

  /// The minion list `listMinions` answers with.
  List<Minion> minions = const <Minion>[];

  /// The minion detail `getMinion` answers with; null falls back to [minions].
  Minion? minionDetail;

  /// Set to fail the minions list.
  CortexApiException? minionsError;

  /// Set to fail the minion detail read.
  CortexApiException? minionDetailError;

  /// The minion ids `getMinion` was asked for, in order.
  final List<String> requestedMinions = <String>[];

  /// How many times `listMinions` was called.
  int listMinionsCalls = 0;

  /// How many times `pendingConsent` was called.
  int pendingConsentCalls = 0;

  /// When set, `pendingConsent` waits on it, so a test can hold the read
  /// in flight and see the loading card.
  Completer<PendingConsent?>? pendingConsentGate;

  int _subscriptionSequence = 0;

  /// Set to fail the resume request before any frame.
  CortexApiException? resumeError;

  /// When set, `getSession` waits for this gate before answering.
  Completer<void>? getSessionGate;

  /// Call counters for the re-wire assertions.
  int streamChatCalls = 0;
  int resumeCalls = 0;
  int getSessionCalls = 0;

  /// The resume requests, in order.
  final List<({String sessionId, String turnId, int after})> resumeRequests =
      <({String sessionId, String turnId, int after})>[];

  StreamController<TurnFrame>? _stream;
  StreamController<TurnFrame>? _resumeStream;
  int _seq = 0;

  StreamController<TurnFrame> get _active {
    final resume = _resumeStream;
    if (resume != null && !resume.isClosed) return resume;
    final stream = _stream;
    if (stream != null && !stream.isClosed) return stream;
    throw StateError('No turn was started: send a message first.');
  }

  /// The live turn stream, for the test to emit frames into.
  StreamController<TurnFrame> get stream => _active;

  bool get streaming {
    final stream = _stream;
    final resume = _resumeStream;
    return (stream != null && !stream.isClosed) || (resume != null && !resume.isClosed);
  }

  /// Emit one event of the current turn.
  void emit(TurnEvent event, {int? seq}) {
    _active.add(TurnFrame(event: event, seq: seq ?? ++_seq));
  }

  /// Close the current stream without a `done` frame.
  Future<void> endStream() async {
    final resume = _resumeStream;
    if (resume != null && !resume.isClosed) {
      await resume.close();
      _resumeStream = null;
      return;
    }
    await _stream?.close();
    _stream = null;
  }

  /// Fail the current stream as a transport error would.
  Future<void> failStream(Object error) async {
    final resume = _resumeStream;
    if (resume != null && !resume.isClosed) {
      resume.addError(error);
      await resume.close();
      _resumeStream = null;
      return;
    }
    _stream?.addError(error);
    await _stream?.close();
    _stream = null;
  }

  @override
  Future<Health> health() async => healthResponse;

  @override
  Future<Session> createSession() async {
    createSessionCalls++;
    final error = createSessionError;
    if (error != null) {
      createSessionError = null;
      throw error;
    }
    return session;
  }

  @override
  Future<List<Session>> listSessions({int limit = 20}) async {
    final error = listSessionsError;
    if (error != null) throw error;
    return sessions;
  }

  @override
  Future<SessionConversation> getSession(String sessionId, {int limit = 50}) async {
    getSessionCalls++;
    final gate = getSessionGate;
    if (gate != null) await gate.future;
    final error = getSessionError;
    if (error != null) throw error;
    return SessionConversation(
      session: session,
      messages: storedMessages,
    );
  }

  @override
  Future<Session> endSession(String sessionId) async {
    endSessionCalls++;
    return session = Session(id: sessionId, state: 'ended');
  }

  @override
  Future<Session> resumeSession(String sessionId) async {
    resumeSessionCalls++;
    return session = Session(id: sessionId, state: 'active');
  }

  @override
  Future<List<Goal>> listGoals() async => goals;

  @override
  Future<Goal> getGoal(String goalId) async => goals.first;

  @override
  Future<Goal> createGoal({required String description, String priority = 'normal'}) async {
    final goal = Goal(
      id: 'goal-${goals.length + 1}',
      description: description,
      status: 'running',
      priority: priority,
    );
    goals = <Goal>[goal, ...goals];
    return goal;
  }

  @override
  Future<List<Minion>> listMinions() async {
    listMinionsCalls++;
    final error = minionsError;
    if (error != null) throw error;
    return minions;
  }

  @override
  Future<Minion> getMinion(String minionId) async {
    requestedMinions.add(minionId);
    final error = minionDetailError;
    if (error != null) throw error;
    final detail = minionDetail;
    if (detail != null) return detail;
    for (final minion in minions) {
      if (minion.minionId == minionId) return minion;
    }
    return Minion(minionId: minionId, minionType: '', state: 'unknown');
  }

  @override
  Future<PushSubscription> registerPushSubscription({
    required String endpoint,
    String? deviceLabel,
  }) async {
    final error = registerSubscriptionError;
    if (error != null) throw error;
    registeredEndpoints.add(endpoint);
    final existing = subscriptionsByEndpoint[endpoint];
    if (existing != null) return existing;
    final subscription = PushSubscription(
      id: 'subscription-${_subscriptionSequence++}',
      endpoint: endpoint,
      deviceLabel: deviceLabel,
    );
    subscriptionsByEndpoint[endpoint] = subscription;
    return subscription;
  }

  @override
  Future<void> removePushSubscription(String subscriptionId) async {
    removedSubscriptionIds.add(subscriptionId);
    final error = removeSubscriptionError;
    if (error != null) throw error;
    subscriptionsByEndpoint.removeWhere(
      (_, subscription) => subscription.id == subscriptionId,
    );
  }

  @override
  Future<PendingConsent?> pendingConsent(String sessionId) async {
    pendingConsentCalls++;
    final gate = pendingConsentGate;
    if (gate != null) return gate.future;
    final error = pendingConsentError;
    if (error != null) throw error;
    return pendingConsentResponse;
  }

  @override
  Stream<TurnFrame> streamChat({required String sessionId, required String message}) {
    streamChatCalls++;
    sentMessages.add(message);
    sentSessions.add(sessionId);
    _seq = 0;
    final controller = StreamController<TurnFrame>();
    _stream = controller;
    return controller.stream;
  }

  @override
  Stream<TurnFrame> resumeTurn({
    required String sessionId,
    required String turnId,
    required int after,
  }) {
    resumeCalls++;
    resumeRequests.add((sessionId: sessionId, turnId: turnId, after: after));
    final error = resumeError;
    if (error != null) {
      return Stream<TurnFrame>.error(error);
    }
    final controller = StreamController<TurnFrame>();
    _resumeStream = controller;
    return controller.stream;
  }

  @override
  void close() {}
}

/// A fake API whose health route can be told to fail.
class FlakyHealthApi extends FakeCortexApi {
  FlakyHealthApi({super.healthResponse});

  bool failHealth = false;

  @override
  Future<Health> health() async {
    if (failHealth) {
      throw const CortexApiException(message: 'health unreachable');
    }
    return super.health();
  }
}

/// A healthy `/health` answer carrying [components].
Health healthOf(Map<String, HealthComponent> components) {
  return Health(status: 'healthy', components: components, version: '0.1.0');
}

/// One health component row.
HealthComponent componentOf(String name, String status, [double? latencyMs]) {
  return HealthComponent(name: name, status: status, latencyMs: latencyMs);
}

/// One buffered health sample at [testObservedAt].
HealthSample sampleAt(String status, {double? latencyMs}) {
  return HealthSample(
    status: status,
    latencyMs: latencyMs,
    observedAt: testObservedAt,
  );
}

/// A theme store whose save fails, either synchronously or through the returned
/// future, to prove the in-memory choice stands.
class ThrowingThemeStore implements ThemeStore {
  ThrowingThemeStore({this.sync = false});

  /// Whether `save` throws synchronously instead of returning a failed future.
  final bool sync;

  /// The modes `save` was asked to write, in order.
  final List<ThemeMode> saves = <ThemeMode>[];

  @override
  ThemeMode load() => ThemeMode.dark;

  @override
  Future<void> save(ThemeMode mode) {
    saves.add(mode);
    if (sync) {
      throw StateError('storage unavailable');
    }
    return Future<void>.error(StateError('storage unavailable'));
  }
}

/// Pump the real `CortexApp` with fake seams, a chosen theme store and an
/// optional pairing, at the viewport the theme tests use.
Future<void> pumpCortexApp(
  WidgetTester tester, {
  required ThemeStore themeStore,
  Pairing? pairing,
}) async {
  tester.view.physicalSize = const Size(420, 1400);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  final registrar = FakePushEndpointRegistrar();
  addTearDown(registrar.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(pairing)),
        themeStoreProvider.overrideWithValue(themeStore),
        cortexApiProvider.overrideWithValue(FakeCortexApi()),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushEndpointRegistrarProvider.overrideWithValue(registrar),
        appPresenceProvider.overrideWithValue(presenceOf(resumed: true)),
      ],
      child: const CortexApp(),
    ),
  );
}

/// Pump the Status screen with fake seams and a chosen theme, viewport and
/// text scale.
Future<void> pumpStatusScreen(
  WidgetTester tester, {
  required FakeCortexApi api,
  ThemeMode mode = ThemeMode.dark,
  Size size = const Size(420, 1400),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(testPairing)),
        cortexApiProvider.overrideWithValue(api),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
      ],
      child: MaterialApp(
        theme: CortexTheme.light(),
        darkTheme: CortexTheme.dark(),
        themeMode: mode,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: const StatusScreen(),
      ),
    ),
  );
  await pumpFrames(tester, frames: 8);
}

/// The `AnnotatedRegion<SystemUiOverlayStyle>` wrapping `MaterialApp`.
final Finder overlayRegions = find.byWidgetPredicate(
  (Widget widget) => widget is AnnotatedRegion<SystemUiOverlayStyle>,
);

/// The overlay style `CortexApp` applies around its `MaterialApp`.
SystemUiOverlayStyle appOverlayStyle(WidgetTester tester) {
  final region = tester.widget<AnnotatedRegion<SystemUiOverlayStyle>>(
    find.ancestor(of: find.byType(MaterialApp), matching: overlayRegions),
  );
  return region.value;
}

/// A notification gateway that records what it was asked to show, and whose
/// permission state and tap behaviour the test controls.
class FakeNotificationGateway implements NotificationGateway {
  FakeNotificationGateway({this.permissionState = NotificationPermissionState.granted});

  /// What `permission()` answers with.
  NotificationPermissionState permissionState;

  /// What `requestPermission()` resolves to (and stores in [permissionState]).
  NotificationPermissionState requestedPermission = NotificationPermissionState.granted;

  int permissionCalls = 0;
  int requestCalls = 0;
  int openSettingsCalls = 0;

  /// Every notification this gateway was asked to show, in order.
  final List<AppNotification> shown = <AppNotification>[];

  /// The Android ids the gateway would derive, one per `show`.
  final List<int> shownNotificationIds = <int>[];

  /// The launch target `launchTarget()` answers with once.
  NotificationTarget? launchTargetValue;

  int launchTargetCalls = 0;

  @override
  void Function(NotificationTarget target)? onTap;

  @override
  Future<NotificationPermissionState> permission() async {
    permissionCalls++;
    return permissionState;
  }

  @override
  Future<NotificationPermissionState> requestPermission() async {
    requestCalls++;
    permissionState = requestedPermission;
    return requestedPermission;
  }

  @override
  Future<void> openSystemSettings() async {
    openSettingsCalls++;
  }

  @override
  Future<void> show(AppNotification notification) async {
    shown.add(notification);
    // Mirror the real gateway: the Android id is derived from the event key.
    shownNotificationIds.add(notificationIdFor(notification.key));
  }

  @override
  Future<NotificationTarget?> launchTarget() async {
    launchTargetCalls++;
    final target = launchTargetValue;
    launchTargetValue = null;
    return target;
  }

  /// The keys shown, in order.
  List<String> get keys => shown.map((notification) => notification.key).toList(growable: false);

  /// Deliver a tap on a notification, as the OS would.
  void tap(NotificationTarget target) => onTap?.call(target);
}

/// A UnifiedPush endpoint seam the test drives: a settable endpoint and a
/// stream it can rotate the endpoint through.
class FakePushEndpointRegistrar implements PushEndpointRegistrar {
  FakePushEndpointRegistrar({String? endpoint}) : _endpoint = endpoint;

  String? _endpoint;
  final StreamController<String> _endpoints = StreamController<String>.broadcast();
  int startCalls = 0;
  int stopCalls = 0;
  void Function(String payload)? _onMessage;

  @override
  set onMessage(void Function(String payload)? handler) => _onMessage = handler;

  /// Deliver a push payload, as the distributor would.
  void deliver(String payload) => _onMessage?.call(payload);

  @override
  Stream<String> get endpoints => _endpoints.stream;

  @override
  Future<String?> currentEndpoint() async => _endpoint;

  @override
  Future<void> start() async {
    startCalls++;
  }

  @override
  Future<void> stop() async {
    stopCalls++;
  }

  /// Change the endpoint without announcing it (the next `currentEndpoint`).
  void setEndpoint(String? endpoint) => _endpoint = endpoint;

  /// Announce a rotated endpoint, as the distributor would.
  void rotate(String endpoint) {
    _endpoint = endpoint;
    _endpoints.add(endpoint);
  }

  Future<void> dispose() => _endpoints.close();
}

/// An in-memory `PushSubscriptionStore`.
class MemoryPushSubscriptionStore implements PushSubscriptionStore {
  MemoryPushSubscriptionStore({String? id, bool rationaleShown = false})
      : _id = id,
        _rationaleShown = rationaleShown;

  String? _id;
  bool _rationaleShown;
  int saveIdCalls = 0;
  int clearIdCalls = 0;
  int saveRationaleShownCalls = 0;

  String? get id => _id;

  bool get rationaleShown => _rationaleShown;

  @override
  Future<String?> loadId() async => _id;

  @override
  Future<void> saveId(String id) async {
    saveIdCalls++;
    _id = id;
  }

  @override
  Future<void> clearId() async {
    clearIdCalls++;
    _id = null;
  }

  @override
  Future<bool> loadRationaleShown() async => _rationaleShown;

  @override
  Future<void> saveRationaleShown() async {
    saveRationaleShownCalls++;
    _rationaleShown = true;
  }
}

/// An `AppPresence` the test drives between in front and in the background:
/// only `AppLifecycleState.resumed` counts as resumed.
AppPresence presenceOf({required bool resumed}) {
  final presence = AppPresence();
  presence.update(resumed ? AppLifecycleState.resumed : AppLifecycleState.paused);
  return presence;
}

/// A share platform whose pending payload the test sets; one read clears it.
class FakeSharePlatform implements SharePlatform {
  FakeSharePlatform({this.payload});

  Map<Object?, Object?>? payload;

  @override
  Future<Map<Object?, Object?>?> takeSharedContent() async {
    final next = payload;
    payload = null;
    return next;
  }
}

/// A haptics platform whose answer the test sets.
class FakeHapticsPlatform implements HapticsPlatform {
  FakeHapticsPlatform({this.enabled = true});

  bool enabled;
  int checks = 0;

  @override
  Future<bool> isEnabled() async {
    checks++;
    return enabled;
  }
}

/// A sink that records pulses instead of vibrating.
class RecordingHapticSink implements HapticSink {
  final List<String> calls = <String>[];

  @override
  Future<void> selectionClick() async => calls.add('selection');

  @override
  Future<void> lightImpact() async => calls.add('light');

  @override
  Future<void> mediumImpact() async => calls.add('medium');
}

/// A recognizer whose starts, stops, cancels and events the test drives.
class FakeVoiceRecognizer implements VoiceRecognizer {
  FakeVoiceRecognizer();

  /// Every language `start` was asked for, in order.
  final List<VoiceLanguage> startCalls = <VoiceLanguage>[];
  int stopCount = 0;
  int cancelCount = 0;

  /// Per-language failures `start` answers with; unset means started.
  final Map<VoiceLanguage, VoiceFailureReason> startFailures =
      <VoiceLanguage, VoiceFailureReason>{};
  VoiceFailureReason? defaultStartFailure;
  bool throwOnStart = false;

  final StreamController<DictationEvent> _events =
      StreamController<DictationEvent>.broadcast();

  @override
  Stream<DictationEvent> get events => _events.stream;

  @override
  Future<DictationStartResult> start(VoiceLanguage language) async {
    startCalls.add(language);
    if (throwOnStart) throw StateError('recognizer start failed');
    final failure = startFailures[language] ?? defaultStartFailure;
    if (failure != null) {
      return DictationStartResult.failed(VoiceFailure(failure));
    }
    return const DictationStartResult.started();
  }

  @override
  Future<void> stop() async {
    stopCount++;
  }

  @override
  Future<void> cancel() async {
    cancelCount++;
  }

  @override
  Future<void> dispose() async {
    if (!_events.isClosed) await _events.close();
  }

  void emit(DictationEvent event) {
    if (!_events.isClosed) _events.add(event);
  }
}

/// A speaker whose utterances, stops and events the test drives.
class FakeSpeaker implements Speaker {
  FakeSpeaker();

  /// Every language `speak` was asked for, in order (successful or not).
  final List<VoiceLanguage> speakCalls = <VoiceLanguage>[];

  /// The texts that actually started playing, in order.
  final List<String> spokenTexts = <String>[];
  int stopCount = 0;

  /// Per-language failures `speak` answers with; unset means started.
  final Map<VoiceLanguage, VoiceFailureReason> speakFailures =
      <VoiceLanguage, VoiceFailureReason>{};
  VoiceFailureReason? defaultSpeakFailure;

  final StreamController<ReadAloudEvent> _events =
      StreamController<ReadAloudEvent>.broadcast();

  @override
  Stream<ReadAloudEvent> get events => _events.stream;

  @override
  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language) async {
    speakCalls.add(language);
    final failure = speakFailures[language] ?? defaultSpeakFailure;
    if (failure != null) {
      return ReadAloudStartResult.failed(VoiceFailure(failure));
    }
    spokenTexts.add(text);
    return const ReadAloudStartResult.started();
  }

  @override
  Future<void> stop() async {
    stopCount++;
  }

  @override
  Future<void> dispose() async {
    if (!_events.isClosed) await _events.close();
  }

  void emit(ReadAloudEvent event) {
    if (!_events.isClosed) _events.add(event);
  }

  void emitDone() => emit(const ReadAloudDone());
}

/// Serve the real mascot files to `Image.asset` in a widget test.
///
/// Without this the test asset bundle is empty and every mascot logs a load
/// failure; reading the package's own files also proves they are there.
void serveTestAssets() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const assets = <String>[
    'assets/cortex-mascot.png',
    'assets/cortex-mascot-thinking.png',
  ];
  // The image resolver reads a binary manifest first; an empty bundle would
  // make every `Image.asset` fail even before the file is requested.
  final manifest = const StandardMessageCodec().encodeMessage(<String, Object?>{
    for (final asset in assets)
      asset: <Object?>[
        <String, Object?>{'asset': asset, 'dpr': 1.0},
      ],
  });

  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  messenger.setMockMessageHandler('flutter/assets', (ByteData? message) async {
    if (message == null) return null;
    final key = utf8.decode(message.buffer.asUint8List());
    if (key == 'AssetManifest.bin') return manifest;
    if (!assets.contains(key)) return null;
    final file = File(key);
    if (!file.existsSync()) return null;
    final bytes = file.readAsBytesSync();
    return ByteData.view(bytes.buffer);
  });
}

/// Pump through a route transition (a sheet opening or a page popping) without
/// asking the framework to settle an infinite animation.
Future<void> pumpTransition(WidgetTester tester) async {
  for (var i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

/// Pump a few frames without waiting for an infinite animation to settle.
Future<void> pumpFrames(WidgetTester tester, {int frames = 4}) async {
  for (var i = 0; i < frames; i++) {
    await tester.pump(const Duration(milliseconds: 16));
  }
}
