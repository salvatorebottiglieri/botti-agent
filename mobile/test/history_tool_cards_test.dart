/// Reopened history tool cards: stored rows rebuilt into turns, tool cards,
/// outcomes, arguments and the final answer, without plain tool-result bubbles.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/history_cache.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';
import 'support/history_harness.dart';

void main() {
  group('history reconstruction', () {
    test('groups a user turn with tool cards, results and the answer into one turn', () {
      final startedAt = DateTime.utc(2026, 12, 28, 14, 1);
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'Read the notes'),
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
          createdAt: startedAt,
        ),
        historyToolResult('m3', 'forty lines', toolCallId: 'call_1'),
        historyToolResult('m4', 'Error: command not found', toolCallId: 'call_2'),
        historyAssistant('m5', 'Here is the summary.'),
      ]);

      expect(state.turns, hasLength(1));
      final turn = state.turns.single;
      expect(turn.id, 'history-u1');
      expect(turn.userMessage, 'Read the notes');
      expect(turn.status, TurnStatus.complete);
      expect(turn.parts.map((part) => part.runtimeType), <Type>[
        ToolPart,
        ToolPart,
        TextPart,
      ]);
      final tools = historyTools(turn);
      expect(tools.map((tool) => tool.id), <String>[
        'history-m2-tool-call_1',
        'history-m2-tool-call_2',
      ]);
      expect(tools[0].toolName, 'file_read');
      expect(tools[0].toolCallId, 'call_1');
      expect(tools[0].startedAt, startedAt);
      expect(tools[0].arguments, <String, Object?>{'path': 'notes.md'});
      expect(tools[0].success, isTrue);
      expect(tools[0].output, 'forty lines');
      expect(tools[0].error, isNull);
      expect(tools[1].toolName, 'shell');
      expect(tools[1].toolCallId, 'call_2');
      expect(tools[1].arguments, <String, Object?>{'command': 'wc -l'});
      expect(tools[1].success, isFalse);
      expect(tools[1].error, 'command not found');
      expect(tools[1].output, isNull);

      final text = turn.parts.whereType<TextPart>().single;
      expect(text.id, 'history-m5');
      expect(text.text, 'Here is the summary.');
      expect(turn.answerMarkdown, 'Here is the summary.');
      // A tool_result never becomes a TextPart.
      expect(
        turn.parts.whereType<TextPart>().map((part) => part.text),
        isNot(contains('forty lines')),
      );
      expect(turn.parts.whereType<TextPart>().map((part) => part.text), hasLength(1));
    });

    test('infers success from content, preserves an empty output and strips only Error: ', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'run three'),
        historyToolCalls(
          'm2',
          const <ToolCall>[
            ToolCall(id: 'c1', name: 'shell', arguments: <String, Object?>{'cmd': 'a'}),
            ToolCall(id: 'c2', name: 'shell', arguments: <String, Object?>{'cmd': 'b'}),
            ToolCall(id: 'c3', name: 'shell', arguments: <String, Object?>{'cmd': 'c'}),
          ],
        ),
        historyToolResult('m3', 'Error: boom: detail', toolCallId: 'c1'),
        historyToolResult('m4', '', toolCallId: 'c2'),
        historyToolResult('m5', 'Error:no space', toolCallId: 'c3'),
      ]);

      final tools = historyTools(state.turns.single);
      expect(tools[0].success, isFalse);
      expect(tools[0].error, 'boom: detail');
      expect(tools[0].output, isNull);
      expect(tools[1].success, isTrue);
      expect(tools[1].output, '');
      expect(tools[1].error, isNull);
      expect(tools[2].success, isTrue);
      expect(tools[2].output, 'Error:no space');
      expect(tools[2].error, isNull);
    });

    test('preserves arguments and ids, falling back to call index and epoch time', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'read'),
        historyToolCalls(
          'm2',
          const <ToolCall>[
            ToolCall(
              id: 'call_a',
              name: 'file_read',
              arguments: <String, Object?>{'path': 'README.md', 'limit': 2},
            ),
          ],
          createdAt: DateTime.utc(2026, 12, 28, 9, 30),
        ),
        historyToolCalls(
          'm3',
          const <ToolCall>[ToolCall(id: '', name: 'shell')],
        ),
      ]);

      final tools = historyTools(state.turns.single);
      expect(tools[0].id, 'history-m2-tool-call_a');
      expect(tools[0].arguments, <String, Object?>{'path': 'README.md', 'limit': 2});
      expect(tools[0].startedAt, DateTime.utc(2026, 12, 28, 9, 30));
      expect(tools[1].id, 'history-m3-tool-0');
      expect(tools[1].toolName, 'shell');
      expect(tools[1].arguments, isEmpty);
      expect(tools[1].startedAt, DateTime.fromMillisecondsSinceEpoch(0, isUtc: true));
    });

    test('matches results to calls by tool_call_id even when results arrive out of order', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'run three'),
        historyToolCalls(
          'm2',
          const <ToolCall>[
            ToolCall(id: 'call_a', name: 'first'),
            ToolCall(id: 'call_b', name: 'second'),
            ToolCall(id: 'call_c', name: 'third'),
          ],
        ),
        historyToolResult('m3', 'out c', toolCallId: 'call_c'),
        historyToolResult('m4', 'out a', toolCallId: 'call_a'),
        historyToolResult('m5', 'Error: out b', toolCallId: 'call_b'),
      ]);

      final tools = historyTools(state.turns.single);
      expect(tools.map((tool) => tool.toolCallId), <String>['call_a', 'call_b', 'call_c']);
      expect(tools[0].success, isTrue);
      expect(tools[0].output, 'out a');
      expect(tools[1].success, isFalse);
      expect(tools[1].error, 'out b');
      expect(tools[2].success, isTrue);
      expect(tools[2].output, 'out c');
    });

    test('pairs legacy results without tool_call_id with the next unresolved card in order', () {
      final state = historyFromConversation(<ChatMessage>[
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
      ]);

      final tools = historyTools(state.turns.single);
      expect(tools[0].success, isTrue);
      expect(tools[0].output, 'first output');
      expect(tools[1].success, isTrue);
      expect(tools[1].output, 'second output');
      expect(tools[2].resolved, isFalse);
      expect(tools[2].success, isNull);
      expect(tools[2].output, isNull);
      expect(tools[2].error, isNull);
    });

    test('drops an orphan result with an unknown call id and a legacy result with no card', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'read'),
        historyToolCalls('m2', const <ToolCall>[ToolCall(id: 'call_a', name: 'file_read')]),
        historyToolResult('m3', 'orphan output', toolCallId: 'unknown'),
        historyToolResult('m4', 'real output', toolCallId: 'call_a'),
        historyToolResult('m5', 'late legacy output'),
      ]);

      expect(state.turns, hasLength(1));
      final turn = state.turns.single;
      final tools = historyTools(turn);
      expect(tools, hasLength(1));
      expect(tools.single.success, isTrue);
      expect(tools.single.output, 'real output');
      expect(turn.parts.whereType<TextPart>(), isEmpty);
      expect(turn.answerMarkdown, isEmpty);

      final noCards = historyFromConversation(<ChatMessage>[
        historyUser('u2', 'hi'),
        historyToolResult('m6', 'orphan only', toolCallId: 'missing'),
      ]);
      expect(noCards.turns, hasLength(1));
      expect(noCards.turns.single.userMessage, 'hi');
      expect(noCards.turns.single.parts, isEmpty);
      expect(noCards.turns.single.answerMarkdown, isEmpty);
    });

    test('leaves an unmatched call unresolved without inventing an outcome', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'run two'),
        historyToolCalls(
          'm2',
          const <ToolCall>[
            ToolCall(id: 'call_a', name: 'first'),
            ToolCall(id: 'call_b', name: 'second'),
          ],
        ),
        historyToolResult('m3', 'only a', toolCallId: 'call_a'),
      ]);

      final tools = historyTools(state.turns.single);
      expect(tools[0].resolved, isTrue);
      expect(tools[0].output, 'only a');
      expect(tools[1].resolved, isFalse);
      expect(tools[1].success, isNull);
      expect(tools[1].output, isNull);
      expect(tools[1].error, isNull);
      expect(tools[1].outcomeText, isNull);
    });

    test('groups several user turns and matches cards only inside their own turn', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'first question'),
        historyToolCalls('m2', const <ToolCall>[ToolCall(id: 'call_1', name: 'file_read')]),
        historyToolResult('m3', 'one', toolCallId: 'call_1'),
        historyAssistant('m4', 'answer one'),
        historyUser('u2', 'second question'),
        historyToolResult('m5', 'stray from turn one', toolCallId: 'call_1'),
        historyToolCalls('m6', const <ToolCall>[ToolCall(id: 'call_2', name: 'web_search')]),
        historyToolResult('m7', 'two', toolCallId: 'call_2'),
        historyAssistant('m8', 'answer two'),
      ]);

      expect(state.turns, hasLength(2));
      final first = state.turns[0];
      final second = state.turns[1];
      expect(first.id, 'history-u1');
      expect(first.userMessage, 'first question');
      expect(first.parts.map((part) => part.runtimeType), <Type>[ToolPart, TextPart]);
      expect(historyTools(first).single.toolCallId, 'call_1');
      expect(historyTools(first).single.output, 'one');
      expect(first.answerMarkdown, 'answer one');

      expect(second.id, 'history-u2');
      expect(second.userMessage, 'second question');
      expect(second.parts.map((part) => part.runtimeType), <Type>[ToolPart, TextPart]);
      expect(historyTools(second), hasLength(1));
      expect(historyTools(second).single.toolCallId, 'call_2');
      expect(historyTools(second).single.output, 'two');
      expect(second.answerMarkdown, 'answer two');
      expect(second.parts.whereType<TextPart>().map((part) => part.text),
          isNot(contains('stray from turn one')));
    });

    test('ignores empty assistant rows and never emits an empty turn', () {
      final state = historyFromConversation(<ChatMessage>[
        historyAssistant('empty0', ''),
        historyUser('u1', 'hello'),
        historyAssistant('empty1', ''),
        historyAssistant('empty2', '   '),
        ChatMessage(id: 'empty3', role: 'assistant', content: ''),
      ]);

      expect(state.turns, hasLength(1));
      final turn = state.turns.single;
      expect(turn.id, 'history-u1');
      expect(turn.userMessage, 'hello');
      expect(turn.parts, isEmpty);
      expect(turn.status, TurnStatus.complete);

      final onlyEmpty = historyFromConversation(<ChatMessage>[
        historyAssistant('e1', ''),
        historyAssistant('e2', '   '),
      ]);
      expect(onlyEmpty.turns, isEmpty);
    });

    test('starts a synthetic empty-user turn for a non-user row before any user', () {
      final state = historyFromConversation(<ChatMessage>[
        historyAssistant('m1', 'Leading answer'),
        historyUser('u1', 'later question'),
      ]);

      expect(state.turns, hasLength(2));
      expect(state.turns[0].userMessage, isEmpty);
      expect(state.turns[0].parts.whereType<TextPart>().single.text, 'Leading answer');
      expect(state.turns[1].id, 'history-u1');
      expect(state.turns[1].userMessage, 'later question');
    });

    test('splits ThinkText reasoning from the answer and keeps tool output out of it', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'why?'),
        historyToolCalls('m2', const <ToolCall>[ToolCall(id: 'call_1', name: 'file_read')]),
        historyToolResult('m3', 'tool output secret', toolCallId: 'call_1'),
        historyAssistant('m4', '<think >internal reasoning</think >Final answer.'),
      ]);

      final turn = state.turns.single;
      expect(turn.reasoning, 'internal reasoning');
      expect(turn.answerMarkdown, 'Final answer.');
      expect(turn.parts.whereType<TextPart>().single.text, 'Final answer.');
      expect(turn.answerMarkdown, isNot(contains('tool output secret')));
      expect(turn.answerMarkdown, isNot(contains('internal reasoning')));
      expect(turn.parts.whereType<TextPart>().single.text, isNot(contains('<think')));
    });

    test('appends consecutive assistant text to one TextPart and joins reasoning with newlines', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'tell me'),
        historyAssistant('m2', '<think >first thought</think >Part one. '),
        historyAssistant('m3', '<think >second thought</think >Part two.'),
      ]);

      final turn = state.turns.single;
      final texts = turn.parts.whereType<TextPart>().toList(growable: false);
      expect(texts, hasLength(1));
      expect(texts.single.id, 'history-m2');
      expect(texts.single.text, 'Part one. Part two.');
      expect(turn.reasoning, 'first thought\nsecond thought');
      expect(turn.answerMarkdown, 'Part one. Part two.');
    });

    test('starts a new TextPart when the previous part is not text', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'read then answer'),
        historyAssistant('m2', 'Before '),
        historyToolCalls('m3', const <ToolCall>[ToolCall(id: 'call_1', name: 'file_read')]),
        historyToolResult('m4', 'content', toolCallId: 'call_1'),
        historyAssistant('m5', 'After'),
      ]);

      final turn = state.turns.single;
      expect(turn.parts.map((part) => part.runtimeType), <Type>[
        TextPart,
        ToolPart,
        TextPart,
      ]);
      final texts = turn.parts.whereType<TextPart>().toList(growable: false);
      expect(texts[0].id, 'history-m2');
      expect(texts[0].text, 'Before ');
      expect(texts[1].id, 'history-m5');
      expect(texts[1].text, 'After');
      expect(turn.answerMarkdown, 'Before \nAfter');
    });

    test('round-trips reconstructed tool card arguments through the history cache', () {
      final state = historyFromConversation(<ChatMessage>[
        historyUser('u1', 'read'),
        historyToolCalls(
          'm2',
          const <ToolCall>[
            ToolCall(
              id: 'call_1',
              name: 'file_read',
              arguments: <String, Object?>{'path': 'notes.md', 'limit': 3},
            ),
          ],
        ),
        historyToolResult('m3', 'forty lines', toolCallId: 'call_1'),
        historyAssistant('m4', 'Done.'),
      ]);
      final history = CachedHistory(
        baseUrl: 'http://10.0.2.2:8000',
        cachedAt: DateTime.utc(2026, 12, 28, 14, 2),
        sessions: const <Session>[Session(id: 'session-1', state: 'active')],
        turns: <String, List<CachedTurn>>{
          'session-1': <CachedTurn>[CachedTurn.fromTurn(state.turns.single)],
        },
      );

      final decoded = jsonDecode(jsonEncode(history.toJson())) as Map<String, dynamic>;
      final restored = CachedHistory.fromJson(
        Map<String, Object?>.from(decoded),
        baseUrl: 'http://10.0.2.2:8000',
      );

      expect(restored, isNotNull);
      final restoredTurn = restored!.turns['session-1']!.single;
      final tool = restoredTurn.parts.whereType<ToolPart>().single;
      expect(tool.arguments, <String, Object?>{'path': 'notes.md', 'limit': 3});
      expect(tool.output, 'forty lines');
      expect(restoredTurn.parts.whereType<TextPart>().single.text, 'Done.');
    });
  });

  group('history open and reconcile', () {
    setUpAll(serveTestAssets);

    testWidgets('cached open then server truth keeps one tool card per call', (tester) async {
      final gate = Completer<void>();
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: storedToolSession(),
      )..getSessionGate = gate;
      final cache = MemoryHistoryCache(
        cachedHistoryFor('session-1', <CachedTurn>[cachedToolTurn()]),
      );
      final chat = await HistoryChatHarness.pump(tester, api: api, historyCache: cache);

      final opening = chat.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester);
      final cached = chat.container.read(chatProvider);
      expect(cached.stale, isTrue);
      expect(find.byType(ToolCard), findsNWidgets(2));
      expect(find.text('cached output'), findsOneWidget);
      expect(
        tester
            .widgetList<ToolCard>(find.byType(ToolCard))
            .map((card) => card.part.arguments),
        <Map<String, Object?>?>[
          <String, Object?>{'path': 'notes.md'},
          <String, Object?>{'command': 'wc -l'},
        ],
      );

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
        <String>['Here is the summary.'],
      );
    });

    testWidgets('reconcile after a cut turn keeps one tool card per call', (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: storedToolSession(),
      );
      final cache = MemoryHistoryCache(
        cachedHistoryFor('session-1', <CachedTurn>[
          cachedToolTurn(
            status: TurnStatus.disconnected,
            answer: 'Unconfirmed tail',
          ),
        ]),
      );
      final chat = await HistoryChatHarness.pump(tester, api: api, historyCache: cache);

      await chat.openSession('session-1');

      expect(api.getSessionCalls, 1);
      expect(api.resumeCalls, 0);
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
      expect(find.text('Unconfirmed tail'), findsNothing);
      expect(
        tester.widgetList<TextRun>(find.byType(TextRun)).map((run) => run.part.text),
        <String>['Here is the summary.'],
      );
      expect(chat.container.read(chatProvider).turns.single.status, TurnStatus.incomplete);
    });
  });

  group('history tool card widget', () {
    setUpAll(serveTestAssets);

    testWidgets('reopened session renders tool cards and expands arguments above output',
        (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: storedToolSession(),
      );
      final chat = await HistoryChatHarness.pump(tester, api: api);
      await chat.openSession('session-1');

      expect(find.byType(ToolCard), findsNWidgets(2));
      expect(find.text('file read'), findsOneWidget);
      expect(find.text('shell'), findsOneWidget);
      expect(find.byIcon(Icons.check_rounded), findsOneWidget);
      expect(find.byIcon(Icons.close_rounded), findsOneWidget);
      expect(find.text('forty lines'), findsOneWidget);
      expect(find.text('command failed'), findsOneWidget);
      // Collapsed: no arguments or output block is open.
      expect(find.text('Arguments'), findsNothing);
      expect(
        find.descendant(of: find.byType(ToolCard), matching: find.byType(SelectableText)),
        findsNothing,
      );
      // The tool result never becomes a plain assistant text bubble.
      final runs = tester.widgetList<TextRun>(find.byType(TextRun)).toList(growable: false);
      expect(runs.map((run) => run.part.text), <String>['Here is the summary.']);
      expect(runs.any((run) => run.part.text.contains('forty lines')), isFalse);
      expect(runs.any((run) => run.part.text.contains('command failed')), isFalse);

      await tester.tap(find.byType(ToolCard).first);
      await pumpFrames(tester);

      expect(find.text('Arguments'), findsOneWidget);
      expect(find.text('{"path":"notes.md"}'), findsOneWidget);
      expect(find.text('forty lines\nsecond line'), findsOneWidget);
      expect(
        tester.getTopLeft(find.text('Arguments')).dy,
        lessThan(tester.getTopLeft(find.text('forty lines\nsecond line')).dy),
      );
      final expandedCard = find.byType(ToolCard).first;
      expect(
        find.descendant(of: expandedCard, matching: find.byType(SelectableText)),
        findsNWidgets(2),
      );
    });

    testWidgets('a card without arguments expands to its output alone', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: CortexTheme.dark(),
          home: Scaffold(
            body: SingleChildScrollView(
              child: ToolCard(
                part: ToolPart(
                  id: 'tool-1',
                  toolName: 'file_read',
                  toolCallId: 'call-1',
                  startedAt: DateTime.utc(2026, 12, 28, 14, 1),
                  durationMs: 5,
                  success: true,
                  output: 'plain output',
                ),
              ),
            ),
          ),
        ),
      );
      await pumpFrames(tester);

      await tester.tap(find.byType(ToolCard));
      await pumpFrames(tester);

      expect(find.text('Arguments'), findsNothing);
      expect(
        tester.widget<SelectableText>(find.byType(SelectableText)).data,
        'plain output',
      );
    });

    testWidgets('read aloud on a reopened tool turn speaks only the answer', (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: storedToolSession(),
      );
      final chat = await HistoryChatHarness.pump(tester, api: api);
      await chat.openSession('session-1');

      expect(find.byTooltip('Read aloud'), findsOneWidget);
      await tester.tap(find.byTooltip('Read aloud'));
      await pumpFrames(tester);

      expect(chat.speaker.spokenTexts, <String>['Here is the summary.']);
      expect(chat.speaker.spokenTexts.any((text) => text.contains('forty lines')), isFalse);
      expect(chat.speaker.spokenTexts.any((text) => text.contains('command failed')), isFalse);
      expect(chat.speaker.spokenTexts.any((text) => text.contains('private plan')), isFalse);
    });

    testWidgets('reopened tool card with arguments fits 320 dp at text scale 2.0',
        (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: storedToolSession(),
      );
      final chat = await HistoryChatHarness.pump(
        tester,
        api: api,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      await chat.openSession('session-1');

      expect(tester.takeException(), isNull);
      expect(find.byType(ToolCard), findsNWidgets(2));
      await tester.ensureVisible(find.byType(ToolCard).first);
      await tester.pump();
      await tester.tap(find.byType(ToolCard).first);
      await pumpFrames(tester, frames: 6);

      expect(tester.takeException(), isNull);
      expect(find.text('Arguments'), findsOneWidget);
    });
  });
}
