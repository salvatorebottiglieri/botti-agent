/// The SSE parser and the event decoder: the wire contract in unit tests.
library;

import 'package:cortex_mobile/src/api/sse.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:flutter_test/flutter_test.dart';

List<SseFrame> feed(SseParser parser, List<String> chunks) {
  final frames = <SseFrame>[];
  for (final chunk in chunks) {
    frames.addAll(parser.add(chunk));
  }
  frames.addAll(parser.close());
  return frames;
}

List<TurnEvent> decode(List<SseFrame> frames) => frames
    .map(decodeTurnEvent)
    .whereType<TurnEvent>()
    .toList(growable: false);

void main() {
  group('SseParser', () {
    test('parses one frame from one chunk', () {
      final frames = feed(
        SseParser(),
        <String>['event: text\ndata: {"delta":"hello"}\n\n'],
      );
      expect(frames, hasLength(1));
      expect(frames.single.event, 'text');
      expect(frames.single.data, '{"delta":"hello"}');
    });

    test('a frame split across chunks is not dispatched early', () {
      final parser = SseParser();
      expect(parser.add('event: te'), isEmpty);
      expect(parser.add('xt\ndata: {"delta":'), isEmpty);
      final frames = parser.add('"part"}\n\n');
      expect(frames, hasLength(1));
      expect(frames.single.event, 'text');
      expect(decode(frames).single, isA<TextDeltaEvent>());
    });

    test('multi-line data is joined with newlines', () {
      final frames = feed(
        SseParser(),
        <String>['event: text\n', 'data: line one\n', 'data: line two\n\n'],
      );
      expect(frames.single.data, 'line one\nline two');
    });

    test('CRLF and bare CR line endings are one break', () {
      final frames = feed(
        SseParser(),
        <String>['event: done\r\ndata: {"iterations":2}\r\n\r\n'],
      );
      expect(frames, hasLength(1));
      expect(frames.single.event, 'done');
      expect(decode(frames).single, isA<TurnDoneEvent>());
    });

    test('a CRLF split across chunks does not dispatch twice', () {
      final frames = feed(
        SseParser(),
        <String>['event: text\r', '\ndata: {"delta":"a"}\r\n\r\n'],
      );
      expect(frames, hasLength(1));
      expect(frames.single.event, 'text');
    });

    test('comments and keep-alives dispatch nothing', () {
      final frames = feed(SseParser(), <String>[': keep-alive\n\n']);
      expect(frames, isEmpty);
    });

    test('a stream that ends without a blank line still yields its frame', () {
      final frames = feed(
        SseParser(),
        <String>['event: text\ndata: {"delta":"cut off at the end"}'],
      );
      expect(frames, hasLength(1));
      expect(decode(frames).single, isA<TextDeltaEvent>());
    });

    test('a stream that ends mid-line yields nothing from the half line', () {
      final frames = feed(SseParser(), <String>['event: te']);
      expect(frames, isEmpty);
    });

    test('unknown event types are frames, and decoding ignores them', () {
      final frames = feed(
        SseParser(),
        <String>[
          'event: goal.status\ndata: {"status":"running"}\n\n',
          'event: text\ndata: {"delta":"after"}\n\n',
        ],
      );
      expect(frames, hasLength(2));
      final events = decode(frames);
      expect(events, hasLength(1));
      expect(events.single, isA<TextDeltaEvent>());
    });

    test('a frame whose data is not a JSON object is ignored, not fatal', () {
      final frames = feed(
        SseParser(),
        <String>[
          'event: text\ndata: not json\n\n',
          'event: text\ndata: [1,2]\n\n',
          'event: text\ndata: {"delta":"ok"}\n\n',
        ],
      );
      final events = decode(frames);
      expect(events, hasLength(1));
      expect((events.single as TextDeltaEvent).delta, 'ok');
    });
  });

  group('decodeTurnEvent', () {
    SseFrame frame(String event, String data) => SseFrame(event: event, data: data);

    test('thinking carries the placeholder message', () {
      final event = decodeTurnEvent(frame('thinking', '{"message":"Working on it"}'));
      expect(event, isA<ThinkingEvent>());
      expect((event! as ThinkingEvent).message, 'Working on it');
    });

    test('tool_start and tool_done carry name, call id, outcome and duration', () {
      final start = decodeTurnEvent(frame(
        'tool_start',
        '{"tool_name":"file_read","tool_call_id":"call-1"}',
      ))! as ToolStartEvent;
      expect(start.toolName, 'file_read');
      expect(start.toolCallId, 'call-1');

      final done = decodeTurnEvent(frame(
        'tool_done',
        '{"tool_name":"file_read","tool_call_id":"call-1","success":true,'
        '"output":"42 lines","error":null,"execution_time_ms":12.5}',
      ))! as ToolDoneEvent;
      expect(done.success, isTrue);
      expect(done.output, '42 lines');
      expect(done.executionTimeMs, 12.5);
    });

    test('ask_user carries the question and its options', () {
      final event = decodeTurnEvent(frame(
        'ask_user',
        '{"question":"Which branch?","options":["main","develop"]}',
      ))! as AskUserEvent;
      expect(event.question, 'Which branch?');
      expect(event.options, <String>['main', 'develop']);
    });

    test('consent_requested carries the pending call and the three answers', () {
      final event = decodeTurnEvent(frame(
        'consent_requested',
        '{"tool_name":"shell","tool_call_id":"call-9","question":"Run git push?",'
        '"options":["approve","approve for this session","deny"]}',
      ))! as ConsentRequestedEvent;
      expect(event.toolName, 'shell');
      expect(event.toolCallId, 'call-9');
      expect(event.options, <String>['approve', 'approve for this session', 'deny']);
    });

    test('done renames final_message and tool_calls', () {
      final event = decodeTurnEvent(frame(
        'done',
        '{"final_message":"All done","tool_calls":["file_read"],"iterations":3}',
      ))! as TurnDoneEvent;
      expect(event.finalMessage, 'All done');
      expect(event.toolCalls, <String>['file_read']);
      expect(event.iterations, 3);
    });

    test('error carries the text and the code', () {
      final event = decodeTurnEvent(frame(
        'error',
        '{"error":"iteration cap","code":"max_iterations"}',
      ))! as TurnErrorEvent;
      expect(event.error, 'iteration cap');
      expect(event.code, 'max_iterations');
    });

    test('error without a code has a null code', () {
      final event = decodeTurnEvent(frame('error', '{"error":"boom","code":null}'))!
          as TurnErrorEvent;
      expect(event.code, isNull);
    });
  });
}
