/// The answer's markdown, parsed into blocks of inline spans.
///
/// The subset is the one the web client renders (`renderMarkdown` in
/// `src/cortex/api/static/index.html`): fenced code, headings 1–3, bullet and
/// numbered lists, quotes, paragraphs, and inline code, strong, emphasis and
/// http/mailto links. There is deliberately no dependency: the parse is small,
/// and a third-party renderer would bring its own styling against the design
/// system.
///
/// A streaming answer is this parser's hardest input: half a fence, half a
/// `**`. Those are not errors — an unterminated fence is code to the end of the
/// text, and an unterminated marker stays literal — so the open run can be
/// re-parsed on every delta without ever throwing.
library;

/// One block of an answer.
sealed class MdBlock {
  const MdBlock();
}

/// Consecutive non-blank lines that are not another block. Each entry in
/// [lines] is one source line, kept apart so the renderer can break lines where
/// the author did (the web client's `<br>`).
final class MdParagraph extends MdBlock {
  const MdParagraph(this.lines);

  final List<List<MdSpan>> lines;
}

/// A `#`, `##` or `###` line. Deeper hashes are not headings, as on the web.
final class MdHeading extends MdBlock {
  const MdHeading({required this.level, required this.spans});

  /// 1 to 3.
  final int level;
  final List<MdSpan> spans;
}

/// A run of `-`, `*` or `1.` items.
final class MdList extends MdBlock {
  const MdList({required this.ordered, required this.items});

  final bool ordered;
  final List<List<MdSpan>> items;
}

/// Consecutive `>` lines, marker stripped.
final class MdQuote extends MdBlock {
  const MdQuote(this.lines);

  final List<List<MdSpan>> lines;
}

/// A fenced block: its content is verbatim, never parsed for inline spans.
final class MdCode extends MdBlock {
  const MdCode({required this.language, required this.code});

  /// The word after the opening fence, empty when there was none.
  final String language;

  /// The code, without the fences.
  final String code;
}

/// One piece of a line of text.
sealed class MdSpan {
  const MdSpan();
}

final class MdText extends MdSpan {
  const MdText(this.text);

  final String text;
}

/// `` `code` ``: never parsed for emphasis or links inside.
final class MdCodeSpan extends MdSpan {
  const MdCodeSpan(this.text);

  final String text;
}

/// `**strong**`.
final class MdStrong extends MdSpan {
  const MdStrong(this.children);

  final List<MdSpan> children;
}

/// `*emphasis*`.
final class MdEmphasis extends MdSpan {
  const MdEmphasis(this.children);

  final List<MdSpan> children;
}

/// `[label](https://…)`. Only http, https and mailto survive as links: any
/// other scheme renders the label as plain text, so a `javascript:` URL in a
/// model's answer cannot become a tappable target.
final class MdLink extends MdSpan {
  const MdLink({required this.children, required this.href});

  final List<MdSpan> children;
  final Uri href;
}

final RegExp _heading = RegExp(r'^(#{1,3})\s+(.*)$');
final RegExp _bullet = RegExp(r'^[-*]\s+');
final RegExp _ordered = RegExp(r'^\d+\.\s+');
const List<String> _safeSchemes = <String>['http', 'https', 'mailto'];

/// A span's text, markers already gone — what a link label draws, and what a
/// test asserts about.
String plainText(MdSpan span) => switch (span) {
  MdText() => span.text,
  MdCodeSpan() => span.text,
  MdStrong() => span.children.map(plainText).join(),
  MdEmphasis() => span.children.map(plainText).join(),
  MdLink() => span.children.map(plainText).join(),
};

bool _opensFence(String line) => line.trimLeft().startsWith('```');

/// The answer as readable plain text: markdown markers stripped, one block per
/// line group. Total over [parseMarkdown] and never throws.
String markdownToPlainText(String source) {
  return parseMarkdown(source).map(_blockPlainText).join('\n\n');
}

String _blockPlainText(MdBlock block) {
  String render(List<MdSpan> spans) => spans.map(plainText).join();
  return switch (block) {
    MdParagraph(:final lines) => lines.map(render).join('\n'),
    MdHeading(:final spans) => render(spans),
    MdList(:final items) => items.map(render).join('\n'),
    MdQuote(:final lines) => lines.map(render).join('\n'),
    MdCode(:final code) => code,
  };
}

/// Parse [text] into blocks. Never throws: every prefix of an answer is a
/// valid input, because that is what a stream delivers.
List<MdBlock> parseMarkdown(String text) {
  final lines = text.replaceAll('\r\n', '\n').split('\n');
  final blocks = <MdBlock>[];
  var i = 0;

  while (i < lines.length) {
    final line = lines[i];
    if (line.trim().isEmpty) {
      i++;
      continue;
    }

    if (_opensFence(line)) {
      final language = line.trimLeft().substring(3).trim();
      final code = <String>[];
      i++;
      while (i < lines.length && !lines[i].trimLeft().startsWith('```')) {
        code.add(lines[i]);
        i++;
      }
      // An unterminated fence runs to the end of the text; a terminated one
      // consumes its closing line.
      if (i < lines.length) i++;
      // No trimming: a Python block's first line's indentation is the code.
      blocks.add(MdCode(language: language, code: code.join('\n')));
      continue;
    }

    final heading = _heading.firstMatch(line);
    if (heading != null) {
      blocks.add(
        MdHeading(
          level: heading.group(1)!.length,
          spans: parseInline(heading.group(2)!),
        ),
      );
      i++;
      continue;
    }

    if (line.startsWith('>')) {
      final quote = <List<MdSpan>>[];
      while (i < lines.length && lines[i].startsWith('>')) {
        quote.add(parseInline(_stripQuote(lines[i])));
        i++;
      }
      blocks.add(MdQuote(quote));
      continue;
    }

    if (_bullet.hasMatch(line) || _ordered.hasMatch(line)) {
      final ordered = !_bullet.hasMatch(line);
      final pattern = ordered ? _ordered : _bullet;
      final items = <List<MdSpan>>[];
      while (i < lines.length && pattern.hasMatch(lines[i])) {
        items.add(parseInline(lines[i].replaceFirst(pattern, '')));
        i++;
      }
      blocks.add(MdList(ordered: ordered, items: items));
      continue;
    }

    final paragraph = <List<MdSpan>>[];
    while (i < lines.length && !_startsBlock(lines[i])) {
      paragraph.add(parseInline(lines[i]));
      i++;
    }
    blocks.add(MdParagraph(paragraph));
  }

  return blocks;
}

String _stripQuote(String line) {
  final rest = line.substring(1);
  return rest.startsWith(' ') ? rest.substring(1) : rest;
}

bool _startsBlock(String line) =>
    line.trim().isEmpty ||
    _opensFence(line) ||
    _heading.hasMatch(line) ||
    line.startsWith('>') ||
    _bullet.hasMatch(line) ||
    _ordered.hasMatch(line);

/// Parse one line's inline markup into spans.
List<MdSpan> parseInline(String text) {
  final spans = <MdSpan>[];
  final buffer = StringBuffer();
  var i = 0;

  void flush() {
    if (buffer.isNotEmpty) {
      spans.add(MdText(buffer.toString()));
      buffer.clear();
    }
  }

  while (i < text.length) {
    final char = text[i];

    if (char == '`') {
      final end = text.indexOf('`', i + 1);
      if (end > i + 1 && !text.substring(i + 1, end).contains('\n')) {
        flush();
        spans.add(MdCodeSpan(text.substring(i + 1, end)));
        i = end + 1;
        continue;
      }
      buffer.write(char);
      i++;
      continue;
    }

    if (char == '[') {
      final labelEnd = text.indexOf(']', i + 1);
      final link = labelEnd > 0 &&
              labelEnd + 1 < text.length &&
              text[labelEnd + 1] == '('
          ? _link(text, i, labelEnd)
          : null;
      if (link != null) {
        flush();
        spans.add(link.$1);
        i = link.$2;
        continue;
      }
      buffer.write(char);
      i++;
      continue;
    }

    if (char == '*') {
      final strong = i + 1 < text.length && text[i + 1] == '*';
      final marker = strong ? '**' : '*';
      final start = i + marker.length;
      final end = text.indexOf(marker, start);
      final inner = end > start ? text.substring(start, end) : null;
      if (inner != null && !inner.contains('\n')) {
        flush();
        final children = parseInline(inner);
        spans.add(strong ? MdStrong(children) : MdEmphasis(children));
        i = end + marker.length;
        continue;
      }
      buffer.write(marker);
      i += marker.length;
      continue;
    }

    buffer.write(char);
    i++;
  }

  flush();
  return spans;
}

/// The link starting at [start], and the index just past it — or `null` when
/// the brackets are not a link (an unterminated pair, no `(`, a bad scheme).
///
/// An unsafe scheme still consumes the construct: the label is what the author
/// meant to show, and the URL is not a target the app will offer.
(MdSpan, int)? _link(String text, int start, int labelEnd) {
  // The target ends at the parenthesis that closes the one after the label,
  // not at the first `)` — a URL may carry parentheses of its own.
  var depth = 1;
  var urlEnd = -1;
  for (var i = labelEnd + 2; i < text.length; i++) {
    if (text[i] == '(') depth++;
    if (text[i] == ')' && --depth == 0) {
      urlEnd = i;
      break;
    }
  }
  if (urlEnd < 0) return null;
  final label = text.substring(start + 1, labelEnd);
  final href = Uri.tryParse(text.substring(labelEnd + 2, urlEnd).trim());
  if (href == null) return null;
  final past = urlEnd + 1;
  if (!_safeSchemes.contains(href.scheme.toLowerCase())) {
    return (MdText(label), past);
  }
  return (MdLink(children: <MdSpan>[MdText(label)], href: href), past);
}
