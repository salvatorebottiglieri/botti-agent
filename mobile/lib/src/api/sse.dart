/// A pure Server-Sent Events parser.
///
/// It knows nothing about Cortex, HTTP or Flutter: it takes text chunks and
/// returns complete frames. That is what makes the awkward cases — a frame
/// split across chunks, multi-line `data:`, `\r\n`/`\r`/`\n` line endings, a
/// trailing frame with no blank line — testable without a socket.
library;

/// One dispatched SSE event.
class SseFrame {
  const SseFrame({required this.event, required this.data, this.id});

  /// The `event:` field; empty when the stream did not name one (the SSE
  /// default type is `message`, which the app does not use).
  final String event;

  /// The `data:` field, multi-line values joined with `\n`.
  final String data;

  /// The `id:` field, when the server sent one.
  final String? id;

  @override
  String toString() => 'SseFrame(event: $event, data: $data)';
}

/// Incremental SSE parser: feed [add] every chunk, get back whatever frames
/// completed. Call [close] when the body ends to flush a frame the server sent
/// without a terminating blank line (a stream that ends without `done`).
class SseParser {
  final StringBuffer _line = StringBuffer();
  final List<String> _data = <String>[];
  String? _event;
  String? _id;
  bool _started = false;

  /// A `\r` at the very end of a chunk: it is a line break, but a `\n` may
  /// still follow in the next chunk and belongs to the same break.
  bool _pendingCr = false;

  /// The bytes of a `data:` line are text, not JSON, until the frame closes.
  List<SseFrame> add(String chunk) {
    final frames = <SseFrame>[];
    var i = 0;
    // A byte-order mark may lead the first chunk; it is not part of a field.
    if (!_started && chunk.isNotEmpty) {
      _started = true;
      if (chunk.codeUnitAt(0) == 0xFEFF) i = 1;
    }
    if (_pendingCr) {
      _pendingCr = false;
      _endLine(frames);
      if (i < chunk.length && chunk.codeUnitAt(i) == _lf) i++;
    }
    while (i < chunk.length) {
      final c = chunk.codeUnitAt(i);
      if (c == _lf) {
        _endLine(frames);
        i++;
      } else if (c == _cr) {
        // `\r\n` is one break. A `\r` with nothing after it is held until
        // the next chunk, because that chunk may start with the `\n`.
        if (i + 1 == chunk.length) {
          _pendingCr = true;
        } else {
          _endLine(frames);
          i += chunk.codeUnitAt(i + 1) == _lf ? 1 : 0;
        }
        i++;
      } else {
        _line.writeCharCode(c);
        i++;
      }
    }
    return frames;
  }

  /// Flush at end of body: a last line without a break, then a frame with no
  /// blank line after it, are both dispatched rather than dropped.
  List<SseFrame> close() {
    final frames = <SseFrame>[];
    if (_pendingCr) {
      _pendingCr = false;
      _endLine(frames);
    }
    if (_line.isNotEmpty) _endLine(frames);
    _dispatch(frames);
    return frames;
  }

  void _endLine(List<SseFrame> frames) {
    final line = _line.toString();
    _line.clear();
    if (line.isEmpty) {
      _dispatch(frames);
      return;
    }
    if (line.startsWith(':')) return; // comment / keep-alive
    final colon = line.indexOf(':');
    if (colon < 0) return; // a field with no value is not used here
    final field = line.substring(0, colon);
    var value = line.substring(colon + 1);
    if (value.startsWith(' ')) value = value.substring(1);
    switch (field) {
      case 'event':
        _event = value;
      case 'data':
        _data.add(value);
      case 'id':
        _id = value;
      default:
        // `retry:` and unknown fields are ignored, not fatal.
        break;
    }
  }

  /// A frame with no `data:` line carries nothing this app can decode, so it
  /// is not dispatched — which is also how a chunk cut in the middle of a
  /// field name ends silently instead of as a nameless event.
  void _dispatch(List<SseFrame> frames) {
    if (_data.isNotEmpty) {
      frames.add(
        SseFrame(
          event: _event ?? '',
          data: _data.join('\n'),
          id: _id,
        ),
      );
    }
    _event = null;
    _id = null;
    _data.clear();
  }

  static const int _lf = 0x0A;
  static const int _cr = 0x0D;
}
