/// The UnifiedPush background entry point: the flag check, the payload to
/// AppNotification mapping and the injected registrar seam.
library;

import 'dart:convert';

import 'package:cortex_mobile/src/notifications/background.dart';
import 'package:cortex_mobile/src/notifications/payload.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

String _goalPayload({
  String goalId = 'goal-1',
  String status = 'completed',
  String description = 'Find TODOs in the repo',
  String? message,
  String? error,
}) {
  return jsonEncode(<String, Object?>{
    'kind': goalTerminalKind,
    'goal_id': goalId,
    'status': status,
    'description': description,
    'message': message,
    'error': error,
  });
}

String _consentPayload({
  String sessionId = 'session-1',
  String toolCallId = 'call-9',
  String question = 'Approve shell to run rm -rf build/cache?',
}) {
  return jsonEncode(<String, Object?>{
    'kind': consentPendingKind,
    'session_id': sessionId,
    'tool_name': 'shell',
    'tool_call_id': toolCallId,
    'question': question,
  });
}

void main() {
  test('isUnifiedPushBackground is true only when the flag is present', () {
    expect(isUnifiedPushBackground(const <String>['--unifiedpush-bg']), isTrue);
    expect(isUnifiedPushBackground(const <String>['--other', '--unifiedpush-bg']), isTrue);
    expect(isUnifiedPushBackground(const <String>[]), isFalse);
    expect(isUnifiedPushBackground(const <String>['--unifiedpush-bgx']), isFalse);
    expect(isUnifiedPushBackground(const <String>['--other']), isFalse);
  });

  test('backgroundNotificationFromPayload maps a goal_terminal to an exact AppNotification', () {
    final notification = backgroundNotificationFromPayload(
      _goalPayload(
        goalId: 'goal-7',
        status: 'failed',
        description: 'Run the nightly backup',
        error: 'Max iterations exceeded',
      ),
    );

    expect(notification, isNotNull);
    expect(notification!.key, 'goal:goal-7:failed');
    expect(notification.title, 'Goal failed');
    expect(notification.body, 'Run the nightly backup — Max iterations exceeded');
    expect(notification.target, isA<GoalTarget>());
    expect((notification.target as GoalTarget).goalId, 'goal-7');
  });

  test('backgroundNotificationFromPayload maps a consent_pending to an exact AppNotification', () {
    final notification = backgroundNotificationFromPayload(
      _consentPayload(sessionId: 'session-3', toolCallId: 'call-4'),
    );

    expect(notification, isNotNull);
    expect(notification!.key, 'consent:session-3:call-4');
    expect(notification.title, 'Consent needed');
    expect(notification.body, 'Approve shell to run rm -rf build/cache?');
    expect(notification.target, isA<SessionTarget>());
    expect((notification.target as SessionTarget).sessionId, 'session-3');
  });

  test('backgroundNotificationFromPayload ignores unknown and malformed payloads', () {
    expect(backgroundNotificationFromPayload('{"kind": "goal_progress", "goal_id": "g1"}'), isNull);
    expect(backgroundNotificationFromPayload('not json'), isNull);
    expect(backgroundNotificationFromPayload('{"kind": "goal_terminal", "status": "completed"}'), isNull);
    expect(backgroundNotificationFromPayload('{"kind": "consent_pending", "session_id": "s1"}'), isNull);
  });

  test('runUnifiedPushBackground wires the injected registrar to the gateway', () async {
    TestWidgetsFlutterBinding.ensureInitialized();
    final registrar = FakePushEndpointRegistrar();
    final gateway = FakeNotificationGateway();

    await runUnifiedPushBackground(registrar: registrar, gateway: gateway);
    expect(registrar.startCalls, 1);

    registrar.deliver(_goalPayload(goalId: 'goal-5'));
    await pumpEventQueue();

    expect(gateway.shown, hasLength(1));
    expect(gateway.shown.single.key, 'goal:goal-5:completed');
    expect(gateway.shown.single.title, 'Goal completed');
    expect(gateway.shown.single.target, isA<GoalTarget>());
    await registrar.dispose();
  });
}
