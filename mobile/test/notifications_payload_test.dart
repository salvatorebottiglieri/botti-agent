/// The push wire contract: the decoder, the text the app composes from facts,
/// the key-derived notification id, and the contract pinned against the Python
/// source (like `consent_options_test.dart`).
library;

import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/src/notifications/payload.dart';
import 'package:flutter_test/flutter_test.dart';

String goalJson({
  String kind = goalTerminalKind,
  Object? goalId = 'goal-1',
  Object? status = 'completed',
  Object? description = 'Find TODOs in the repo',
  Object? message = '3 open, 1 waiting on the build',
  Object? error,
  Map<String, Object?> extra = const <String, Object?>{},
}) {
  return jsonEncode(<String, Object?>{
    'kind': kind,
    'goal_id': goalId,
    'status': status,
    'description': description,
    'message': message,
    'error': error,
    ...extra,
  });
}

String consentJson({
  String kind = consentPendingKind,
  Object? sessionId = 'session-1',
  Object? toolName = 'shell',
  Object? toolCallId = 'call-9',
  Object? question = 'Approve shell to run rm -rf build/cache?',
  Map<String, Object?> extra = const <String, Object?>{},
}) {
  return jsonEncode(<String, Object?>{
    'kind': kind,
    'session_id': sessionId,
    'tool_name': toolName,
    'tool_call_id': toolCallId,
    'question': question,
    ...extra,
  });
}

/// The enum members of `NotificationKind` in the Python source.
Map<String, String> readPythonKinds(String source) {
  final body = RegExp(r'class NotificationKind\(StrEnum\):(.*?)(?:\n\S|\Z)', dotAll: true)
      .firstMatch(source);
  expect(body, isNotNull, reason: 'NotificationKind not found in models.py');
  return <String, String>{
    for (final m in RegExp(r'([A-Z_]+)\s*=\s*"([^"]+)"').allMatches(body!.group(1)!))
      m.group(1)!: m.group(2)!,
  };
}

/// The literal dict keys of one `fields={...}` block in the publisher, for the
/// payload whose `key` starts with [keyPrefix].
Set<String> readPythonWireKeys(String source, String keyPrefix) {
  final key = RegExp('key=f"${RegExp.escape(keyPrefix)}').firstMatch(source);
  expect(key, isNotNull, reason: 'no notification with key $keyPrefix in publisher.py');
  final fields = source.indexOf('fields={', key!.end);
  expect(fields, isPositive, reason: 'no fields block for $keyPrefix');
  final close = source.indexOf('}', fields);
  final block = source.substring(fields, close);
  return RegExp(r'"([a-z_]+)"\s*:').allMatches(block).map((m) => m.group(1)!).toSet();
}

void main() {
  group('decodeNotificationPayload', () {
    test('a goal_terminal payload decodes to its exact facts', () {
      final decoded = decodeNotificationPayload(
        goalJson(goalId: 'goal-7', status: 'failed', error: 'Max iterations exceeded'),
      );
      expect(decoded, isA<GoalTerminalNotification>());
      final goal = decoded! as GoalTerminalNotification;
      expect(goal.goalId, 'goal-7');
      expect(goal.status, 'failed');
      expect(goal.description, 'Find TODOs in the repo');
      expect(goal.message, '3 open, 1 waiting on the build');
      expect(goal.error, 'Max iterations exceeded');
      expect(goal.key, 'goal:goal-7:failed');
    });

    test('a consent_pending payload decodes to its exact facts', () {
      final decoded = decodeNotificationPayload(consentJson(sessionId: 'session-3', toolCallId: 'call-4'));
      expect(decoded, isA<ConsentPendingNotification>());
      final consent = decoded! as ConsentPendingNotification;
      expect(consent.sessionId, 'session-3');
      expect(consent.toolName, 'shell');
      expect(consent.toolCallId, 'call-4');
      expect(consent.question, 'Approve shell to run rm -rf build/cache?');
      expect(consent.key, 'consent:session-3:call-4');
    });

    test('unknown kind is ignored', () {
      expect(decodeNotificationPayload(goalJson(kind: 'goal_progress')), isNull);
      expect(decodeNotificationPayload(goalJson(kind: 'turn_finished')), isNull);
    });

    test('missing required ids yield null, never a throw', () {
      expect(decodeNotificationPayload(goalJson(goalId: null)), isNull);
      expect(decodeNotificationPayload(goalJson(goalId: '')), isNull);
      expect(decodeNotificationPayload(goalJson(status: null)), isNull);
      expect(decodeNotificationPayload(goalJson(status: '')), isNull);
      expect(decodeNotificationPayload(goalJson(status: 'cancelled')), isNull);
      expect(decodeNotificationPayload(goalJson(goalId: 42)), isNull);
      expect(decodeNotificationPayload(consentJson(sessionId: null)), isNull);
      expect(decodeNotificationPayload(consentJson(toolName: null)), isNull);
      expect(decodeNotificationPayload(consentJson(toolCallId: null)), isNull);
      expect(decodeNotificationPayload(consentJson(question: null)), isNull);
      expect(decodeNotificationPayload(consentJson(toolCallId: '')), isNull);
    });

    test('non-JSON and non-object payloads are null, never an exception', () {
      expect(decodeNotificationPayload(''), isNull);
      expect(decodeNotificationPayload('not json at all'), isNull);
      expect(decodeNotificationPayload('{"kind":'), isNull);
      expect(decodeNotificationPayload('["goal_terminal"]'), isNull);
      expect(decodeNotificationPayload('null'), isNull);
      expect(decodeNotificationPayload('42'), isNull);
      expect(decodeNotificationPayload('{}'), isNull);
    });

    test('extra fields are tolerated on both kinds', () {
      final goal = decodeNotificationPayload(
        goalJson(extra: <String, Object?>{'title': 'server rendered', 'body': 'nope', 'iterations': 3}),
      );
      expect(goal, isA<GoalTerminalNotification>());
      expect((goal! as GoalTerminalNotification).goalId, 'goal-1');

      final consent = decodeNotificationPayload(
        consentJson(extra: <String, Object?>{'tool': 'shell', 'expires_at': 1.0}),
      );
      expect(consent, isA<ConsentPendingNotification>());
    });

    test('optional goal facts degrade: description defaults to empty, message/error nullable', () {
      final decoded = decodeNotificationPayload(
        jsonEncode(<String, Object?>{'kind': 'goal_terminal', 'goal_id': 'g', 'status': 'completed'}),
      );
      final goal = decoded! as GoalTerminalNotification;
      expect(goal.description, '');
      expect(goal.message, isNull);
      expect(goal.error, isNull);
    });
  });

  group('notificationText', () {
    test('a completed goal names the outcome and shows the description', () {
      final text = notificationText(
        const GoalTerminalNotification(
          goalId: 'g',
          status: 'completed',
          description: 'Find TODOs in the repo',
          message: '3 open, 1 waiting on the build',
        ),
      );
      expect(text.title, 'Goal completed');
      expect(text.body, 'Find TODOs in the repo');
    });

    test('a completed goal without a description falls back to the message, then to a sentence', () {
      expect(
        notificationText(
          const GoalTerminalNotification(goalId: 'g', status: 'completed', message: 'All tidy'),
        ).body,
        'All tidy',
      );
      expect(
        notificationText(const GoalTerminalNotification(goalId: 'g', status: 'completed')).body,
        'A goal finished.',
      );
    });

    test('a failed goal joins the description and the error', () {
      final text = notificationText(
        const GoalTerminalNotification(
          goalId: 'g',
          status: 'failed',
          description: 'Run the nightly backup',
          error: 'Max iterations exceeded',
        ),
      );
      expect(text.title, 'Goal failed');
      expect(text.body, 'Run the nightly backup — Max iterations exceeded');
      expect(
        notificationText(
          const GoalTerminalNotification(goalId: 'g', status: 'failed', description: 'Backup'),
        ).body,
        'Backup',
      );
      expect(
        notificationText(
          const GoalTerminalNotification(goalId: 'g', status: 'failed', error: 'Timeout'),
        ).body,
        'Timeout',
      );
      expect(
        notificationText(const GoalTerminalNotification(goalId: 'g', status: 'failed')).body,
        'A goal failed.',
      );
    });

    test('a consent request says what waits, or a sentence when the question is empty', () {
      final text = notificationText(
        const ConsentPendingNotification(
          sessionId: 's',
          toolName: 'shell',
          toolCallId: 'c',
          question: 'Approve shell to run rm -rf build/cache?',
        ),
      );
      expect(text.title, 'Consent needed');
      expect(text.body, 'Approve shell to run rm -rf build/cache?');
      expect(
        notificationText(
          const ConsentPendingNotification(sessionId: 's', toolName: 'shell', toolCallId: 'c', question: ''),
        ).body,
        'A tool call is waiting for your approval.',
      );
    });

    test('goalText is the one rule local and push notifications share', () {
      expect(
        goalText(status: 'completed', description: 'Find TODOs in the repo', message: 'All tidy'),
        (title: 'Goal completed', body: 'Find TODOs in the repo'),
      );
      expect(
        goalText(status: 'completed', description: ' ', message: 'All tidy'),
        (title: 'Goal completed', body: 'All tidy'),
      );
      expect(
        goalText(status: 'completed', description: '', message: null),
        (title: 'Goal completed', body: 'A goal finished.'),
      );
      expect(
        goalText(status: 'failed', description: 'Backup', error: 'Timeout'),
        (title: 'Goal failed', body: 'Backup — Timeout'),
      );
      expect(
        goalText(status: 'failed', description: '', error: 'Timeout'),
        (title: 'Goal failed', body: 'Timeout'),
      );
      expect(
        goalText(status: 'failed', description: '', error: null),
        (title: 'Goal failed', body: 'A goal failed.'),
      );
    });

    test('long content stays complete here: the shade clamps, the text is not rewritten', () {
      final longDescription = 'Reorganise every document under ~/Documents into year and project '
          'folders, deduplicate drafts, keep the existing naming convention and report every file '
          'that could not be classified. ${'x' * 200}';
      final longError = 'Max iterations exceeded while waiting on the host access sidecar which '
          'did not answer within the configured timeout.';
      final text = notificationText(
        GoalTerminalNotification(
          goalId: 'g',
          status: 'failed',
          description: longDescription,
          error: longError,
        ),
      );
      expect(text.title, 'Goal failed');
      expect(text.body, contains(longDescription));
      expect(text.body, contains(longError));
      expect(text.body, contains(' — '));
      expect(text.body.length, greaterThan(300));
    });
  });

  group('consent notification carries no actions', () {
    test('answer/option/action fields sent along are ignored, never rendered', () {
      final decoded = decodeNotificationPayload(
        consentJson(
          extra: <String, Object?>{
            'options': <String>['approve', 'approve for this session', 'deny'],
            'actions': <String, Object?>{'approve': 'approve'},
            'answer': 'approve',
          },
        ),
      );
      expect(decoded, isA<ConsentPendingNotification>());
      final consent = decoded! as ConsentPendingNotification;
      expect(consent.key, 'consent:session-1:call-9');
      final text = notificationText(consent);
      expect(text.title, 'Consent needed');
      expect(text.body, 'Approve shell to run rm -rf build/cache?');
      // No label leaks into the notification: the app never answers from the shade.
      expect(text.body, isNot(contains('approve for this session')));
      expect(text.title, isNot(contains('approve')));
    });
  });

  group('notificationIdFor', () {
    test('the same key always maps to the same 31-bit id', () {
      final first = notificationIdFor('goal:goal-1:completed');
      final second = notificationIdFor('goal:goal-1:completed');
      expect(first, second);
      expect(notificationIdFor('goal:g:completed'), notificationIdFor('goal:g:completed'));
      expect(first, greaterThanOrEqualTo(0));
      expect(first, lessThanOrEqualTo(0x7fffffff));
    });

    test('keys that differ by one character map to different ids', () {
      const witnesses = <(String, String)>[
        ('goal:goal-1:completed', 'goal:goal-1:failed'),
        ('consent:session-1:call-9', 'consent:session-1:call-8'),
        ('turn:session-1:0', 'turn:session-1:1'),
        ('goal:goal-1:completed', 'goal:goal-2:completed'),
      ];
      for (final (left, right) in witnesses) {
        expect(notificationIdFor(left), isNot(notificationIdFor(right)), reason: '$left vs $right');
      }
    });

    test('local and push keys agree: the turn/consent/goal prefixes are the D3 keys', () {
      final goal = decodeNotificationPayload(goalJson(goalId: 'g1', status: 'completed'))!;
      final consent = decodeNotificationPayload(consentJson(sessionId: 's1', toolCallId: 'c1'))!;
      expect(goal.key, 'goal:g1:completed');
      expect(consent.key, 'consent:s1:c1');
      expect(notificationIdFor(goal.key), notificationIdFor('goal:g1:completed'));

      // A consent halt on the live stream uses the consent key, not the turn key.
      final center = File('lib/src/state/notification_center.dart').readAsStringSync();
      expect(center, contains("key: 'consent:\$sessionId:\$toolCallId'"));
      final controller = File('lib/src/state/chat_controller.dart').readAsStringSync();
      expect(controller, contains('onConsentHalted('));
    });
  });

  group('contract with the Python source', () {
    final models = File('../src/cortex/notifications/models.py');
    final publisher = File('../src/cortex/notifications/publisher.py');

    test('the Python module is where the notification vocabulary lives', () {
      expect(models.existsSync(), isTrue);
      expect(publisher.existsSync(), isTrue);
      expect(models.readAsStringSync(), contains('class NotificationKind(StrEnum)'));
    });

    test('the app kinds equal NotificationKind in models.py', () {
      final kinds = readPythonKinds(models.readAsStringSync());
      expect(kinds['GOAL_TERMINAL'], 'goal_terminal');
      expect(kinds['CONSENT_PENDING'], 'consent_pending');
      expect(goalTerminalKind, kinds['GOAL_TERMINAL']);
      expect(consentPendingKind, kinds['CONSENT_PENDING']);
    });

    test('the wire key sets pinned on both sides', () {
      final source = publisher.readAsStringSync();
      expect(
        readPythonWireKeys(source, 'goal:'),
        <String>{'goal_id', 'status', 'description', 'message', 'error'},
      );
      expect(
        readPythonWireKeys(source, 'consent:'),
        <String>{'session_id', 'tool_name', 'tool_call_id', 'question'},
      );
      // The consent payload has no answer/option/action key at all.
      final consentKeys = readPythonWireKeys(source, 'consent:');
      for (final forbidden in <String>['answer', 'options', 'option', 'action', 'actions']) {
        expect(consentKeys.contains(forbidden), isFalse, reason: forbidden);
      }
    });

    test('the keys the publisher emits are the keys the app decoder accepts', () {
      final goalKeys = readPythonWireKeys(publisher.readAsStringSync(), 'goal:');
      final decoded = decodeNotificationPayload(
        jsonEncode(<String, Object?>{
          'kind': goalTerminalKind,
          for (final key in goalKeys) key: key == 'goal_id' ? 'g' : (key == 'status' ? 'completed' : 'x'),
        }),
      );
      expect(decoded, isA<GoalTerminalNotification>());
      final consentKeys = readPythonWireKeys(publisher.readAsStringSync(), 'consent:');
      final consent = decodeNotificationPayload(
        jsonEncode(<String, Object?>{
          'kind': consentPendingKind,
          for (final key in consentKeys) key: 'v-$key',
        }),
      );
      expect(consent, isA<ConsentPendingNotification>());
    });
  });
}
