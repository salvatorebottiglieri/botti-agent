/// The demo of reconstructed history tool cards (#279), driven through the
/// public Dart seams: the real `ChatMessage`/`ToolCall` parsing,
/// `ChatState.fromConversation`, `ChatController`, history cache codec,
/// `ChatScreen` and `ToolCard`, with the existing fake API, cache and speaker
/// doubles.
///
/// Each test names the acceptance criterion it shows so the demo script
/// (`tests/app/demo/mobile-history-tool-cards.py`) can match them in the output.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/history_harness.dart';

List<ChatMessage> _storedToolSession() => storedToolSession(
      userMessage: 'Read the notes',
      firstOutput: 'forty lines',
      answer: 'The answer.',
    );

CachedTurn _cachedToolTurn() => cachedToolTurn(
      userMessage: 'Read the notes',
      answer: 'The answer.',
    );

void main() {
  setUpAll(serveTestAssets);

  test('AC-2 — ChatMessage and ToolCall parse tool fields leniently', () {
    final assistant = ChatMessage.fromJson(<String, dynamic>{
      'id': 'm2',
      'role': 'assistant',
      'content': '',
      'tool_calls': <Object?>[
        <String, dynamic>{
          'id': 'call_1',
          'name': 'file_read',
          'arguments': <String, dynamic>{'path': 'notes.md'},
        },
        <String, dynamic>{
          'id': 'call_2',
          'name': 'shell',
          'arguments': '{"command":"wc -l"}',
        },
      ],
    });
    expect(assistant.toolCalls, hasLength(2));
    expect(assistant.toolCalls[0].id, 'call_1');
    expect(assistant.toolCalls[0].name, 'file_read');
    expect(assistant.toolCalls[0].arguments, <String, Object?>{'path': 'notes.md'});
    expect(assistant.toolCalls[1].arguments, <String, Object?>{'command': 'wc -l'});
    expect(assistant.toolCallId, isNull);

    final result = ChatMessage.fromJson(<String, dynamic>{
      'id': 'm3',
      'role': 'tool_result',
      'content': 'hello',
      'tool_call_id': 'call_1',
    });
    expect(result.toolCallId, 'call_1');
    expect(result.isToolResult, isTrue);

    final malformed = ChatMessage.fromJson(<String, dynamic>{
      'id': 'm4',
      'role': 'assistant',
      'content': '',
      'tool_calls': <Object?>[
        'not a map',
        <String, dynamic>{'name': 'shell', 'arguments': 'not json'},
        <String, dynamic>{'id': 'call_3', 'name': 'web', 'arguments': <Object?>[1, 2]},
      ],
      'tool_call_id': 7,
    });
    expect(malformed.toolCalls.map((call) => call.id), <String>['', 'call_3']);
    expect(malformed.toolCalls[0].name, 'shell');
    expect(malformed.toolCalls[0].arguments, isEmpty);
    expect(malformed.toolCallId, isNull);

    final legacy = ChatMessage.fromJson(<String, dynamic>{
      'id': 'm5',
      'role': 'assistant',
      'content': 'plain answer',
      'tool_calls': 'not a list',
    });
    expect(legacy.toolCalls, isEmpty);
    expect(legacy.toolCallId, isNull);
  });

  test('AC-3 — reopened history groups messages per user turn with no plain tool_result text',
      () {
    final state = historyFromConversation(<ChatMessage>[
      ..._storedToolSession(),
      historyUser('u2', 'And the second one?'),
      historyToolCalls('m6', const <ToolCall>[ToolCall(id: 'call_3', name: 'web_search')]),
      historyToolResult('m7', 'three results', toolCallId: 'call_3'),
      historyAssistant('m8', 'Second answer.'),
    ]);

    expect(state.turns, hasLength(2));
    final first = state.turns[0];
    expect(first.id, 'history-u1');
    expect(first.userMessage, 'Read the notes');
    expect(first.status, TurnStatus.complete);
    expect(first.parts.map((part) => part.runtimeType), <Type>[
      ToolPart,
      ToolPart,
      TextPart,
    ]);
    expect(first.parts.whereType<TextPart>().single.text, 'The answer.');
    expect(first.parts.whereType<TextPart>().single.text.contains('forty lines'), isFalse);
    expect(first.parts.whereType<TextPart>().single.text.contains('command failed'), isFalse);

    final second = state.turns[1];
    expect(second.id, 'history-u2');
    expect(second.userMessage, 'And the second one?');
    expect(second.parts.map((part) => part.runtimeType), <Type>[ToolPart, TextPart]);
    expect(historyTools(second).single.toolCallId, 'call_3');
    expect(historyTools(second).single.output, 'three results');
    expect(second.parts.whereType<TextPart>().single.text, 'Second answer.');
  });

  testWidgets('AC-4 — stored tool calls become success and failure ToolCard cards',
      (tester) async {
    final api = FakeCortexApi(
      session: const Session(id: 'session-1', state: 'active'),
      storedMessages: _storedToolSession(),
    );
    final chat = await HistoryChatHarness.pump(
      tester,
      api: api,
      size: const Size(420, 1200),
    );
    await chat.openSession('session-1');

    expect(find.byType(ToolCard), findsNWidgets(2));
    expect(find.text('file read'), findsOneWidget);
    expect(find.text('shell'), findsOneWidget);
    expect(find.byIcon(Icons.check_rounded), findsOneWidget);
    expect(find.byIcon(Icons.close_rounded), findsOneWidget);
    expect(find.text('forty lines'), findsOneWidget);
    expect(find.text('command failed'), findsOneWidget);

    final cards = tester.widgetList<ToolCard>(find.byType(ToolCard)).toList(growable: false);
    final parts = cards.map((card) => card.part).toList(growable: false);
    expect(parts[0].toolCallId, 'call_1');
    expect(parts[0].arguments, <String, Object?>{'path': 'notes.md'});
    expect(parts[0].success, isTrue);
    expect(parts[0].output, 'forty lines');
    expect(parts[1].toolCallId, 'call_2');
    expect(parts[1].arguments, <String, Object?>{'command': 'wc -l'});
    expect(parts[1].success, isFalse);
    expect(parts[1].error, 'command failed');
    expect(parts[1].output, isNull);

    await tester.tap(find.byType(ToolCard).first);
    await pumpFrames(tester);
    expect(find.text('Arguments'), findsOneWidget);
    expect(find.text('{"path":"notes.md"}'), findsOneWidget);
  });

  test('AC-5 — legacy id-less results, orphans and unmatched calls reconstruct safely', () {
    final legacy = historyFromConversation(<ChatMessage>[
      historyUser('u1', 'run three'),
      historyToolCalls(
        'm2',
        const <ToolCall>[
          ToolCall(id: 'call_a', name: 'first'),
          ToolCall(id: 'call_b', name: 'second'),
          ToolCall(id: 'call_c', name: 'third'),
        ],
      ),
      historyToolResult('m3', 'first output'),
      historyToolResult('m4', 'second output'),
      historyToolResult('m5', 'orphan output', toolCallId: 'no_such_call'),
    ]);
    final tools = historyTools(legacy.turns.single);
    expect(tools, hasLength(3));
    expect(tools[0].output, 'first output');
    expect(tools[1].output, 'second output');
    expect(tools[2].resolved, isFalse);
    expect(tools[2].success, isNull);
    expect(tools[2].output, isNull);
    expect(tools[2].error, isNull);
    expect(legacy.turns.single.parts.whereType<TextPart>(), isEmpty);

    final orphanOnly = historyFromConversation(<ChatMessage>[
      historyUser('u2', 'hi'),
      historyToolResult('m6', 'orphan only', toolCallId: 'missing'),
    ]);
    expect(orphanOnly.turns, hasLength(1));
    expect(orphanOnly.turns.single.userMessage, 'hi');
    expect(orphanOnly.turns.single.parts, isEmpty);

    final unmatched = historyFromConversation(<ChatMessage>[
      historyUser('u3', 'run two'),
      historyToolCalls(
        'm7',
        const <ToolCall>[
          ToolCall(id: 'call_x', name: 'first'),
          ToolCall(id: 'call_y', name: 'second'),
        ],
      ),
      historyToolResult('m8', 'only x', toolCallId: 'call_x'),
    ]);
    final pair = historyTools(unmatched.turns.single);
    expect(pair[0].success, isTrue);
    expect(pair[0].output, 'only x');
    expect(pair[1].resolved, isFalse);
    expect(pair[1].outcomeText, isNull);
  });

  testWidgets('AC-6 — final answer and reasoning stay out of tool output on read-aloud',
      (tester) async {
    final api = FakeCortexApi(
      session: const Session(id: 'session-1', state: 'active'),
      storedMessages: _storedToolSession(),
    );
    final chat = await HistoryChatHarness.pump(
      tester,
      api: api,
      size: const Size(420, 1200),
    );
    await chat.openSession('session-1');

    final turn = chat.container.read(chatProvider).turns.single;
    expect(turn.reasoning, 'private plan');
    expect(turn.answerMarkdown, 'The answer.');
    expect(turn.answerMarkdown, isNot(contains('forty lines')));
    expect(turn.answerMarkdown, isNot(contains('command failed')));
    expect(turn.answerMarkdown, isNot(contains('private plan')));
    expect(turn.parts.whereType<TextPart>().single.text, 'The answer.');

    await tester.tap(find.byTooltip('Read aloud'));
    await pumpFrames(tester);
    expect(chat.speaker.spokenTexts, <String>['The answer.']);
    expect(chat.speaker.spokenTexts.any((text) => text.contains('forty lines')), isFalse);
    expect(chat.speaker.spokenTexts.any((text) => text.contains('command failed')), isFalse);
    expect(chat.speaker.spokenTexts.any((text) => text.contains('private plan')), isFalse);
  });

  testWidgets('AC-7 — arguments survive the history cache and reconcile keeps one card per call',
      (tester) async {
    // The codec round-trips ToolPart.arguments through JSON.
    final cached = cachedHistoryFor('session-1', <CachedTurn>[_cachedToolTurn()]);
    final decoded = jsonDecode(jsonEncode(cached.toJson())) as Map<String, dynamic>;
    final restored = CachedHistory.fromJson(
      Map<String, Object?>.from(decoded),
      baseUrl: historyPairing.baseUrl,
    );
    expect(restored, isNotNull);
    final restoredTools = restored!.turns['session-1']!.single.parts.whereType<ToolPart>().toList();
    expect(restoredTools.map((tool) => tool.arguments), <Map<String, Object?>?>[
      <String, Object?>{'path': 'notes.md'},
      <String, Object?>{'command': 'wc -l'},
    ]);

    // Opening the cached session under the saved banner, then server truth,
    // leaves exactly one card per stored call with the stored arguments.
    final gate = Completer<void>();
    final api = FakeCortexApi(
      session: const Session(id: 'session-1', state: 'active'),
      storedMessages: _storedToolSession(),
    )..getSessionGate = gate;
    final cache = MemoryHistoryCache(
      cachedHistoryFor('session-1', <CachedTurn>[_cachedToolTurn()]),
    );
    final chat = await HistoryChatHarness.pump(
      tester,
      api: api,
      historyCache: cache,
      size: const Size(420, 1200),
    );
    final opening = chat.container.read(chatProvider.notifier).openSession('session-1');
    await pumpFrames(tester);

    expect(chat.container.read(chatProvider).stale, isTrue);
    expect(find.byType(ToolCard), findsNWidgets(2));
    expect(find.text('cached output'), findsOneWidget);

    gate.complete();
    await opening;
    await pumpFrames(tester, frames: 8);

    final reconciled = chat.container.read(chatProvider);
    expect(reconciled.stale, isFalse);
    expect(api.getSessionCalls, 1);
    expect(find.byType(ToolCard), findsNWidgets(2));
    final cards = tester.widgetList<ToolCard>(find.byType(ToolCard)).toList(growable: false);
    expect(cards.map((card) => card.part.id), <String>[
      'history-m2-tool-call_1',
      'history-m2-tool-call_2',
    ]);
    expect(cards.map((card) => card.part.arguments), <Map<String, Object?>?>[
      <String, Object?>{'path': 'notes.md'},
      <String, Object?>{'command': 'wc -l'},
    ]);
    expect(find.text('cached output'), findsNothing);
    expect(find.text('forty lines'), findsOneWidget);
    expect(find.text('command failed'), findsOneWidget);
    expect(
      tester.widgetList<TextRun>(find.byType(TextRun)).map((run) => run.part.text),
      <String>['The answer.'],
    );
  });

  test('AC-8 — docs state the reconstruction and the route plus contract suites exist', () {
    final docs = File('../docs/specs/mobile-app.md').readAsStringSync();
    for (final phrase in <String>[
      'reconstructs the same turn shape from the stored rows',
      'ChatState.fromConversation',
      '`tool_call_id`',
      'never renders as a plain text bubble',
    ]) {
      expect(docs, contains(phrase), reason: 'mobile-app.md states $phrase');
    }
    for (final path in <String>[
      '../tests/unit/api/test_sessions_routes.py',
      '../tests/unit/test_mobile_history_tool_cards_contract.py',
      'test/history_tool_cards_test.dart',
    ]) {
      expect(File(path).existsSync(), isTrue, reason: '$path exists');
    }
  });
}
