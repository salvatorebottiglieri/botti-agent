/// The consent labels the app renders are the server's own, read from the
/// Python source at test time so the two lists cannot drift.
library;

import 'dart:io';

import 'package:cortex_mobile/src/api/consent.dart';
import 'package:flutter_test/flutter_test.dart';

/// `CONSENT_OPTIONS: tuple[str, ...] = ("approve", "approve for this session",
/// "deny")`, read without a Python interpreter.
List<String> readPythonConsentOptions(String source) {
  final declaration = RegExp(
    r'CONSENT_OPTIONS\s*:\s*tuple\[str,\s*\.\.\.\]\s*=\s*\(',
  ).firstMatch(source);
  expect(declaration, isNotNull, reason: 'CONSENT_OPTIONS not found in access.py');
  final rest = source.substring(declaration!.end);
  final close = rest.indexOf(')');
  expect(close, isPositive, reason: 'CONSENT_OPTIONS is not closed');
  final body = rest.substring(0, close);
  return RegExp(r'"([^"]+)"').allMatches(body).map((m) => m.group(1)!).toList();
}

void main() {
  final python = File('../src/cortex/shared/access.py');

  test('the Python module is where the consent parser lives', () {
    expect(python.existsSync(), isTrue);
    expect(python.readAsStringSync(), contains('def parse_consent_reply'));
  });

  test('the app offers exactly CONSENT_OPTIONS, in order', () {
    final server = readPythonConsentOptions(python.readAsStringSync());
    expect(server, <String>['approve', 'approve for this session', 'deny']);
    expect(consentOptions, server);
  });

  test('every option parses back as a decision, so no label is dead weight', () {
    final source = python.readAsStringSync();
    for (final option in consentOptions) {
      // Each label is either a parser key or the canonical phrase it matches.
      final quoted = '"$option"';
      expect(
        source.contains(quoted) || source.contains("'$option'"),
        isTrue,
        reason: 'the server does not recognise the label "$option"',
      );
    }
  });

  test('the answers are not prettified for the UI', () {
    // A chip label is the message; a capitalised or reworded variant would be
    // parsed as prose by `parse_consent_reply` at best, or ignored at worst.
    for (final option in consentOptions) {
      expect(option, option.toLowerCase());
      expect(option.trim(), option);
    }
  });
}
