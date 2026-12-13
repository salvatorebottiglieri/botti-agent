/// The reasoning splitter: the tags the server wraps reasoning in never reach
/// the answer, and a delta boundary may fall anywhere — including inside a tag.
library;

import 'package:cortex_mobile/src/api/think.dart';
import 'package:flutter_test/flutter_test.dart';

/// Feed [deltas] one at a time and concatenate what each feed added.
({String answer, String reasoning}) streamed(List<String> deltas) {
  final splitter = ThinkSplitter();
  final answer = StringBuffer();
  final reasoning = StringBuffer();
  for (final delta in deltas) {
    final chunk = splitter.feed(delta);
    answer.write(chunk.answer);
    reasoning.write(chunk.reasoning);
  }
  final tail = splitter.flush();
  answer.write(tail.answer);
  reasoning.write(tail.reasoning);
  return (answer: answer.toString(), reasoning: reasoning.toString());
}

void main() {
  group('no tags', () {
    test('the whole text is the answer', () {
      final split = streamed(<String>['Just an answer.']);
      expect(split.answer, 'Just an answer.');
      expect(split.reasoning, isEmpty);
    });

    test('a lone "<" is text, not a tag', () {
      expect(streamed(<String>['a < b']).answer, 'a < b');
    });
  });

  group('a complete block', () {
    // Written leniently (`<think >`): the server's own wrapper has no space,
    // and this proves the tag is matched up to the bracket rather than exactly.
    test('a block at the very start leaves only the answer', () {
      final split = streamed(<String>['<think >weigh the options</think >Do this.']);
      expect(split.answer, 'Do this.');
      expect(split.reasoning, 'weigh the options');
    });

    test('the answer keeps its own text before and after', () {
      final split = streamed(<String>['Before. <think >why</think >After.']);
      expect(split.answer, 'Before. After.');
      expect(split.reasoning, 'why');
    });

    test('the newlines after the block are dropped', () {
      expect(streamed(<String>['<think >why</think >\n\nAnswer.']).answer, 'Answer.');
    });

    test('two blocks in one turn', () {
      final split = streamed(<String>['<think >first</think >One. <think >second</think >Two.']);
      expect(split.answer, 'One. Two.');
      expect(split.reasoning, 'firstsecond');
    });
  });

  group('tags cut across deltas', () {
    test('the open tag is split', () {
      final split = streamed(<String>['<thi', 'nk>', 'why', '</think', '>', 'Answer.']);
      expect(split.answer, 'Answer.');
      expect(split.reasoning, 'why');
    });

    test('one character per delta', () {
      const text = '<think >a reason</think >The answer.';
      final split = streamed(<String>[for (final rune in text.runes) String.fromCharCode(rune)]);
      expect(split.answer, 'The answer.');
      expect(split.reasoning, 'a reason');
    });

    test('a partial tag never leaks into the answer', () {
      final splitter = ThinkSplitter();
      splitter.feed('Hello <thi');
      expect(splitter.answer, 'Hello ');
      expect(splitter.answer.contains('<'), isFalse);
    });
  });

  group('a block that never closes', () {
    test('while streaming, everything after the tag is reasoning', () {
      final splitter = ThinkSplitter();
      final chunk = splitter.feed('<think >still thinking');
      expect(chunk.answer, isEmpty);
      expect(chunk.reasoning, 'still thinking');
      expect(splitter.inReasoning, isTrue);
      expect(splitter.answer, isEmpty);
    });

    test('flush drops a dangling close tag and keeps the reasoning before it', () {
      final splitter = ThinkSplitter();
      splitter.feed('<think >done</thi');
      expect(splitter.reasoning, 'done');
      expect(splitter.answer, isEmpty);
      expect(splitter.flush().isEmpty, isTrue);
    });

    test('flush drops a dangling open tag rather than putting it in the answer', () {
      final splitter = ThinkSplitter();
      splitter.feed('Answer <think');
      expect(splitter.answer, 'Answer ');
      expect(splitter.flush().isEmpty, isTrue);
      expect(splitter.answer, 'Answer ');
    });
  });

  group('complete text (history, done frame)', () {
    test('agrees with the stream for the same text', () {
      const text = 'Before. <think >why</think >After.';
      final staticSplit = ThinkText.split(text);
      final streamedSplit = streamed(<String>[text]);
      expect(staticSplit.answer, streamedSplit.answer);
      expect(staticSplit.reasoning, streamedSplit.reasoning);
    });

    test('an unterminated block is all reasoning', () {
      final split = ThinkText.split('<think >no close');
      expect(split.answer, isEmpty);
      expect(split.reasoning, 'no close');
    });

    test('text with no block is untouched', () {
      final split = ThinkText.split('Plain.');
      expect(split.answer, 'Plain.');
      expect(split.reasoning, isEmpty);
    });
  });
}
