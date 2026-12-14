/// The answer, drawn: [parseMarkdown]'s blocks in the design system's clothes.
///
/// Every markdown block becomes a widget that reads its numbers, colours and
/// type from `design/` — there is no raw style here. A fenced block gets its
/// own surface that scrolls sideways (so a long line is never wrapped
/// mid-token) and is selectable; a link goes to the system browser, never
/// inside the app; an unterminated fence or marker, which is what a streaming
/// answer looks like half-way through, draws as code or as literal text.
library;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../../design/components.dart';
import '../../../design/theme.dart';
import '../../../design/tokens.dart';
import 'markdown.dart';

/// Opens a link. Injected so a test can watch what the app would launch; the
/// app's own answer is [openInBrowser].
typedef LinkOpener = Future<bool> Function(Uri uri);

/// Hand a link to whatever app the system has for it — never a WebView, which
/// would put a browser the user did not choose inside Cortex.
Future<bool> openInBrowser(Uri uri) =>
    launchUrl(uri, mode: LaunchMode.externalApplication);

/// An answer's markdown, rendered under the current theme.
///
/// The parse is memoised against the text it came from: a stream appends to one
/// run, and the other runs in the turn must not be re-parsed because a delta
/// landed elsewhere.
class MarkdownText extends StatefulWidget {
  const MarkdownText({
    required this.text,
    this.caret = false,
    this.onOpenLink,
    this.style,
    super.key,
  });

  final String text;

  /// Whether the streaming caret belongs at the end of this run.
  final bool caret;

  /// Defaults to [openInBrowser].
  final LinkOpener? onOpenLink;

  /// The body style; defaults to the theme's `bodyLarge`.
  final TextStyle? style;

  @override
  State<MarkdownText> createState() => _MarkdownTextState();
}

class _MarkdownTextState extends State<MarkdownText> {
  String? _source;
  List<MdBlock> _blocks = const <MdBlock>[];
  List<TapGestureRecognizer> _links = const <TapGestureRecognizer>[];

  List<MdBlock> _blocksFor(String text) {
    if (_source != text) {
      _source = text;
      _blocks = parseMarkdown(text);
    }
    return _blocks;
  }

  @override
  void dispose() {
    for (final recognizer in _links) {
      recognizer.dispose();
    }
    super.dispose();
  }

  /// The spans of one source line, with the caret appended when it belongs
  /// here. Link recognisers are collected into [links] so the state can dispose
  /// the previous generation once this frame is done.
  List<InlineSpan> _line(
    BuildContext context,
    List<MdSpan> spans, {
    required TextStyle style,
    required bool caret,
    required List<TapGestureRecognizer> links,
  }) {
    final colors = context.cortex;
    final built = <InlineSpan>[];

    void walk(List<MdSpan> source, TextStyle inherited) {
      for (final span in source) {
        switch (span) {
          case MdText():
            built.add(TextSpan(text: span.text, style: inherited));
          case MdCodeSpan():
            built.add(
              TextSpan(
                text: span.text,
                style: inherited.copyWith(
                  fontFamily: CortexType.mono.fontFamily,
                  fontSize: CortexType.mono.fontSize,
                  backgroundColor: colors.surfaceRaised,
                ),
              ),
            );
          case MdStrong():
            walk(span.children, inherited.copyWith(fontWeight: CortexType.semibold));
          case MdEmphasis():
            walk(span.children, inherited.copyWith(fontStyle: FontStyle.italic));
          case MdLink():
            final recognizer = TapGestureRecognizer()
              ..onTap = () => (widget.onOpenLink ?? openInBrowser)(span.href);
            links.add(recognizer);
            built.add(
              TextSpan(
                text: span.children.map(plainText).join(),
                style: inherited.copyWith(
                  color: colors.accentStrong,
                  decoration: TextDecoration.underline,
                  decorationColor: colors.accentStrong,
                ),
                recognizer: recognizer,
              ),
            );
        }
      }
    }

    walk(spans, style);
    if (caret) {
      built.add(
        const WidgetSpan(
          alignment: PlaceholderAlignment.middle,
          child: StreamingCaret(),
        ),
      );
    }
    return built;
  }

  /// Several source lines, kept apart: the author's newline is a line break.
  List<InlineSpan> _lines(
    BuildContext context,
    List<List<MdSpan>> lines, {
    required TextStyle style,
    required bool caret,
    required List<TapGestureRecognizer> links,
  }) {
    final built = <InlineSpan>[];
    for (var i = 0; i < lines.length; i++) {
      if (i > 0) built.add(const TextSpan(text: '\n'));
      final last = i == lines.length - 1;
      built.addAll(
        _line(context, lines[i], style: style, caret: caret && last, links: links),
      );
    }
    return built;
  }

  @override
  Widget build(BuildContext context) {
    final body = widget.style ?? context.cortexText.bodyLarge!;
    final blocks = _blocksFor(widget.text);
    final links = <TapGestureRecognizer>[];
    final children = <Widget>[];

    var first = true;
    for (var i = 0; i < blocks.length; i++) {
      final isLast = i == blocks.length - 1;
      children.add(
        Padding(
          padding: EdgeInsets.only(top: first ? CortexSpace.none : CortexSpace.sm),
          child: _block(
            context,
            blocks[i],
            style: body,
            caret: widget.caret && isLast,
            links: links,
          ),
        ),
      );
      first = false;
    }

    final stale = _links;
    _links = links;
    if (!identical(stale, links)) {
      // The recognisers the previous frame drew are replaced by this one; they
      // are disposed after the frame so nothing in flight is holding them.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        for (final recognizer in stale) {
          recognizer.dispose();
        }
      });
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: children,
    );
  }

  Widget _block(
    BuildContext context,
    MdBlock block, {
    required TextStyle style,
    required bool caret,
    required List<TapGestureRecognizer> links,
  }) {
    final colors = context.cortex;
    final text = context.cortexText;

    return switch (block) {
      MdParagraph() => Text.rich(
        TextSpan(
          children: _lines(context, block.lines,
              style: style, caret: caret, links: links),
        ),
        style: style,
      ),
      MdHeading() => Text.rich(
        TextSpan(
          children: _line(context, block.spans,
              style: _headingStyle(context, block.level), caret: caret, links: links),
        ),
        style: _headingStyle(context, block.level),
      ),
      MdQuote() => Container(
        decoration: BoxDecoration(
          border: Border(
            left: BorderSide(color: colors.outline, width: CortexSize.quoteBar),
          ),
        ),
        padding: const EdgeInsets.only(left: CortexSpace.md),
        child: Text.rich(
          TextSpan(
            children: _lines(context, block.lines,
                style: text.bodyMedium!, caret: caret, links: links),
          ),
          style: text.bodyMedium,
        ),
      ),
      MdList() => _list(context, block,
          style: style, caret: caret, links: links),
      MdCode() => _CodeBlock(block: block, caret: caret),
    };
  }

  Widget _list(
    BuildContext context,
    MdList block, {
    required TextStyle style,
    required bool caret,
    required List<TapGestureRecognizer> links,
  }) {
    var first = true;
    final items = <Widget>[];
    for (var i = 0; i < block.items.length; i++) {
      items.add(
        Padding(
          padding: EdgeInsets.only(top: first ? CortexSpace.none : CortexSpace.xxs),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: <Widget>[
              SizedBox(
                width: CortexSize.listMarkerWidth,
                child: Text(
                  block.ordered ? '${i + 1}.' : '•',
                  style: style,
                ),
              ),
              Expanded(
                child: Text.rich(
                  TextSpan(
                    children: _line(context, block.items[i],
                        style: style,
                        caret: caret && i == block.items.length - 1,
                        links: links),
                  ),
                  style: style,
                ),
              ),
            ],
          ),
        ),
      );
      first = false;
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: items,
    );
  }

  TextStyle _headingStyle(BuildContext context, int level) {
    final text = context.cortexText;
    return switch (level) {
      1 => text.titleLarge!,
      2 => text.titleMedium!,
      _ => text.labelLarge!,
    };
  }
}

/// A fenced block: its own surface, selectable, scrolling sideways so a long
/// line is never wrapped mid-token.
class _CodeBlock extends StatelessWidget {
  const _CodeBlock({required this.block, required this.caret});

  final MdCode block;
  final bool caret;

  @override
  Widget build(BuildContext context) {
    final colors = context.cortex;
    final code = TextStyle(
      fontSize: CortexType.mono.fontSize,
      height: CortexType.mono.height,
      fontFamily: CortexType.mono.fontFamily,
      color: colors.textPrimary,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: <Widget>[
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(CortexSpace.md),
          decoration: BoxDecoration(
            color: colors.surfaceRaised,
            borderRadius: BorderRadius.circular(CortexRadius.sm),
            border: Border.all(color: colors.outline, width: CortexSize.hairline),
          ),
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: SelectableText(block.code, style: code),
          ),
        ),
        if (caret)
          const Padding(
            padding: EdgeInsets.only(top: CortexSpace.xs),
            child: StreamingCaret(),
          ),
      ],
    );
  }
}
