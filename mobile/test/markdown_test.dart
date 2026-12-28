/// The answer's markdown, parsed: the same subset the web client renders, and
/// the two shapes a streaming answer passes through on its way there.
library;

import 'package:cortex_mobile/src/ui/chat/markdown.dart';
import 'package:flutter_test/flutter_test.dart';

/// The plain text of a span tree, for the "nothing but text" assertions.
String plain(List<MdSpan> spans) => spans.map((span) {
  return switch (span) {
    MdText() => span.text,
    MdCodeSpan() => span.text,
    MdStrong() => plain(span.children),
    MdEmphasis() => plain(span.children),
    MdLink() => plain(span.children),
  };
}).join();

void main() {
  group('blocks', () {
    test('a one-line answer is a single paragraph', () {
      final blocks = parseMarkdown('The build is green.');
      expect(blocks, hasLength(1));
      final paragraph = blocks.single as MdParagraph;
      expect(paragraph.lines, hasLength(1));
      expect(plain(paragraph.lines.single), 'The build is green.');
    });

    test('blank lines separate paragraphs, single newlines stay inside one', () {
      final blocks = parseMarkdown('One line\ntwo lines.\n\nAnother paragraph.');
      expect(blocks, hasLength(2));
      expect((blocks[0] as MdParagraph).lines, hasLength(2));
      expect((blocks[1] as MdParagraph).lines, hasLength(1));
    });

    test('headings 1 to 3, and a hashed line with no level is a paragraph', () {
      final blocks = parseMarkdown('# One\n## Two\n### Three\n#### Four');
      expect(blocks, hasLength(4));
      expect(blocks[0], isA<MdHeading>().having((h) => h.level, 'level', 1));
      expect(blocks[1], isA<MdHeading>().having((h) => h.level, 'level', 2));
      expect(blocks[2], isA<MdHeading>().having((h) => h.level, 'level', 3));
      expect(blocks[3], isA<MdParagraph>());
      expect(plain((blocks[2] as MdHeading).spans), 'Three');
    });

    test('a bullet list is one block of items', () {
      final blocks = parseMarkdown('- first\n- second\n- third');
      final list = blocks.single as MdList;
      expect(list.ordered, isFalse);
      expect(list.items.map(plain).toList(), <String>['first', 'second', 'third']);
    });

    test('a numbered list keeps its order and is marked ordered', () {
      final blocks = parseMarkdown('1. first\n2. second');
      final list = blocks.single as MdList;
      expect(list.ordered, isTrue);
      expect(list.items.map(plain).toList(), <String>['first', 'second']);
    });

    test('a list ends when the markers stop', () {
      final blocks = parseMarkdown('- one\n- two\n\nAfter the list.');
      expect(blocks, hasLength(2));
      expect(blocks[0], isA<MdList>());
      expect(blocks[1], isA<MdParagraph>());
    });

    test('quoted lines become one quote block, the marker stripped', () {
      final blocks = parseMarkdown('> said once\n> and again');
      final quote = blocks.single as MdQuote;
      expect(quote.lines.map(plain).toList(), <String>['said once', 'and again']);
    });

    test('a fenced block keeps its code verbatim and drops the fence', () {
      final blocks = parseMarkdown('Before.\n\n```dart\nfinal x = 1;\n  indented();\n```\n\nAfter.');
      expect(blocks, hasLength(3));
      final code = blocks[1] as MdCode;
      expect(code.language, 'dart');
      expect(code.code, 'final x = 1;\n  indented();');
    });

    test('the first line of a fence keeps its indentation', () {
      final code = parseMarkdown('```python\n    if x:\n        pass\n```').single as MdCode;
      expect(code.code, '    if x:\n        pass');
    });

    test('a fence with no language still renders as code', () {
      final code = parseMarkdown('```\nplain\n```').single as MdCode;
      expect(code.language, isEmpty);
      expect(code.code, 'plain');
    });

    test('an unterminated fence is code to the end, not a crash', () {
      final blocks = parseMarkdown('Half an answer\n\n```python\nprint("stream');
      expect(blocks, hasLength(2));
      final code = blocks[1] as MdCode;
      expect(code.language, 'python');
      expect(code.code, 'print("stream');
    });
  });

  group('inline', () {
    test('backticks make a code span and hide the markers', () {
      final paragraph = parseMarkdown('Call `render()` first.').single as MdParagraph;
      final spans = paragraph.lines.single;
      expect(plain(spans), 'Call render() first.');
      expect(spans.whereType<MdCodeSpan>().single.text, 'render()');
    });

    test('double stars make strong, single stars emphasis', () {
      final spans = (parseMarkdown('**bold** and *italic*').single as MdParagraph)
          .lines
          .single;
      expect(plain(spans), 'bold and italic');
      expect(spans.whereType<MdStrong>().single.children.single, isA<MdText>());
      expect(spans.whereType<MdEmphasis>().single.children.single, isA<MdText>());
    });

    test('an unterminated marker stays literal, mid-stream and after', () {
      for (final text in <String>['**half a bo', '*half a bo', '`half a co']) {
        final spans = (parseMarkdown(text).single as MdParagraph).lines.single;
        expect(plain(spans), text, reason: text);
        expect(spans.whereType<MdCodeSpan>(), isEmpty, reason: text);
        expect(spans.whereType<MdStrong>(), isEmpty, reason: text);
        expect(spans.whereType<MdEmphasis>(), isEmpty, reason: text);
      }
    });

    test('an http link carries its target; an unsafe scheme stays plain text', () {
      final spans = (parseMarkdown('See [the spec](https://example.com/s) and '
              '[here](javascript:alert(1)).')
          .single as MdParagraph)
          .lines
          .single;
      final link = spans.whereType<MdLink>().single;
      expect(plain(link.children), 'the spec');
      expect(link.href.toString(), 'https://example.com/s');
      expect(spans.whereType<MdLink>(), hasLength(1));
      expect(plain(spans), 'See the spec and here.');
    });

    test('a code span is not parsed for emphasis or links', () {
      final spans = (parseMarkdown('Use `**not bold**` here').single as MdParagraph)
          .lines
          .single;
      expect(spans.whereType<MdCodeSpan>().single.text, '**not bold**');
    });
  });

  group('plain text', () {
    test('markdownToPlainText strips markers and keeps the words', () {
      const source = '# Title\n\n'
          'A **bold** and *soft* line with `code` and [a link](https://example.com/x).\n'
          'Second line.\n\n'
          '- first item\n'
          '- second **item**\n\n'
          '> quoted line\n'
          '> another line\n\n'
          '```dart\n'
          'final x = 1;\n'
          '```';
      final plainText = markdownToPlainText(source);
      expect(
        plainText,
        'Title\n\n'
        'A bold and soft line with code and a link.\n'
        'Second line.\n\n'
        'first item\n'
        'second item\n\n'
        'quoted line\n'
        'another line\n\n'
        'final x = 1;',
      );
      // The URL and the markdown markers are never spoken.
      expect(plainText.contains('https://'), isFalse);
      expect(plainText.contains('**'), isFalse);
      expect(plainText.contains('`'), isFalse);
    });

    test('markdownToPlainText keeps malformed markers literal', () {
      const source = 'An **open bold and *open emphasis and `open code\n\n'
          '```python\n'
          'print("half';
      expect(
        markdownToPlainText(source),
        'An **open bold and *open emphasis and `open code\n\nprint("half',
      );
      expect(markdownToPlainText(''), '');
    });
  });
}
