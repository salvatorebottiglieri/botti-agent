/// The chat turn: streaming text, the tool timeline, the frozen ask and
/// consent cards, the error frame, and the dropped connection.
library;

import 'dart:async';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/consent.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/history_cache.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

/// A chat screen with a fake API, at a chosen size and text scale.
class ChatHarness {
  ChatHarness(this.tester, this.api);

  final WidgetTester tester;
  final FakeCortexApi api;

  static Future<ChatHarness> pump(
    WidgetTester tester, {
    FakeCortexApi? api,
    HistoryCache? historyCache,
    Size size = const Size(420, 880),
    double textScale = 1.0,
  }) async {
    final fake = api ?? FakeCortexApi();
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
          cortexApiProvider.overrideWithValue(fake),
          historyCacheProvider.overrideWithValue(historyCache ?? MemoryHistoryCache()),
        ],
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
    return ChatHarness(tester, fake);
  }

  Future<void> send(String text) async {
    await tester.enterText(find.byType(TextField), text);
    await tester.pump();
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 3);
  }

  /// Emit one frame and settle the frame it causes.
  Future<void> emit(TurnEvent event) async {
    api.emit(event);
    await pumpFrames(tester);
  }

  String get lastSent => api.sentMessages.last;

  ProviderContainer get container =>
      ProviderScope.containerOf(tester.element(find.byType(ChatScreen)));

  ChatState get chatState => container.read(chatProvider);
}

Future<FakeCortexApi> pumpShell(
  WidgetTester tester,
  FakeCortexApi api, {
  HistoryCache? historyCache,
}) async {
  tester.view.physicalSize = const Size(420, 900);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(api),
        historyCacheProvider.overrideWithValue(historyCache ?? MemoryHistoryCache()),
      ],
      child: const CortexApp(),
    ),
  );
  await pumpFrames(tester, frames: 6);
  return api;
}

CachedHistory cachedHistory({
  required List<Session> sessions,
  required Map<String, List<CachedTurn>> turns,
  DateTime? cachedAt,
}) {
  return CachedHistory(
    baseUrl: _pairing.baseUrl,
    cachedAt: cachedAt ?? DateTime(2026, 12, 28, 14, 2),
    sessions: sessions,
    turns: turns,
  );
}

/// The send button, which carries a tooltip and its own semantics label.
Finder sendButtonFinder() => find
    .ancestor(of: find.byTooltip('Send message'), matching: find.byType(IconButton))
    .first;

/// The text of a [TextRun]'s rich text, caret excluded.
List<String> textRuns(WidgetTester tester) {
  return tester
      .widgetList<RichText>(find.byType(RichText))
      .map((rich) => rich.text.toPlainText())
      .toList(growable: false);
}

bool hasTextRun(WidgetTester tester, String text) =>
    tester.widgetList<TextRun>(find.byType(TextRun)).any((run) => run.part.text == text);

void main() {
  setUpAll(serveTestAssets);

  group('streaming text', () {
    testWidgets('deltas append to one run, with the caret while live', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');

      await chat.emit(const TextDeltaEvent('Hel'));
      expect(hasTextRun(tester, 'Hel'), isTrue);
      expect(find.byType(StreamingCaret), findsOneWidget);

      await chat.emit(const TextDeltaEvent('lo there'));
      expect(hasTextRun(tester, 'Hello there'), isTrue);
      // One run, not one bubble per delta.
      expect(find.byType(TextRun), findsOneWidget);
      expect(textRuns(tester).any((t) => t.startsWith('Hello there')), isTrue);

      await chat.emit(
        const TurnDoneEvent(finalMessage: 'Hello there', toolCalls: <String>[], iterations: 1),
      );
      expect(find.byType(StreamingCaret), findsNothing);
      expect(find.textContaining('1 iteration · no tools'), findsOneWidget);
    });

    testWidgets('markdown arrives mid-stream: no crash, no marker, caret at the end',
        (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('what did you fix?');

      // Half a fence is what the first delta of a code answer looks like.
      await chat.emit(const TextDeltaEvent('Fixed\n\n```dart\nfinal x = '));
      await pumpFrames(tester);
      expect(tester.takeException(), isNull);
      expect(
        tester.widgetList<SelectableText>(find.byType(SelectableText)).map((w) => w.data),
        contains('final x = '),
      );
      expect(find.byType(StreamingCaret), findsOneWidget);

      await chat.emit(const TextDeltaEvent('1;\n```\n\nDone, and **not** `red`.'));
      await pumpFrames(tester);
      expect(tester.takeException(), isNull);
      expect(hasTextRun(tester, 'Fixed\n\n```dart\nfinal x = 1;\n```\n\nDone, and **not** `red`.'),
          isTrue);
      // The fence closed: still one code block, its markers never drawn.
      expect(
        tester.widgetList<SelectableText>(find.byType(SelectableText)).map((w) => w.data),
        contains('final x = 1;'),
      );
      expect(find.byType(StreamingCaret), findsOneWidget);
    });

    testWidgets('thinking with no text yet shows the thinking state, not a bubble',
        (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('what is on my plate?');

      await chat.emit(const ThinkingEvent('Working on it'));
      expect(find.byType(ThinkingRow), findsOneWidget);
      expect(find.byType(TextRun), findsNothing);

      await chat.emit(const TextDeltaEvent('Three things.'));
      expect(find.byType(ThinkingRow), findsNothing);
      expect(hasTextRun(tester, 'Three things.'), isTrue);
    });
  });

  group('tool timeline', () {
    testWidgets('a tool card grows on start, resolves in place on done', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('read the notes');

      await chat.emit(const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'));
      expect(find.byType(ToolCard), findsOneWidget);
      expect(find.text('file read'), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.byIcon(Icons.check_rounded), findsNothing);
      expect(find.byType(TextRun), findsNothing);

      await chat.emit(
        const ToolDoneEvent(
          toolName: 'file_read',
          toolCallId: 'c1',
          success: true,
          output: 'forty lines',
          executionTimeMs: 12.5,
        ),
      );
      expect(find.byType(ToolCard), findsOneWidget);
      expect(find.byIcon(Icons.check_rounded), findsOneWidget);
      expect(find.text('13 ms'), findsOneWidget);
      expect(find.text('forty lines'), findsOneWidget);

      await chat.emit(const TextDeltaEvent('Here is the summary.'));
      // The tool card sits above the text it produced.
      final cardY = tester.getTopLeft(find.byType(ToolCard)).dy;
      final textY = tester.getTopLeft(find.byType(TextRun)).dy;
      expect(cardY, lessThan(textY));
    });

    testWidgets('a failed tool keeps its error and marks the failure', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('read the notes');
      await chat.emit(const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'));
      await chat.emit(
        const ToolDoneEvent(
          toolName: 'file_read',
          toolCallId: 'c1',
          success: false,
          error: 'permission denied',
          executionTimeMs: 3,
        ),
      );
      expect(find.byIcon(Icons.close_rounded), findsOneWidget);
      expect(find.text('permission denied'), findsOneWidget);
    });

    testWidgets('tapping a resolved card expands its output', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('read the notes');
      await chat.emit(const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'));
      await chat.emit(
        const ToolDoneEvent(
          toolName: 'file_read',
          toolCallId: 'c1',
          success: true,
          output: 'first line\nsecond line',
          executionTimeMs: 5,
        ),
      );

      Finder outputFinder() => find.descendant(
            of: find.byType(ToolCard),
            matching: find.byType(SelectableText),
          );
      expect(outputFinder(), findsNothing);
      await tester.tap(find.byType(ToolCard));
      await pumpFrames(tester);
      expect(outputFinder(), findsOneWidget);
      expect(find.text('first line\nsecond line'), findsOneWidget);
    });
  });

  group('consent', () {
    testWidgets('the card offers exactly the server options, and sends the label verbatim',
        (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('push the branch');

      await chat.emit(
        const ConsentRequestedEvent(
          toolName: 'shell',
          toolCallId: 'call-9',
          question: 'Run git push?',
          options: <String>['approve', 'approve for this session', 'deny'],
        ),
      );

      expect(find.byType(ConsentCardView), findsOneWidget);
      expect(find.text('Run git push?'), findsOneWidget);
      expect(find.text('Pending call: shell'), findsOneWidget);
      // Not a modal: the conversation is still there behind it.
      expect(find.byType(Dialog), findsNothing);
      expect(find.byType(AlertDialog), findsNothing);

      final labels = tester
          .widgetList<CortexChip>(
            find.descendant(of: find.byType(ConsentCardView), matching: find.byType(CortexChip)),
          )
          .map((chip) => chip.label)
          .toList(growable: false);
      expect(labels, consentOptions);

      await tester.tap(find.text('approve for this session'));
      await pumpFrames(tester, frames: 4);

      expect(chat.lastSent, 'approve for this session');
      expect(chat.api.sentSessions.toSet(), <String>{'session-1'});
      expect(find.text('Answer sent: approve for this session'), findsOneWidget);

      // Frozen: the answered card cannot ask again.
      final answered = tester.widgetList<CortexChip>(
        find.descendant(of: find.byType(ConsentCardView), matching: find.byType(CortexChip)),
      );
      expect(answered.every((chip) => chip.onPressed == null), isTrue);
    });
  });

  group('ask_user', () {
    testWidgets('options are chips, and free text is still allowed', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('when?');

      await chat.emit(
        const AskUserEvent(
          question: 'Which day?',
          options: <String>['today', 'tomorrow'],
        ),
      );
      expect(find.byType(AskUserCard), findsOneWidget);
      expect(find.text('Which day?'), findsOneWidget);
      expect(find.text('Or write your own answer below.'), findsOneWidget);

      await tester.tap(find.text('tomorrow'));
      await pumpFrames(tester, frames: 4);
      expect(chat.lastSent, 'tomorrow');

      // The composer is still free text after the chips (finish the turn the
      // chip started, then type instead of tapping).
      await chat.emit(
        const TurnDoneEvent(finalMessage: 'tomorrow it is', toolCalls: <String>[], iterations: 1),
      );
      await chat.send('actually friday');
      expect(chat.lastSent, 'actually friday');
    });
  });

  group('error frames', () {
    testWidgets('the error stays in the turn and the session stays usable', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('do the thing');

      await chat.emit(const TextDeltaEvent('Partial answer'));
      await chat.emit(
        const TurnErrorEvent(error: 'iteration cap reached', code: 'max_iterations'),
      );

      expect(find.byType(ErrorCardView), findsOneWidget);
      expect(find.text('The turn hit the iteration cap'), findsOneWidget);
      expect(find.text('iteration cap reached'), findsOneWidget);
      expect(hasTextRun(tester, 'Partial answer'), isTrue);

      // The composer is usable again: type, and the button arms itself.
      await tester.enterText(find.byType(TextField), 'try again');
      await tester.pump();
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);

      // A second turn works on the same session.
      await chat.send('try again');
      expect(chat.api.sentMessages, <String>['do the thing', 'try again']);
      expect(chat.api.sentSessions.toSet(), <String>{'session-1'});
    });

    testWidgets('Retry resends the same message', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('do the thing');
      await chat.emit(const TurnErrorEvent(error: 'boom'));

      await tester.tap(find.text('Retry'));
      await pumpFrames(tester, frames: 4);
      expect(chat.api.sentMessages, <String>['do the thing', 'do the thing']);
    });
  });

  group('the stream ends badly', () {
    testWidgets('ending without done keeps the turn and says so', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TextDeltaEvent('Half an answer'));

      await chat.api.endStream();
      await pumpFrames(tester);

      expect(find.textContaining('ended without a done frame'), findsOneWidget);
      expect(hasTextRun(tester, 'Half an answer'), isTrue);
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);
    });

    testWidgets('a dropped connection keeps the turn and offers an explicit reconnect',
        (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-turn-1', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half an answer'));

      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

      expect(find.text('Reconnect'), findsOneWidget);
      expect(
        find.text('The connection dropped mid-turn. The turn is kept; reconnect to continue where it stopped.'),
        findsOneWidget,
      );
      expect(hasTextRun(tester, 'Half an answer'), isTrue);

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 6);
      expect(chat.api.resumeCalls, 1);
      expect(chat.api.resumeRequests.single.turnId, 'srv-turn-1');
      expect(chat.api.resumeRequests.single.after, 2);
      expect(chat.api.sentMessages, <String>['hello']);
    });

    testWidgets('reconnect resumes and never resends', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-turn-2', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half an answer'));

      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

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
      expect(chat.api.resumeRequests.single.turnId, 'srv-turn-2');
      expect(chat.api.resumeRequests.single.after, 2);
      expect(chat.api.streamChatCalls, streamCalls);
      expect(chat.api.createSessionCalls, createCalls);
      expect(chat.api.sentMessages, sent);

      await chat.emit(const TextDeltaEvent(' complete'));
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
    });

    testWidgets('no_resumable_turn reconciles from history', (tester) async {
      final cache = MemoryHistoryCache();
      final chat = await ChatHarness.pump(tester, historyCache: cache);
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
      expect(
        find.text('Interrupted — the server no longer holds this turn'),
        findsOneWidget,
      );

      final cached = cache.history!.turns['session-1']!;
      expect(cached.last.status, TurnStatus.incomplete);
      expect(cached.last.note, 'Interrupted — the server no longer holds this turn');
      expect(cached.last.parts.whereType<TextPart>(), isEmpty);
    });

    testWidgets('a 401 resume drops the tail, keeps the user message and the saved history',
        (tester) async {
      final cache = MemoryHistoryCache(
        cachedHistory(
          sessions: const <Session>[Session(id: 'session-1', state: 'active')],
          turns: <String, List<CachedTurn>>{
            'session-1': <CachedTurn>[
              const CachedTurn(
                turnId: 'turn-cut',
                serverTurnId: 'srv-cut',
                lastSeq: 2,
                userMessage: 'hello',
                status: TurnStatus.disconnected,
                parts: <TurnPart>[
                  TextPart(id: 'text-tail', text: 'Unconfirmed tail'),
                ],
              ),
            ],
          },
        ),
      );
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
      )
        ..resumeError = const CortexApiException(
          message: 'Unauthorized',
          statusCode: 401,
          code: 'unauthorized',
        )
        ..getSessionError = const CortexApiException(
          message: 'Unauthorized',
          statusCode: 401,
          code: 'unauthorized',
        );
      final chat = await ChatHarness.pump(tester, api: api, historyCache: cache);

      await chat.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester, frames: 12);

      expect(chat.api.resumeCalls, 1);
      expect(chat.api.resumeRequests.single.turnId, 'srv-cut');
      expect(chat.api.sentMessages, isEmpty);
      expect(hasTextRun(tester, 'Unconfirmed tail'), isFalse);
      expect(find.text('hello'), findsOneWidget);
      final cut = chat.chatState.lastTurn!;
      expect(cut.status, TurnStatus.incomplete);
      expect(cut.note, 'Interrupted — the server no longer holds this turn');
      expect(cut.parts.whereType<TextPart>(), isEmpty);
      expect(cache.clears, 0);
      expect(cache.history, isNotNull);
      expect(
        cache.history!.sessions.map((session) => session.id),
        contains('session-1'),
      );
      expect(find.textContaining('Cortex rejected the token (HTTP 401)'), findsOneWidget);
    });

    testWidgets('resuming moves on the first replayed frame', (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-turn-3', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half'));
      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 4);

      expect(find.textContaining('Resuming the turn'), findsOneWidget);
      final field = tester.widget<TextField>(find.byType(TextField));
      expect(field.enabled, isFalse);
      expect(field.decoration?.hintText, 'Resuming…');
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);
      expect(chat.chatState.lastTurn!.status, TurnStatus.resuming);

      await chat.emit(const TextDeltaEvent(' answer'));
      await pumpFrames(tester, frames: 4);

      expect(find.textContaining('Resuming the turn'), findsNothing);
      expect(chat.chatState.lastTurn!.status, TurnStatus.streaming);
      expect(hasTextRun(tester, 'Half answer'), isTrue);
    });

    testWidgets('an immediate terminal replay moves resuming straight to complete',
        (tester) async {
      final chat = await ChatHarness.pump(tester);
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-turn-4', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half'));
      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 4);
      expect(chat.chatState.lastTurn!.status, TurnStatus.resuming);

      await chat.emit(
        const TurnDoneEvent(
          finalMessage: 'Half complete',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 8);

      expect(find.textContaining('Resuming the turn'), findsNothing);
      expect(chat.chatState.lastTurn!.status, TurnStatus.complete);
      expect(find.textContaining('1 iteration · no tools'), findsOneWidget);
    });

    testWidgets('cached turns show the saved banner until the server answers',
        (tester) async {
      final gate = Completer<void>();
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'hello'),
          ChatMessage(id: 'm2', role: 'assistant', content: 'server answer'),
        ],
      )..getSessionGate = gate;
      final cache = MemoryHistoryCache(
        cachedHistory(
          cachedAt: DateTime(2026, 12, 28, 14, 2),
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
      final chat = await ChatHarness.pump(tester, api: api, historyCache: cache);

      final opening = chat.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester);
      expect(find.textContaining('Saved state'), findsOneWidget);
      expect(find.textContaining('last synced 14:02'), findsOneWidget);
      expect(hasTextRun(tester, 'cached answer'), isTrue);

      gate.complete();
      await opening;
      await pumpFrames(tester, frames: 6);

      expect(find.textContaining('Saved state'), findsNothing);
      expect(hasTextRun(tester, 'server answer'), isTrue);
    });

    testWidgets('an answered ask card survives a resume', (tester) async {
      final api = FakeCortexApi(
        session: const Session(id: 'session-1', state: 'active'),
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'push the branch'),
          ChatMessage(id: 'm2', role: 'assistant', content: 'pushed it'),
        ],
      );
      final cache = MemoryHistoryCache(
        cachedHistory(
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
      final chat = await ChatHarness.pump(tester, api: api, historyCache: cache);

      await chat.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester, frames: 6);
      expect(api.resumeCalls, 1);
      expect(api.resumeRequests.single.turnId, 'srv-card');

      await chat.emit(const TextDeltaEvent('pushed it'));
      await chat.emit(
        const TurnDoneEvent(
          finalMessage: 'pushed it',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 10);

      expect(find.byType(AskUserCard), findsOneWidget);
      expect(find.byType(ConsentCardView), findsOneWidget);
      expect(find.text('Answer sent: tomorrow'), findsOneWidget);
      expect(find.text('Answer sent: approve'), findsOneWidget);
    });

    testWidgets('app resume attempts the resume once', (tester) async {
      final api = FakeCortexApi();
      await pumpShell(tester, api);
      await tester.enterText(find.byType(TextField), 'hello');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 3);
      api.emit(const TurnOpenedEvent(turnId: 'srv-turn-5', sessionId: 'session-1'));
      await pumpFrames(tester);
      api.emit(const TextDeltaEvent('Half'));
      await pumpFrames(tester);
      await api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester, frames: 4);
      expect(find.text('Reconnect'), findsOneWidget);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester, frames: 6);
      expect(api.resumeCalls, 1);
      expect(find.textContaining('Resuming the turn'), findsOneWidget);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester, frames: 6);
      expect(api.resumeCalls, 1);
    });

    testWidgets('app resume offline leaves the reconnect banner', (tester) async {
      final api = FakeCortexApi();
      await pumpShell(tester, api);
      await tester.enterText(find.byType(TextField), 'hello');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 3);
      api.emit(const TurnOpenedEvent(turnId: 'srv-turn-6', sessionId: 'session-1'));
      await pumpFrames(tester);
      api.emit(const TextDeltaEvent('Half'));
      await pumpFrames(tester);
      await api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester, frames: 4);
      api.resumeError = const CortexApiException(message: 'connection refused');

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester, frames: 8);

      expect(api.resumeCalls, 1);
      expect(find.text('Reconnect'), findsOneWidget);
      expect(hasTextRun(tester, 'Half'), isTrue);
    });
  });

  group('layout', () {
    testWidgets('banners wrap at 320 dp and text scale 2.0 without overflow',
        (tester) async {
      final chat = await ChatHarness.pump(
        tester,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      await chat.send('hello');
      await chat.emit(const TurnOpenedEvent(turnId: 'srv-layout', sessionId: 'session-1'));
      await chat.emit(const TextDeltaEvent('Half'));
      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester, frames: 6);

      expect(tester.takeException(), isNull);
      expect(find.text('Reconnect'), findsOneWidget);
      await tester.ensureVisible(find.text('Reconnect'));
      await tester.pump();
      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 6);
      expect(tester.takeException(), isNull);
      expect(find.textContaining('Resuming the turn'), findsOneWidget);
    });

    testWidgets('text scale 2.0 on a 320 dp screen does not overflow', (tester) async {
      final chat = await ChatHarness.pump(
        tester,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      await chat.send('a message that is long enough to wrap more than once at this scale');
      await chat.emit(const ThinkingEvent('thinking'));
      await chat.emit(
        const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'),
      );
      await chat.emit(
        const ToolDoneEvent(
          toolName: 'file_read',
          toolCallId: 'c1',
          success: true,
          output: 'a line of output that is long enough to be truncated in the closed card',
          executionTimeMs: 1,
        ),
      );
      await chat.emit(
        const ConsentRequestedEvent(
          toolName: 'shell',
          toolCallId: 'call-2',
          question: 'Run git push on this branch now?',
          options: <String>['approve', 'approve for this session', 'deny'],
        ),
      );
      await pumpFrames(tester, frames: 6);

      expect(tester.takeException(), isNull);
      expect(find.byType(ConsentCardView), findsOneWidget);
    });

    testWidgets('every interactive target here is at least 48 dp and labelled',
        (tester) async {
      final semantics = tester.ensureSemantics();
      final chat = await ChatHarness.pump(tester, size: const Size(360, 780));
      await chat.send('push it');
      await chat.emit(
        const ConsentRequestedEvent(
          toolName: 'shell',
          toolCallId: 'call-2',
          question: 'Run git push?',
          options: <String>['approve', 'approve for this session', 'deny'],
        ),
      );

      final send = tester.getSize(find.byTooltip('Send message'));
      expect(send.width, greaterThanOrEqualTo(48));
      expect(send.height, greaterThanOrEqualTo(48));
      expect(find.bySemanticsLabel('Send message'), findsOneWidget);

      for (final chip in find.descendant(
        of: find.byType(ConsentCardView),
        matching: find.byType(CortexChip),
      ).evaluate()) {
        final size = chip.size!;
        expect(size.height, greaterThanOrEqualTo(48));
      }

      // The presence the header shows while the loop waits for an answer.
      final mascot = tester.widget<Mascot>(find.byType(Mascot).first);
      expect(mascot.state, MascotState.idle);
      semantics.dispose();
    });
  });
}
