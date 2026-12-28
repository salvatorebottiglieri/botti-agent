/// The demo of the offline history cache and stream resume (#251), driven
/// through the real public app seams: the providers, the chat controller, the
/// cache codec and the widget screens, against the shared fakes.
///
/// One test per acceptance criterion AC-7..AC-11; each title starts with its
/// `AC-<n> —` line so `tests/app/demo/mobile-offline-resume.py` can name it.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:cortex_mobile/src/ui/sessions_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_demo_secret');

bool hasTextRun(WidgetTester tester, String text) =>
    tester.widgetList<TextRun>(find.byType(TextRun)).any((run) => run.part.text == text);

/// A chat screen over the real provider graph, a fake API and a cache fake.
class _ChatHarness {
  _ChatHarness(this.tester, this.api);

  final WidgetTester tester;
  final FakeCortexApi api;

  static Future<_ChatHarness> pump(
    WidgetTester tester, {
    FakeCortexApi? api,
    HistoryCache? cache,
  }) async {
    final fake = api ?? FakeCortexApi();
    tester.view.physicalSize = const Size(420, 880);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
          cortexApiProvider.overrideWithValue(fake),
          historyCacheProvider.overrideWithValue(cache ?? MemoryHistoryCache()),
        ],
        child: MaterialApp(
          theme: CortexTheme.dark(),
          home: const ChatScreen(),
        ),
      ),
    );
    await pumpFrames(tester);
    return _ChatHarness(tester, fake);
  }

  ProviderContainer get container =>
      ProviderScope.containerOf(tester.element(find.byType(ChatScreen)));

  ChatState get chat => container.read(chatProvider);

  Future<void> send(String text) async {
    await tester.enterText(find.byType(TextField), text);
    await tester.pump();
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 3);
  }

  Future<void> emit(TurnEvent event) async {
    api.emit(event);
    await pumpFrames(tester);
  }
}

/// The full paired app shell: the lifecycle-resume hook lives in `HomeShell`.
class _ShellHarness {
  _ShellHarness(this.tester, this.api);

  final WidgetTester tester;
  final FakeCortexApi api;

  static Future<_ShellHarness> pump(
    WidgetTester tester, {
    required FakeCortexApi api,
    HistoryCache? cache,
  }) async {
    tester.view.physicalSize = const Size(420, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
          cortexApiProvider.overrideWithValue(api),
          historyCacheProvider.overrideWithValue(cache ?? MemoryHistoryCache()),
          // The shell's notification seams stay fake here: the one-time
          // rationale is already answered and no plugin is touched.
          notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
          pushSubscriptionStoreProvider.overrideWithValue(
            MemoryPushSubscriptionStore(rationaleShown: true),
          ),
        ],
        child: const CortexApp(),
      ),
    );
    await pumpFrames(tester, frames: 6);
    return _ShellHarness(tester, api);
  }

  ProviderContainer get container =>
      ProviderScope.containerOf(tester.element(find.byType(CortexApp)));
}

Set<String> _keysIn(Object? value, [Set<String>? into]) {
  final keys = into ?? <String>{};
  if (value is Map) {
    for (final entry in value.entries) {
      keys.add(entry.key.toString());
      _keysIn(entry.value, keys);
    }
  } else if (value is List) {
    for (final item in value) {
      _keysIn(item, keys);
    }
  }
  return keys;
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets(
    'AC-7 — cached sessions and turns open under the saved banner, then server truth replaces them',
    (tester) async {
      final gate = Completer<void>();
      final now = DateTime.now();
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'hello'),
          ChatMessage(id: 'm2', role: 'assistant', content: 'server answer'),
        ],
      )
        ..listSessionsError = const CortexApiException(message: 'connection refused')
        ..getSessionGate = gate;
      final cache = MemoryHistoryCache(
        CachedHistory(
          baseUrl: _pairing.baseUrl,
          cachedAt: DateTime.utc(2026, 12, 28, 14, 2),
          sessions: <Session>[
            Session(
              id: 'session-1',
              state: 'active',
              lastActivityAt: now.subtract(const Duration(minutes: 4)),
            ),
          ],
          turns: <String, List<CachedTurn>>{
            'session-1': <CachedTurn>[
              CachedTurn(
                turnId: 'turn-cached',
                userMessage: 'hello',
                status: TurnStatus.complete,
                parts: <TurnPart>[
                  const TextPart(id: 'cached-text', text: 'cached half answer'),
                  ToolPart(
                    id: 'cached-tool',
                    toolName: 'file_read',
                    toolCallId: 'call-1',
                    startedAt: DateTime.utc(2026, 12, 28, 14, 1),
                    durationMs: 12,
                    success: true,
                    output: 'forty lines',
                  ),
                ],
              ),
            ],
          },
        ),
      );
      final shell = await _ShellHarness.pump(tester, api: api, cache: cache);

      // Offline, the sessions list opens to the saved rows under the banner.
      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester, frames: 6);
      expect(find.textContaining('Saved state'), findsOneWidget);
      expect(find.textContaining('last synced 14:02'), findsOneWidget);
      expect(find.text('4 min ago'), findsOneWidget);
      expect(find.text('active'), findsOneWidget);

      // Opening the cached session renders its cached turn parts immediately.
      await tester.tap(find.text('Chat'));
      await pumpFrames(tester, frames: 4);
      final opening = shell.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester, frames: 6);
      final cachedState = shell.container.read(chatProvider);
      expect(cachedState.stale, isTrue);
      expect(cachedState.cachedAt, DateTime.utc(2026, 12, 28, 14, 2));
      expect(find.textContaining('Saved state'), findsWidgets);
      expect(hasTextRun(tester, 'cached half answer'), isTrue);
      expect(find.text('forty lines'), findsOneWidget);

      // The server answers: its truth replaces the cached turns and the mark.
      gate.complete();
      await opening;
      await pumpFrames(tester, frames: 8);
      final reconciled = shell.container.read(chatProvider);
      expect(reconciled.stale, isFalse);
      expect(reconciled.cachedAt, isNull);
      expect(hasTextRun(tester, 'server answer'), isTrue);
      expect(hasTextRun(tester, 'cached half answer'), isFalse);
    },
  );

  test('AC-8 — the cache is scoped, token-free, and cleared by unpair', () async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      DevicePairingStore.urlKey: 'http://10.0.2.2:8000',
      DevicePairingStore.tokenKey: 'ctx_demo_secret',
    });
    final prefs = await SharedPreferences.getInstance();
    final cache = SharedPreferencesHistoryCache(preferences: prefs);
    final history = CachedHistory(
      baseUrl: 'http://10.0.2.2:8000',
      cachedAt: DateTime.utc(2026, 12, 28, 14, 2),
      sessions: const <Session>[Session(id: 'session-1', state: 'active')],
      turns: <String, List<CachedTurn>>{
        'session-1': <CachedTurn>[
          CachedTurn.fromTurn(
            const Turn(
              id: 'turn-1',
              userMessage: 'hello',
              status: TurnStatus.complete,
              serverTurnId: 'srv-turn-1',
              lastSeq: 2,
              parts: <TurnPart>[TextPart(id: 'text-1', text: 'saved answer')],
            ),
          ),
        ],
      },
    );

    await cache.save(history);
    final cacheKeys = prefs.getKeys().where((k) => k.startsWith(CortexCache.keyPrefix));
    expect(cacheKeys, isNotEmpty);
    final payload = prefs.getString(CortexCache.entryKey)!;
    expect(payload, isNot(contains('ctx_demo_secret')));
    final decoded = jsonDecode(payload) as Map<String, dynamic>;
    for (final key in _keysIn(decoded).map((key) => key.toLowerCase())) {
      expect(key, isNot(contains('token')));
      expect(key, isNot(contains('authorization')));
      expect(key, isNot(contains('header')));
    }
    expect(decoded['version'], CortexCache.schemaVersion);
    expect(await cache.load(), isNotNull);

    // Another server never sees the previous pairing's cache; another schema
    // version is discarded too.
    await prefs.setString(DevicePairingStore.urlKey, 'http://other.test:8000');
    expect(await cache.load(), isNull);
    final future = Map<String, Object?>.from(decoded)
      ..['version'] = CortexCache.schemaVersion + 1;
    expect(CachedHistory.fromJson(future, baseUrl: 'http://10.0.2.2:8000'), isNull);
    await prefs.setString(DevicePairingStore.urlKey, 'http://10.0.2.2:8000');
    await prefs.setString('${CortexCache.keyPrefix}extra', 'leftover');

    // Unpair clears every cortex.cache.* key together with the pairing.
    final pairingStore = MemoryPairingStore(_pairing);
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(pairingStore),
        historyCacheProvider.overrideWithValue(cache),
      ],
    );
    addTearDown(container.dispose);
    await container.read(pairingProvider.future);
    await container.read(pairingProvider.notifier).unpair();

    expect(pairingStore.pairing, isNull);
    expect(prefs.getKeys().where((key) => key.startsWith(CortexCache.keyPrefix)), isEmpty);
  });

  testWidgets(
    'AC-9 — reconnect resumes via resumeTurn, never resends, and names the resuming state',
    (tester) async {
      final chat = await _ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-demo-1', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half an answer'));

      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);
      expect(find.text('Reconnect'), findsOneWidget);
      final streamCalls = chat.api.streamChatCalls;
      final createCalls = chat.api.createSessionCalls;
      final sent = List<String>.from(chat.api.sentMessages);
      chat.api.storedMessages = const <ChatMessage>[
        ChatMessage(id: 'm1', role: 'user', content: 'hello'),
        ChatMessage(id: 'm2', role: 'assistant', content: 'Half an answer complete'),
      ];

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 6);

      expect(chat.api.resumeCalls, 1);
      expect(chat.api.resumeRequests.single.sessionId, 'session-1');
      expect(chat.api.resumeRequests.single.turnId, 'srv-demo-1');
      expect(chat.api.resumeRequests.single.after, 2);
      expect(chat.api.streamChatCalls, streamCalls);
      expect(chat.api.createSessionCalls, createCalls);
      expect(chat.api.sentMessages, sent);
      expect(chat.chat.lastTurn!.status, TurnStatus.resuming);
      expect(find.textContaining('Resuming the turn'), findsOneWidget);
      expect(tester.widget<TextField>(find.byType(TextField)).enabled, isFalse);

      await chat.emit(const TextDeltaEvent(' complete'));
      await pumpFrames(tester, frames: 4);
      expect(chat.chat.lastTurn!.status, TurnStatus.streaming);
      expect(find.textContaining('Resuming the turn'), findsNothing);

      await chat.emit(
        const TurnDoneEvent(
          finalMessage: 'Half an answer complete',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 10);
      await chat.api.endStream();
      await pumpFrames(tester, frames: 4);

      expect(find.text('hello'), findsOneWidget);
      expect(tester.widgetList<TextRun>(find.byType(TextRun)).length, 1);
      expect(hasTextRun(tester, 'Half an answer complete'), isTrue);
      expect(chat.api.getSessionCalls, 1);
    },
  );

  testWidgets(
    'AC-10 — no_resumable_turn drops the unconfirmed tail and reloads server history',
    (tester) async {
      final cache = MemoryHistoryCache();
      final chat = await _ChatHarness.pump(tester, cache: cache);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-gone', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Unconfirmed tail'));
      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

      chat.api.storedMessages = const <ChatMessage>[
        ChatMessage(id: 'm1', role: 'user', content: 'hello'),
      ];
      chat.api.resumeError = const CortexApiException(
        message: 'The server no longer holds this turn',
        statusCode: 404,
        code: 'no_resumable_turn',
      );

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 10);

      expect(chat.api.resumeCalls, 1);
      expect(chat.api.getSessionCalls, 1);
      expect(chat.api.sentMessages, <String>['hello']);
      expect(find.text('hello'), findsOneWidget);
      expect(hasTextRun(tester, 'Unconfirmed tail'), isFalse);
      expect(find.text('Interrupted — the server no longer holds this turn'), findsOneWidget);

      final cached = cache.history!.turns['session-1']!;
      expect(cached.last.status, TurnStatus.incomplete);
      expect(cached.last.note, 'Interrupted — the server no longer holds this turn');
      expect(cached.last.parts.whereType<TextPart>(), isEmpty);
    },
  );

  testWidgets(
    'AC-11 — answered ask and consent cards survive a resume and app resume fires once',
    (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        sessions: const <Session>[Session(id: 'session-1', state: 'active')],
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'push the branch'),
          ChatMessage(id: 'm2', role: 'assistant', content: 'pushed it'),
        ],
      );
      final cache = MemoryHistoryCache(
        CachedHistory(
          baseUrl: _pairing.baseUrl,
          cachedAt: DateTime.utc(2026, 12, 28, 14, 2),
          sessions: const <Session>[Session(id: 'session-1', state: 'active')],
          turns: <String, List<CachedTurn>>{
            'session-1': <CachedTurn>[
              const CachedTurn(
                turnId: 'turn-card',
                serverTurnId: 'srv-card',
                lastSeq: 2,
                userMessage: 'push the branch',
                status: TurnStatus.disconnected,
                parts: <TurnPart>[
                  AskUserPart(
                    id: 'ask-cached',
                    question: 'Which day?',
                    options: <String>['today', 'tomorrow'],
                    answer: 'tomorrow',
                  ),
                  ConsentPart(
                    id: 'consent-cached',
                    toolName: 'shell',
                    toolCallId: 'call-9',
                    question: 'Run git push?',
                    options: <String>['approve', 'approve for this session', 'deny'],
                    answer: 'approve',
                  ),
                ],
              ),
            ],
          },
        ),
      );
      final shell = await _ShellHarness.pump(tester, api: api, cache: cache);

      // Opening a cached session whose last turn is disconnected resumes once.
      await tester.tap(find.text('Sessions'));
      await pumpFrames(tester, frames: 6);
      await tester.tap(find.byType(SessionTile));
      await pumpFrames(tester, frames: 8);
      expect(api.resumeCalls, 1);
      expect(api.resumeRequests.single.turnId, 'srv-card');
      expect(shell.container.read(chatProvider).lastTurn!.status, TurnStatus.resuming);

      api.emit(const TextDeltaEvent('pushed it'));
      api.emit(
        const TurnDoneEvent(
          finalMessage: 'pushed it',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 12);
      await api.endStream();
      await pumpFrames(tester, frames: 6);

      expect(find.byType(AskUserCard), findsOneWidget);
      expect(find.byType(ConsentCardView), findsOneWidget);
      expect(find.text('Answer sent: tomorrow'), findsOneWidget);
      expect(find.text('Answer sent: approve'), findsOneWidget);

      // A fresh cut turn: app resume attempts the resume exactly once.
      await tester.tap(find.text('Chat'));
      await pumpFrames(tester, frames: 4);
      await tester.enterText(find.byType(TextField), 'second');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 3);
      api.emit(const TurnOpenedEvent(turnId: 'srv-app-resume', sessionId: 'session-1'));
      await pumpFrames(tester);
      api.emit(const TextDeltaEvent('Half'));
      await pumpFrames(tester);
      await api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester, frames: 4);
      expect(find.text('Reconnect'), findsOneWidget);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester, frames: 8);
      expect(api.resumeCalls, 2);
      expect(shell.container.read(chatProvider).lastTurn!.status, TurnStatus.resuming);
      // The banner sits at the top of the conversation list; scroll back to it.
      await tester.drag(find.byType(ListView), const Offset(0, 800));
      await pumpFrames(tester, frames: 4);
      expect(find.textContaining('Resuming the turn'), findsOneWidget);
      expect(tester.widget<TextField>(find.byType(TextField)).enabled, isFalse);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester, frames: 6);
      expect(api.resumeCalls, 2);
    },
  );
}
