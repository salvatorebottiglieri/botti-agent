/// Reasoning on screen: never in the answer, always behind a toggle.
///
/// The server sends the model's reasoning inline as a think block inside the
/// content; the turn must render the answer alone, with the reasoning one tap
/// away.
library;

import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:cortex_mobile/src/ui/chat/reasoning_block.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

/// The chat screen over a fake API, with its container in hand so a test can
/// reopen a session through the controller.
class _Chat {
  _Chat(this.tester, this.api, this.container);

  final WidgetTester tester;
  final FakeCortexApi api;
  final ProviderContainer container;

  static Future<_Chat> pump(WidgetTester tester, {FakeCortexApi? api}) async {
    final fake = api ?? FakeCortexApi();
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(fake),
      ],
    );
    addTearDown(container.dispose);
    tester.view.physicalSize = const Size(420, 880);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(theme: CortexTheme.dark(), home: const ChatScreen()),
      ),
    );
    await pumpFrames(tester);
    return _Chat(tester, fake, container);
  }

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

  /// The text of every answer run, in arrival order.
  List<String> get answerRuns => tester
      .widgetList<TextRun>(find.byType(TextRun))
      .map((run) => run.part.text)
      .toList(growable: false);

  /// Every string the screen renders as ordinary text.
  Iterable<String> get renderedText sync* {
    for (final rich in tester.widgetList<RichText>(find.byType(RichText))) {
      yield rich.text.toPlainText();
    }
    for (final text in tester.widgetList<Text>(find.byType(Text))) {
      final data = text.data;
      if (data != null) yield data;
      final span = text.textSpan;
      if (span != null) yield span.toPlainText();
    }
  }

  /// Whether any part of either tag is on screen.
  bool get showsTag => renderedText.any(
        (text) => text.contains('<think') || text.contains('</think'),
      );

  /// The open reasoning panel, if any.
  SelectableText? get reasoningPanel {
    final panel = find.descendant(
      of: find.byType(ReasoningBlock),
      matching: find.byType(SelectableText),
    );
    if (panel.evaluate().isEmpty) return null;
    return tester.widget<SelectableText>(panel);
  }
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets('streaming, the tag never reaches the answer and the reasoning is one tap away', (tester) async {
    final chat = await _Chat.pump(tester);
    await chat.send('what is on my plate?');

    // The tag arrives cut across deltas, as the provider streams it.
    await chat.emit(const TextDeltaEvent('<thi'));
    await chat.emit(const TextDeltaEvent('nk>the user wants the list</thi'));
    await chat.emit(const TextDeltaEvent('nk>Three things.'));
    await chat.emit(
      const TurnDoneEvent(
        finalMessage: '<think >the user wants the list</think >Three things.',
        toolCalls: <String>[],
        iterations: 1,
      ),
    );

    expect(chat.answerRuns, <String>['Three things.']);
    expect(chat.showsTag, isFalse);

    // Collapsed by default: the row is there, the reasoning is not.
    expect(find.byType(ReasoningBlock), findsOneWidget);
    expect(chat.reasoningPanel, isNull);

    await tester.tap(find.text('Reasoning'));
    await pumpFrames(tester);

    expect(chat.reasoningPanel?.data, 'the user wants the list');
  });

  testWidgets('a done frame with an inline block does not put it in the answer', (tester) async {
    final chat = await _Chat.pump(tester);
    await chat.send('hello');

    await chat.emit(
      const TurnDoneEvent(
        finalMessage: '<think >be brief</think >Hi.',
        toolCalls: <String>[],
        iterations: 1,
      ),
    );

    expect(chat.answerRuns, <String>['Hi.']);
    expect(chat.showsTag, isFalse);
    expect(find.byType(ReasoningBlock), findsOneWidget);
  });

  testWidgets('a reopened session splits its stored messages too', (tester) async {
    final api = FakeCortexApi(
      storedMessages: const <ChatMessage>[
        ChatMessage(id: 'm1', role: 'user', content: 'what is on my plate?'),
        ChatMessage(
          id: 'm2',
          role: 'assistant',
          content: '<think >re-read the list</think >Three things.',
        ),
      ],
    );
    final chat = await _Chat.pump(tester, api: api);
    await chat.container.read(chatProvider.notifier).openSession('session-1');
    await pumpFrames(tester);

    expect(chat.answerRuns, <String>['Three things.']);
    expect(chat.showsTag, isFalse);
    expect(find.byType(ReasoningBlock), findsOneWidget);
  });
}
