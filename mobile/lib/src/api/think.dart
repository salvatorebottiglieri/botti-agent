/// The model's private reasoning, kept out of its answer.
///
/// A provider that delivers reasoning out-of-band (`reasoning_content`) has it
/// normalised by the server into one inline `thinking…</think>` block inside
/// the content — in the stream deltas and in `done.final_message` alike
/// (`src/cortex/llm/providers/openai.py`). The web client strips those blocks
/// and shows them behind a toggle; this is the same contract for the app, with
/// the extra problem a stream brings: a tag can be cut across two deltas.
///
/// The rule is the web client's, not a new one: whatever is inside a think
/// block is reasoning, everything else is answer, and a block that never closes
/// (still streaming) is all reasoning.
library;

/// The tags the server wraps reasoning in. Matched leniently: `<think` and
/// `</think` up to the next `>`, so `<think >` and `<think foo>` both count.
const String _openTag = '<think';
const String _closeTag = '</think';

/// A piece of text already separated into answer and reasoning.
class ThinkSplit {
  const ThinkSplit({this.answer = '', this.reasoning = ''});

  /// What the user reads as the response.
  final String answer;

  /// What the model thought before writing it.
  final String reasoning;

  bool get isEmpty => answer.isEmpty && reasoning.isEmpty;

  static const ThinkSplit empty = ThinkSplit();
}

/// Splits text that is already complete: a stored message, `done.final_message`.
abstract final class ThinkText {
  static ThinkSplit split(String text) {
    final answer = StringBuffer();
    final reasoning = StringBuffer();
    var index = 0;
    while (index < text.length) {
      final open = text.indexOf(_openTag, index);
      if (open < 0) {
        _append(answer, text.substring(index));
        break;
      }
      _append(answer, text.substring(index, open));
      final openEnd = text.indexOf('>', open);
      if (openEnd < 0) break; // a dangling open tag is not text either
      final close = text.indexOf(_closeTag, openEnd + 1);
      if (close < 0) {
        _append(reasoning, text.substring(openEnd + 1));
        break;
      }
      _append(reasoning, text.substring(openEnd + 1, close));
      final closeEnd = text.indexOf('>', close);
      if (closeEnd < 0) break;
      index = closeEnd + 1;
    }
    return ThinkSplit(answer: answer.toString(), reasoning: reasoning.toString());
  }
}

/// Splits a stream, one delta at a time.
///
/// Stateful on purpose: `feed` holds back the tail of a delta that could still
/// become a tag (`"<thi"`), so nothing that looks like markup reaches the
/// answer, and nothing is lost when the next delta completes it.
class ThinkSplitter {
  final StringBuffer _answer = StringBuffer();
  final StringBuffer _reasoning = StringBuffer();

  /// The tail held back because it may be the start of a tag.
  String _pending = '';
  bool _inReasoning = false;

  /// Whether the next text to arrive is reasoning.
  bool get inReasoning => _inReasoning;

  /// Everything the answer has said so far.
  String get answer => _answer.toString();

  /// Everything the model has thought so far.
  String get reasoning => _reasoning.toString();

  /// Consume one delta and return only what that delta added.
  ThinkSplit feed(String delta) {
    if (delta.isEmpty) return ThinkSplit.empty;
    // What the buffers held before this delta: what they gain is the delta's
    // contribution. Trimming keys off the buffers, not the delta, so a space
    // that lands on a boundary is kept.
    final answerBefore = _answer.length;
    final reasoningBefore = _reasoning.length;
    var buffer = _pending.isEmpty ? delta : '$_pending$delta';
    _pending = '';

    while (buffer.isNotEmpty) {
      if (!_inReasoning) {
        final open = buffer.indexOf(_openTag);
        if (open < 0) {
          final keep = _partialTagTail(buffer, _openTag);
          _append(_answer, keep == 0 ? buffer : buffer.substring(0, buffer.length - keep));
          if (keep > 0) _pending = buffer.substring(buffer.length - keep);
          break;
        }
        _append(_answer, buffer.substring(0, open));
        final openEnd = buffer.indexOf('>', open);
        if (openEnd < 0) {
          _pending = buffer.substring(open);
          break;
        }
        buffer = buffer.substring(openEnd + 1);
        _inReasoning = true;
        continue;
      }

      final close = buffer.indexOf(_closeTag);
      if (close < 0) {
        final keep = _partialTagTail(buffer, _closeTag);
        _append(_reasoning, keep == 0 ? buffer : buffer.substring(0, buffer.length - keep));
        if (keep > 0) _pending = buffer.substring(buffer.length - keep);
        break;
      }
      _append(_reasoning, buffer.substring(0, close));
      final closeEnd = buffer.indexOf('>', close);
      if (closeEnd < 0) {
        _pending = buffer.substring(close);
        break;
      }
      buffer = buffer.substring(closeEnd + 1);
      _inReasoning = false;
    }

    final whole = _answer.toString();
    final thoughts = _reasoning.toString();
    return ThinkSplit(
      answer: whole.substring(answerBefore),
      reasoning: thoughts.substring(reasoningBefore),
    );
  }

  /// Release what `feed` was holding back. A dangling open tag is dropped: it
  /// is markup with no content, and letting it through would put `<think` in
  /// the answer. Call once, when the turn ends.
  ThinkSplit flush() {
    final pending = _pending;
    _pending = '';
    if (pending.isEmpty) return ThinkSplit.empty;
    if (!_inReasoning) return ThinkSplit.empty;
    if (_closeTag.startsWith(pending)) return ThinkSplit.empty;
    _append(_reasoning, pending);
    return ThinkSplit(reasoning: pending);
  }
}

/// Append [text], dropping leading whitespace while the buffer is still empty.
///
/// The server writes `thinking…</think>` at the very start of the content, so
/// the answer would otherwise begin with the newlines that followed the block.
void _append(StringBuffer into, String text) {
  if (text.isEmpty) return;
  final next = into.isEmpty ? text.trimLeft() : text;
  if (next.isEmpty) return;
  into.write(next);
}

/// The length of the longest suffix of [buffer] that is a *partial* [tag].
///
/// A complete tag is found by `indexOf` instead; this only covers the case the
/// delta boundary fell inside the tag itself.
int _partialTagTail(String buffer, String tag) {
  for (var length = tag.length - 1; length > 0; length--) {
    if (buffer.endsWith(tag.substring(0, length))) return length;
  }
  return 0;
}
