/// Fixtures and the chat pump harness shared by the history tool card tests.
library;

import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

/// The pairing the history tests start with.
const Pairing historyPairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

ChatState historyFromConversation(List<ChatMessage> messages) {
  return ChatState.fromConversation(
    SessionConversation(
      session: const Session(id: 'session-1', state: 'active'),
      messages: messages,
    ),
  );
}

ChatMessage historyUser(String id, String content) =>
    ChatMessage(id: id, role: 'user', content: content);

ChatMessage historyAssistant(String id, String content) =>
    ChatMessage(id: id, role: 'assistant', content: content);

ChatMessage historyToolCalls(String id, List<ToolCall> calls, {DateTime? createdAt}) =>
    ChatMessage(
      id: id,
      role: 'assistant',
      content: '',
      toolCalls: calls,
      createdAt: createdAt,
    );

ChatMessage historyToolResult(String id, String content, {String? toolCallId}) =>
    ChatMessage(
      id: id,
      role: 'tool_result',
      content: content,
      toolCallId: toolCallId,
    );

List<ToolPart> historyTools(Turn turn) =>
    turn.parts.whereType<ToolPart>().toList(growable: false);

List<ChatMessage> storedToolSession({
  String userMessage = 'read the notes',
  String firstOutput = 'forty lines\nsecond line',
  String secondError = 'Error: command failed',
  String answer = 'Here is the summary.',
}) =>
    <ChatMessage>[
      historyUser('u1', userMessage),
      historyToolCalls(
        'm2',
        const <ToolCall>[
          ToolCall(
            id: 'call_1',
            name: 'file_read',
            arguments: <String, Object?>{'path': 'notes.md'},
          ),
          ToolCall(
            id: 'call_2',
            name: 'shell',
            arguments: <String, Object?>{'command': 'wc -l'},
          ),
        ],
        createdAt: DateTime.utc(2026, 12, 28, 14, 1),
      ),
      historyToolResult('m3', firstOutput, toolCallId: 'call_1'),
      historyToolResult('m4', secondError, toolCallId: 'call_2'),
      historyAssistant('m5', '<think >private plan</think >$answer'),
    ];

CachedHistory cachedHistoryFor(String sessionId, List<CachedTurn> turns) {
  return CachedHistory(
    baseUrl: historyPairing.baseUrl,
    cachedAt: DateTime(2026, 12, 28, 14, 2),
    sessions: <Session>[Session(id: sessionId, state: 'active')],
    turns: <String, List<CachedTurn>>{sessionId: turns},
  );
}

CachedTurn cachedToolTurn({
  String userMessage = 'read the notes',
  String outputForFirstCall = 'cached output',
  TurnStatus status = TurnStatus.complete,
  String? serverTurnId,
  String answer = 'Here is the summary.',
  List<TurnPart> extraParts = const <TurnPart>[],
}) {
  return CachedTurn(
    turnId: 'history-u1',
    serverTurnId: serverTurnId,
    userMessage: userMessage,
    status: status,
    parts: <TurnPart>[
      ToolPart(
        id: 'history-m2-tool-call_1',
        toolName: 'file_read',
        toolCallId: 'call_1',
        startedAt: DateTime.utc(2026, 12, 28, 14, 1),
        success: true,
        output: outputForFirstCall,
        arguments: const <String, Object?>{'path': 'notes.md'},
      ),
      ToolPart(
        id: 'history-m2-tool-call_2',
        toolName: 'shell',
        toolCallId: 'call_2',
        startedAt: DateTime.utc(2026, 12, 28, 14, 1),
        success: false,
        error: 'command failed',
        arguments: const <String, Object?>{'command': 'wc -l'},
      ),
      TextPart(id: 'history-m5', text: answer),
      ...extraParts,
    ],
  );
}

/// The `ChatScreen` under a fake API, pairing store, history cache and speaker.
class HistoryChatHarness {
  HistoryChatHarness(this.tester, this.api, this.container, this.speaker);

  final WidgetTester tester;
  final FakeCortexApi api;
  final ProviderContainer container;
  final FakeSpeaker speaker;

  static Future<HistoryChatHarness> pump(
    WidgetTester tester, {
    FakeCortexApi? api,
    HistoryCache? historyCache,
    Size size = const Size(420, 880),
    double textScale = 1.0,
  }) async {
    final fakeApi = api ?? FakeCortexApi();
    final speaker = FakeSpeaker();
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(historyPairing)),
        cortexApiProvider.overrideWithValue(fakeApi),
        historyCacheProvider.overrideWithValue(historyCache ?? MemoryHistoryCache()),
        speakerProvider.overrideWithValue(speaker),
      ],
    );
    addTearDown(container.dispose);
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: CortexTheme.dark(),
          home: MediaQuery(
            data: MediaQueryData(
              size: size,
              textScaler: TextScaler.linear(textScale),
            ),
            child: const ChatScreen(),
          ),
        ),
      ),
    );
    await pumpFrames(tester);
    return HistoryChatHarness(tester, fakeApi, container, speaker);
  }

  Future<void> openSession(String sessionId) async {
    await container.read(chatProvider.notifier).openSession(sessionId);
    await pumpFrames(tester, frames: 8);
  }
}
