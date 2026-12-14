/// The answer, rendered: structure the reader can see, no markers left over,
/// and a code block that neither wraps mid-token nor traps the page's scroll.
library;

import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/ui/chat/markdown_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Every piece of text the widget actually draws.
String drawnText(WidgetTester tester) {
  final rich = tester
      .widgetList<RichText>(find.descendant(
        of: find.byType(MarkdownText),
        matching: find.byType(RichText),
      ))
      .map((widget) => widget.text.toPlainText());
  // A code block paints through its own editable, so it has no `RichText`
  // child to walk; its text is the widget's data.
  final code = tester
      .widgetList<SelectableText>(find.descendant(
        of: find.byType(MarkdownText),
        matching: find.byType(SelectableText),
      ))
      .map((widget) => widget.data ?? '');
  return <String>[...rich, ...code].join('\n');
}

/// Pump one answer into a fixed-size screen.
Future<List<Uri>> pumpAnswer(
  WidgetTester tester,
  String text, {
  Size size = const Size(420, 900),
  double textScale = 1.0,
  bool caret = false,
}) async {
  final opened = <Uri>[];
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);

  await tester.pumpWidget(
    MaterialApp(
      theme: CortexTheme.dark(),
      home: Scaffold(
        body: MediaQuery(
          data: MediaQueryData(
            size: size,
            textScaler: TextScaler.linear(textScale),
          ),
          child: SingleChildScrollView(
            child: MarkdownText(
              text: text,
              caret: caret,
              onOpenLink: (uri) async {
                opened.add(uri);
                return true;
              },
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pump(const Duration(milliseconds: 300));
  // A live caret blinks for as long as it is there, so `pumpAndSettle` would
  // never settle; it gets a fixed number of frames instead.
  if (!caret) await tester.pumpAndSettle();
  return opened;
}

void main() {
  testWidgets('an answer keeps its structure and hides every marker', (tester) async {
    await pumpAnswer(
      tester,
      '### Fixed\n\n'
      'I closed **three** bugs and ran `pytest`.\n\n'
      '- the parser\n'
      '- the renderer\n\n'
      '1. first\n'
      '2. second',
    );

    final text = drawnText(tester);
    for (final marker in <String>['###', '**', '`']) {
      expect(text.contains(marker), isFalse, reason: 'marker $marker leaked');
    }
    for (final word in <String>['Fixed', 'three', 'pytest', 'the parser', 'second']) {
      expect(text.contains(word), isTrue, reason: word);
    }
  });

  testWidgets('strong and emphasis are styles, not characters', (tester) async {
    await pumpAnswer(tester, 'This is **strong** and *soft*.');

    final spans = <TextSpan>[];
    void walk(InlineSpan span) {
      if (span is TextSpan) {
        spans.add(span);
        for (final child in span.children ?? const <InlineSpan>[]) {
          walk(child);
        }
      }
    }

    walk(tester.widget<RichText>(find.byType(RichText)).text);

    expect(
      spans.where((s) => s.text == 'strong').single.style?.fontWeight,
      FontWeight.w600,
    );
    expect(
      spans.where((s) => s.text == 'soft').single.style?.fontStyle,
      FontStyle.italic,
    );
  });

  testWidgets('a fenced block is code: its own surface, selectable, scrolling sideways',
      (tester) async {
    await pumpAnswer(
      tester,
      'Run this:\n\n```dart\nfinal answer = "a single line far too long for any phone screen";\n```',
    );

    final code = find.descendant(
      of: find.byType(MarkdownText),
      matching: find.byType(SelectableText),
    );
    expect(code, findsOneWidget);
    expect(drawnText(tester).contains('```'), isFalse);
    expect(drawnText(tester).contains('final answer'), isTrue);

    // The block scrolls on its own axis: sideways, so a long line is not
    // wrapped mid-token and does not drag the page with it.
    final horizontal = find.ancestor(
      of: code,
      matching: find.byWidgetPredicate(
        (widget) =>
            widget is SingleChildScrollView && widget.scrollDirection == Axis.horizontal,
      ),
    );
    expect(horizontal, findsOneWidget);
  });

  testWidgets('a long URL does not overflow a 320 dp screen at text scale 2.0',
      (tester) async {
    await pumpAnswer(
      tester,
      'The record is at '
      'https://example.com/a/very/long/path/that/keeps/going/and/going/until/it/is/wider/than/the/bubble '
      'and that is the whole answer.',
      size: const Size(320, 640),
      textScale: 2.0,
    );

    expect(tester.takeException(), isNull);
  });

  testWidgets('a link is handed to the system browser, not opened in the app',
      (tester) async {
    final opened = await pumpAnswer(
      tester,
      'Read [the spec](https://example.com/spec) before merging.',
    );

    await tester.tapOnText(find.textRange.ofSubstring('the spec'));
    await tester.pumpAndSettle();

    expect(opened, hasLength(1));
    expect(opened.single.toString(), 'https://example.com/spec');
  });

  testWidgets('an unterminated fence mid-stream renders as code and keeps the caret',
      (tester) async {
    await pumpAnswer(tester, 'Almost done\n\n```python\nprint("str', caret: true);

    expect(tester.takeException(), isNull);
    expect(drawnText(tester).contains('print("str'), isTrue);
    expect(drawnText(tester).contains('```'), isFalse);
    expect(find.byType(StreamingCaret), findsOneWidget);
  });

  testWidgets('half an emphasis marker stays literal instead of throwing',
      (tester) async {
    await pumpAnswer(tester, 'It is **not fin', caret: true);

    expect(tester.takeException(), isNull);
    expect(drawnText(tester).contains('It is **not fin'), isTrue);
  });
}
