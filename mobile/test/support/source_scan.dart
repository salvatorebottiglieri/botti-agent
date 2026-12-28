/// Shared source-scan helpers for the Android boundary and resource tests.
library;

import 'package:flutter_test/flutter_test.dart';

/// The body of a Kotlin function (between its first `{` and matching `}`).
String functionBody(String source, String name) {
  final match = RegExp('fun\\s+$name\\s*\\(').firstMatch(source);
  expect(match, isNotNull, reason: 'Kotlin function $name not found');
  final open = source.indexOf('{', match!.end);
  expect(open, greaterThanOrEqualTo(0), reason: 'Kotlin function $name has no body');
  var depth = 0;
  for (var i = open; i < source.length; i++) {
    final char = source[i];
    if (char == '{') depth++;
    if (char == '}') {
      depth--;
      if (depth == 0) return source.substring(open + 1, i);
    }
  }
  fail('Unbalanced Kotlin body for $name');
}

/// How often [needle] occurs in [source].
int countOccurrences(String source, String needle) {
  var count = 0;
  var start = 0;
  while (true) {
    final index = source.indexOf(needle, start);
    if (index < 0) return count;
    count++;
    start = index + needle.length;
  }
}
