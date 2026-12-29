/// The history cache: codec, pairing scope, token-free payload, unpair clear,
/// the stale mark and its reconciliation, and the opened-session bound.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

CachedHistory _history({
  String baseUrl = 'http://10.0.2.2:8000',
  DateTime? cachedAt,
  List<Session> sessions = const <Session>[],
  Map<String, List<CachedTurn>> turns = const <String, List<CachedTurn>>{},
}) {
  return CachedHistory(
    baseUrl: baseUrl,
    cachedAt: cachedAt ?? DateTime.utc(2026, 12, 28, 14, 2),
    sessions: sessions,
    turns: turns,
  );
}

Turn _fullTurn() {
  return Turn(
    id: 'turn-7',
    userMessage: 'Show me the last entry',
    reasoning: 'checked the journal',
    note: null,
    status: TurnStatus.disconnected,
    serverTurnId: 'srv-turn-9',
    lastSeq: 4,
    done: const DoneInfo(
      finalMessage: 'Here it is',
      toolCalls: <String>['file_read'],
      iterations: 2,
    ),
    parts: <TurnPart>[
      const TextPart(id: 'text-1', text: 'Here it is'),
      ToolPart(
        id: 'tool-1',
        toolName: 'file_read',
        toolCallId: 'call-1',
        startedAt: DateTime.utc(2026, 12, 28, 14, 1),
        durationMs: 12,
        success: true,
        output: 'forty lines',
        arguments: const <String, Object?>{'path': 'notes.md'},
      ),
      const AskUserPart(
        id: 'ask-1',
        question: 'Which day?',
        options: <String>['today', 'tomorrow'],
        answer: 'tomorrow',
      ),
      const ConsentPart(
        id: 'consent-1',
        toolName: 'shell',
        toolCallId: 'call-2',
        question: 'Run git push?',
        options: <String>['approve', 'approve for this session', 'deny'],
        answer: 'approve',
      ),
      const ErrorPart(id: 'error-1', message: 'iteration cap reached', code: 'max_iterations'),
    ],
  );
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

Future<void> _until(bool Function() condition) async {
  for (var i = 0; i < 50 && !condition(); i++) {
    await Future<void>.delayed(Duration.zero);
  }
  expect(condition(), isTrue, reason: 'the expected state did not arrive');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the codec round-trips every part, answered state and cursor', () {
    final history = _history(
      sessions: const <Session>[
        Session(id: 'session-1', state: 'active'),
      ],
      turns: <String, List<CachedTurn>>{
        'session-1': <CachedTurn>[CachedTurn.fromTurn(_fullTurn())],
      },
    );

    final decoded = jsonDecode(jsonEncode(history.toJson())) as Map<String, dynamic>;
    final roundTripped = CachedHistory.fromJson(
      Map<String, Object?>.from(decoded),
      baseUrl: 'http://10.0.2.2:8000',
    );

    expect(roundTripped, isNotNull);
    expect(roundTripped!.version, CortexCache.schemaVersion);
    expect(roundTripped.baseUrl, 'http://10.0.2.2:8000');
    expect(roundTripped.sessions.single.id, 'session-1');
    final turn = roundTripped.turns['session-1']!.single;
    expect(turn.turnId, 'turn-7');
    expect(turn.serverTurnId, 'srv-turn-9');
    expect(turn.lastSeq, 4);
    expect(turn.userMessage, 'Show me the last entry');
    expect(turn.status, TurnStatus.disconnected);
    expect(turn.reasoning, 'checked the journal');
    expect(turn.done?.iterations, 2);
    expect(turn.parts.map((p) => p.runtimeType), <Type>[
      TextPart,
      ToolPart,
      AskUserPart,
      ConsentPart,
      ErrorPart,
    ]);
    final ask = turn.parts[2] as AskUserPart;
    expect(ask.answer, 'tomorrow');
    expect(ask.answered, isTrue);
    final consent = turn.parts[3] as ConsentPart;
    expect(consent.answer, 'approve');
    expect(consent.answered, isTrue);
    final tool = turn.parts[1] as ToolPart;
    expect(tool.toolName, 'file_read');
    expect(tool.success, isTrue);
    expect(tool.output, 'forty lines');
    expect(tool.arguments, <String, Object?>{'path': 'notes.md'});
    expect((turn.parts[4] as ErrorPart).code, 'max_iterations');
  });

  test('tool part arguments round-trip through the cache codec', () {
    final turn = Turn(
      id: 'turn-args',
      userMessage: 'read',
      status: TurnStatus.complete,
      parts: <TurnPart>[
        ToolPart(
          id: 'tool-args',
          toolName: 'file_read',
          toolCallId: 'call-1',
          startedAt: DateTime.utc(2026, 12, 28, 14, 1),
          success: true,
          output: 'ok',
          arguments: const <String, Object?>{'path': 'notes.md', 'limit': 3},
        ),
        ToolPart(
          id: 'tool-live',
          toolName: 'shell',
          toolCallId: 'call-2',
          startedAt: DateTime.utc(2026, 12, 28, 14, 2),
        ),
      ],
    );
    final history = _history(
      sessions: const <Session>[Session(id: 'session-1', state: 'active')],
      turns: <String, List<CachedTurn>>{
        'session-1': <CachedTurn>[CachedTurn.fromTurn(turn)],
      },
    );

    final decoded = jsonDecode(jsonEncode(history.toJson())) as Map<String, dynamic>;
    final roundTripped = CachedHistory.fromJson(
      Map<String, Object?>.from(decoded),
      baseUrl: 'http://10.0.2.2:8000',
    );

    expect(roundTripped, isNotNull);
    final parts = roundTripped!.turns['session-1']!.single.parts;
    expect(
      (parts[0] as ToolPart).arguments,
      <String, Object?>{'path': 'notes.md', 'limit': 3},
    );
    expect((parts[1] as ToolPart).arguments, isNull);
  });

  test('cache never contains the token', () async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      DevicePairingStore.urlKey: 'http://10.0.2.2:8000',
      DevicePairingStore.tokenKey: 'ctx_secret_token',
    });
    final prefs = await SharedPreferences.getInstance();
    final cache = SharedPreferencesHistoryCache(preferences: prefs);
    final history = _history(
      sessions: const <Session>[Session(id: 'session-1', state: 'active')],
      turns: <String, List<CachedTurn>>{
        'session-1': <CachedTurn>[CachedTurn.fromTurn(_fullTurn())],
      },
    );

    await cache.save(history);

    final cacheKeys = prefs.getKeys().where((k) => k.startsWith(CortexCache.keyPrefix));
    expect(cacheKeys, isNotEmpty);
    final payload = prefs.getString(cacheKeys.first)!;
    expect(payload, isNot(contains('ctx_secret_token')));
    final decoded = jsonDecode(payload);
    final keys = _keysIn(decoded).map((k) => k.toLowerCase()).toList(growable: false);
    for (final key in keys) {
      expect(key, isNot(contains('token')), reason: 'payload carries credential key $key');
      expect(key, isNot(contains('authorization')));
      expect(key, isNot(contains('header')));
    }
    expect(jsonDecode(payload), containsPair('version', CortexCache.schemaVersion));
  });

  test('unpair clears the cache', () async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      DevicePairingStore.urlKey: 'http://10.0.2.2:8000',
    });
    final prefs = await SharedPreferences.getInstance();
    final cache = SharedPreferencesHistoryCache(preferences: prefs);
    await cache.save(_history());
    await prefs.setString('${CortexCache.keyPrefix}extra', 'leftover');
    expect(
      prefs.getKeys().where((k) => k.startsWith(CortexCache.keyPrefix)),
      isNotEmpty,
    );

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
    expect(
      prefs.getKeys().where((k) => k.startsWith(CortexCache.keyPrefix)),
      isEmpty,
    );
  });

  test('other server cache is ignored and corrupt is discarded', () async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      DevicePairingStore.urlKey: 'http://server-a.test:8000',
    });
    final prefs = await SharedPreferences.getInstance();
    final cache = SharedPreferencesHistoryCache(preferences: prefs);

    await cache.save(_history(baseUrl: 'http://server-a.test:8000'));
    final loaded = await cache.load();
    expect(loaded, isNotNull);
    expect(loaded!.baseUrl, 'http://server-a.test:8000');

    // Another pairing never sees the previous server's cache.
    await prefs.setString(DevicePairingStore.urlKey, 'http://server-b.test:8000');
    expect(await cache.load(), isNull);

    // Corrupt JSON and a future schema version are discarded without throwing.
    await prefs.setString(DevicePairingStore.urlKey, 'http://server-a.test:8000');
    await prefs.setString(CortexCache.entryKey, '{not json');
    expect(await cache.load(), isNull);
    await prefs.setString(
      CortexCache.entryKey,
      jsonEncode(<String, Object?>{
        'version': CortexCache.schemaVersion + 1,
        'baseUrl': 'http://server-a.test:8000',
        'cachedAt': '2026-12-28T14:02:00Z',
        'sessions': <Object?>[],
        'turns': <String, Object?>{},
      }),
    );
    expect(await cache.load(), isNull);
  });

  test('stale state is marked and reconciled', () async {
    final cachedAt = DateTime.utc(2026, 12, 28, 14, 2);
    final memory = MemoryHistoryCache(
      _history(
        cachedAt: cachedAt,
        sessions: const <Session>[Session(id: 'session-1', state: 'active')],
        turns: <String, List<CachedTurn>>{
          'session-1': <CachedTurn>[
            const CachedTurn(
              turnId: 'turn-cached',
              userMessage: 'hello',
              status: TurnStatus.complete,
              parts: <TurnPart>[TextPart(id: 'cached-text', text: 'cached answer')],
            ),
          ],
        },
      ),
    );
    final gate = Completer<void>();
    final api = FakeCortexApi(
      session: const Session(id: 'session-1', state: 'active'),
      storedMessages: const <ChatMessage>[
        ChatMessage(id: 'm1', role: 'user', content: 'hello'),
        ChatMessage(id: 'm2', role: 'assistant', content: 'server answer'),
      ],
    )..getSessionGate = gate;

    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(api),
        historyCacheProvider.overrideWithValue(memory),
      ],
    );
    addTearDown(container.dispose);
    await container.read(pairingProvider.future);

    final notifier = container.read(chatProvider.notifier);
    final opening = notifier.openSession('session-1');
    await _until(() => container.read(chatProvider).sessionId == 'session-1');

    final cached = container.read(chatProvider);
    expect(cached.stale, isTrue);
    expect(cached.cachedAt, cachedAt);
    expect(
      cached.turns.single.parts.whereType<TextPart>().single.text,
      'cached answer',
    );

    gate.complete();
    await opening;

    final reconciled = container.read(chatProvider);
    expect(reconciled.stale, isFalse);
    expect(reconciled.cachedAt, isNull);
    final texts = <String>[
      for (final turn in reconciled.turns)
        for (final part in turn.parts)
          if (part is TextPart) part.text,
    ];
    expect(texts, contains('server answer'));
    expect(texts, isNot(contains('cached answer')));
    final rewritten = memory.history!.turns['session-1']!;
    final rewrittenTexts = <String>[
      for (final turn in rewritten)
        for (final part in turn.parts)
          if (part is TextPart) part.text,
    ];
    expect(rewrittenTexts, contains('server answer'));
  });

  test('cache keeps at most 3 opened sessions', () async {
    final memory = MemoryHistoryCache();
    final api = FakeCortexApi();
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(api),
        historyCacheProvider.overrideWithValue(memory),
      ],
    );
    addTearDown(container.dispose);
    await container.read(pairingProvider.future);
    final notifier = container.read(chatProvider.notifier);

    for (var i = 1; i <= 4; i++) {
      final id = 'session-$i';
      api.session = Session(id: id, state: 'active');
      api.storedMessages = <ChatMessage>[
        ChatMessage(id: 'u$i', role: 'user', content: 'question $i'),
        ChatMessage(id: 'a$i', role: 'assistant', content: 'answer $i'),
      ];
      await notifier.openSession(id);
    }

    final turns = memory.history!.turns;
    expect(turns.length, CortexCache.maxSessions);
    expect(turns.keys.toSet(), <String>{'session-2', 'session-3', 'session-4'});
  });
}
