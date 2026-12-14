/// The chat turn: streaming text, the tool timeline, the frozen ask and
/// consent cards, the error frame, and the dropped connection.
library;

import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/consent.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/providers.dart';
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
      await chat.emit(const TextDeltaEvent('Half an answer'));

      await chat.api.failStream(const CortexApiException(message: 'connection lost'));
      await pumpFrames(tester);

      expect(find.byType(CortexBanner), findsOneWidget);
      expect(find.text('Reconnect'), findsOneWidget);
      expect(hasTextRun(tester, 'Half an answer'), isTrue);

      await tester.tap(find.text('Reconnect'));
      await pumpFrames(tester, frames: 4);
      expect(chat.api.sentMessages, <String>['hello', 'hello']);
    });
  });

  group('layout', () {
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
