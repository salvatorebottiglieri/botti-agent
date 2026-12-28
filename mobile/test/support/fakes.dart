/// Test doubles shared by the widget tests: an API that answers from memory, a
/// pairing store that is a map, and haptics that count their pulses.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/platform/haptics.dart';
import 'package:cortex_mobile/src/platform/share_intent.dart';
import 'package:cortex_mobile/src/platform/voice.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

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

  /// How many times each session call was made.
  int createSessionCalls = 0;
  int endSessionCalls = 0;
  int resumeSessionCalls = 0;

  StreamController<TurnEvent>? _stream;

  /// The live turn stream, for the test to emit frames into.
  StreamController<TurnEvent> get stream {
    final controller = _stream;
    if (controller == null) {
      throw StateError('No turn was started: send a message first.');
    }
    return controller;
  }

  bool get streaming => _stream != null && !_stream!.isClosed;

  /// Emit one event of the current turn.
  void emit(TurnEvent event) => stream.add(event);

  /// Close the current stream without a `done` frame.
  Future<void> endStream() async {
    await _stream?.close();
    _stream = null;
  }

  /// Fail the current stream as a transport error would.
  Future<void> failStream(Object error) async {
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
  Future<List<Session>> listSessions({int limit = 20}) async => sessions;

  @override
  Future<SessionConversation> getSession(String sessionId, {int limit = 50}) async {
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
  Stream<TurnEvent> streamChat({required String sessionId, required String message}) {
    sentMessages.add(message);
    sentSessions.add(sessionId);
    final controller = StreamController<TurnEvent>();
    _stream = controller;
    return controller.stream;
  }

  @override
  void close() {}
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
  int disposeCount = 0;

  /// Per-language failures `start` answers with; unset means started.
  final Map<VoiceLanguage, VoiceFailureReason> startFailures =
      <VoiceLanguage, VoiceFailureReason>{};
  VoiceFailureReason? defaultStartFailure;
  bool throwOnStart = false;
  bool throwOnStop = false;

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
    if (throwOnStop) throw StateError('recognizer stop failed');
  }

  @override
  Future<void> cancel() async {
    cancelCount++;
  }

  @override
  Future<void> dispose() async {
    disposeCount++;
    if (!_events.isClosed) await _events.close();
  }

  void emit(DictationEvent event) {
    if (!_events.isClosed) _events.add(event);
  }

  void emitPartial(String text) => emit(DictationPartial(text));

  void emitFinal(String text) => emit(DictationFinal(text));

  void emitDone() => emit(const DictationDone());

  void emitFailed(VoiceFailureReason reason) =>
      emit(DictationFailed(VoiceFailure(reason)));
}

/// A speaker whose utterances, stops and events the test drives.
class FakeSpeaker implements Speaker {
  FakeSpeaker();

  /// Every language `speak` was asked for, in order (successful or not).
  final List<VoiceLanguage> speakCalls = <VoiceLanguage>[];

  /// The texts that actually started playing, in order.
  final List<String> spokenTexts = <String>[];
  int stopCount = 0;
  int disposeCount = 0;

  /// Per-language failures `speak` answers with; unset means started.
  final Map<VoiceLanguage, VoiceFailureReason> speakFailures =
      <VoiceLanguage, VoiceFailureReason>{};
  VoiceFailureReason? defaultSpeakFailure;
  bool throwOnSpeak = false;
  bool throwOnStop = false;

  final StreamController<ReadAloudEvent> _events =
      StreamController<ReadAloudEvent>.broadcast();

  @override
  Stream<ReadAloudEvent> get events => _events.stream;

  @override
  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language) async {
    speakCalls.add(language);
    if (throwOnSpeak) throw StateError('speaker speak failed');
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
    if (throwOnStop) throw StateError('speaker stop failed');
  }

  @override
  Future<void> dispose() async {
    disposeCount++;
    if (!_events.isClosed) await _events.close();
  }

  void emit(ReadAloudEvent event) {
    if (!_events.isClosed) _events.add(event);
  }

  void emitDone() => emit(const ReadAloudDone());

  void emitFailed(VoiceFailureReason reason) =>
      emit(ReadAloudFailed(VoiceFailure(reason)));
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
