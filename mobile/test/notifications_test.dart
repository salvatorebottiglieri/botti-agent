/// Local and push notifications: the one gateway path, suppression while the
/// app is in front, the device registration lifecycle, the rationale, the
/// Status section, tap navigation and the frozen consent card on reopen.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/notifications/payload.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/presence.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/storage/push_subscription_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:cortex_mobile/src/ui/chat/parts.dart';
import 'package:cortex_mobile/src/ui/goals_screen.dart';
import 'package:cortex_mobile/src/ui/home_shell.dart';
import 'package:cortex_mobile/src/ui/pairing_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

const Health _healthy = Health(
  status: 'healthy',
  components: <String, HealthComponent>{
    'database': HealthComponent(name: 'database', status: 'healthy', latencyMs: 2.5),
  },
  version: '0.1.0',
);

const Goal _runningGoal = Goal(
  id: 'goal-1',
  description: 'Tidy the notes',
  status: 'running',
  priority: 'normal',
);

const Goal _completedGoal = Goal(
  id: 'goal-1',
  description: 'Tidy the notes',
  status: 'completed',
  priority: 'normal',
  resultMessage: 'All tidy',
);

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
  String toolName = 'shell',
  String toolCallId = 'call-9',
  String question = 'Approve shell to run rm -rf build/cache?',
}) {
  return jsonEncode(<String, Object?>{
    'kind': consentPendingKind,
    'session_id': sessionId,
    'tool_name': toolName,
    'tool_call_id': toolCallId,
    'question': question,
  });
}

/// State-level harness: one container with fake seams and no widgets.
class StateHarness {
  StateHarness({
    FakeCortexApi? api,
    FakeNotificationGateway? gateway,
    FakePushEndpointRegistrar? registrar,
    MemoryPushSubscriptionStore? store,
    AppPresence? presence,
  })  : api = api ?? FakeCortexApi(),
        gateway = gateway ?? FakeNotificationGateway(),
        registrar = registrar ?? FakePushEndpointRegistrar(),
        store = store ?? MemoryPushSubscriptionStore(),
        presence = presence ?? presenceOf(resumed: false) {
    container = ProviderContainer.test(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(this.api),
        notificationGatewayProvider.overrideWithValue(this.gateway),
        pushEndpointRegistrarProvider.overrideWithValue(this.registrar),
        pushSubscriptionStoreProvider.overrideWithValue(this.store),
        appPresenceProvider.overrideWithValue(this.presence),
      ],
    );
    addTearDown(this.registrar.dispose);
  }

  final FakeCortexApi api;
  final FakeNotificationGateway gateway;
  final FakePushEndpointRegistrar registrar;
  final MemoryPushSubscriptionStore store;
  final AppPresence presence;
  late final ProviderContainer container;

  NotificationCenter get center => container.read(notificationCenterProvider.notifier);
  NotificationCenterState get centerState => container.read(notificationCenterProvider);
  ChatController get chat => container.read(chatProvider.notifier);
  ChatState get chatState => container.read(chatProvider);
  GoalDetailController get goals => container.read(goalDetailProvider.notifier);
}

/// Widget-level harness: the whole app with fake seams.
class AppHarness {
  AppHarness({
    required this.api,
    required this.gateway,
    required this.registrar,
    required this.store,
    required this.presence,
    required this.pairingStore,
  });

  final FakeCortexApi api;
  final FakeNotificationGateway gateway;
  final FakePushEndpointRegistrar registrar;
  final MemoryPushSubscriptionStore store;
  final AppPresence presence;
  final MemoryPairingStore pairingStore;

  static Future<AppHarness> pump(
    WidgetTester tester, {
    Pairing? pairing = _pairing,
    FakeCortexApi? api,
    FakeNotificationGateway? gateway,
    FakePushEndpointRegistrar? registrar,
    MemoryPushSubscriptionStore? store,
    MemoryPairingStore? pairingStore,
    AppPresence? presence,
    Size size = const Size(420, 900),
  }) async {
    final harness = AppHarness(
      api: api ?? FakeCortexApi(),
      gateway: gateway ?? FakeNotificationGateway(),
      registrar: registrar ?? FakePushEndpointRegistrar(),
      // Most widget tests are about something else than the one-time sheet.
      store: store ?? MemoryPushSubscriptionStore(rationaleShown: true),
      presence: presence ?? presenceOf(resumed: true),
      pairingStore: pairingStore ?? MemoryPairingStore(pairing),
    );
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    addTearDown(harness.registrar.dispose);

    await tester.pumpWidget(
      ProviderScope(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(harness.pairingStore),
          cortexApiProvider.overrideWithValue(harness.api),
          connectionTesterProvider.overrideWithValue((url, token) async => _healthy),
          notificationGatewayProvider.overrideWithValue(harness.gateway),
          pushEndpointRegistrarProvider.overrideWithValue(harness.registrar),
          pushSubscriptionStoreProvider.overrideWithValue(harness.store),
          appPresenceProvider.overrideWithValue(harness.presence),
        ],
        child: const CortexApp(),
      ),
    );
    await pumpFrames(tester, frames: 10);
    return harness;
  }

  /// Pair through the screen, as a first launch does.
  Future<void> pairThroughScreen(WidgetTester tester) async {
    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), 'http://10.0.2.2:8000');
    await tester.enterText(find.widgetWithText(TextField, 'Token'), 'ctx_abc');
    await tester.pump();
    await tester.tap(find.text('Pair'));
    await pumpFrames(tester, frames: 12);
    await pumpTransition(tester);
  }

  Future<void> openStatus(WidgetTester tester) async {
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Status')));
    await pumpFrames(tester, frames: 6);
  }
}

/// Whether any rich text on screen contains [needle] (markdown renders as
/// RichText, which `find.text` alone does not match).
bool hasRichText(WidgetTester tester, String needle) {
  return tester
      .widgetList<RichText>(find.byType(RichText))
      .any((rich) => rich.text.toPlainText().contains(needle));
}

void main() {
  setUpAll(serveTestAssets);

  group('presence and storage seams', () {
    test('AppPresence counts only resumed as resumed', () {
      final presence = AppPresence();
      expect(presence.resumed, isTrue);
      for (final state in <AppLifecycleState>[
        AppLifecycleState.inactive,
        AppLifecycleState.paused,
        AppLifecycleState.hidden,
        AppLifecycleState.detached,
      ]) {
        presence.update(state);
        expect(presence.resumed, isFalse, reason: '$state');
      }
      presence.update(AppLifecycleState.resumed);
      expect(presence.resumed, isTrue);
      expect(presenceOf(resumed: false).resumed, isFalse);
      expect(presenceOf(resumed: true).resumed, isTrue);
    });

    testWidgets('the shell feeds every lifecycle state into the presence flag', (tester) async {
      final harness = await AppHarness.pump(tester);
      expect(harness.presence.resumed, isTrue);

      // The OS walks the lifecycle machine: resumed -> inactive -> hidden ->
      // paused, and back. Only `resumed` is in front.
      for (final state in <AppLifecycleState>[
        AppLifecycleState.inactive,
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.hidden,
        AppLifecycleState.inactive,
      ]) {
        tester.binding.handleAppLifecycleStateChanged(state);
        await pumpFrames(tester);
        expect(harness.presence.resumed, isFalse, reason: '$state');
      }

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await pumpFrames(tester);
      expect(harness.presence.resumed, isTrue);
    });

    test('DevicePushSubscriptionStore keeps the id and rationale flag under their keys', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final store = DevicePushSubscriptionStore();

      expect(await store.loadId(), isNull);
      expect(await store.loadRationaleShown(), isFalse);

      await store.saveId('subscription-1');
      await store.saveRationaleShown();

      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('cortex.push_subscription_id'), 'subscription-1');
      expect(prefs.getBool('cortex.notifications_rationale_shown'), isTrue);
      expect(DevicePushSubscriptionStore.subscriptionIdKey, 'cortex.push_subscription_id');
      expect(DevicePushSubscriptionStore.rationaleShownKey, 'cortex.notifications_rationale_shown');

      final reopened = DevicePushSubscriptionStore(preferences: prefs);
      expect(await reopened.loadId(), 'subscription-1');
      expect(await reopened.loadRationaleShown(), isTrue);

      await reopened.clearId();
      expect(await reopened.loadId(), isNull);
    });

    test('the notification tap payload round-trips a session or a goal', () {
      expect(encodeTargetPayload(const SessionTarget('session-1')), 'session:session-1');
      expect(encodeTargetPayload(const GoalTarget('goal-1')), 'goal:goal-1');
      expect((decodeTargetPayload('session:session-1')! as SessionTarget).sessionId, 'session-1');
      expect((decodeTargetPayload('goal:goal-1')! as GoalTarget).goalId, 'goal-1');
      expect(decodeTargetPayload('session:'), isNull);
      expect(decodeTargetPayload('mystery:1'), isNull);
      expect(decodeTargetPayload(null), isNull);
    });
  });

  group('local notifications — turns', () {
    test('a backgrounded turn entering complete raises exactly one notification', () async {
      final h = StateHarness();
      await h.chat.send('summarise my open TODOs');
      await pumpEventQueue();
      h.api.emit(const TextDeltaEvent('Done.'));
      await pumpEventQueue();
      h.api.emit(
        const TurnDoneEvent(
          finalMessage: '3 open, 1 waiting on the build.\nSecond line',
          toolCalls: <String>[],
          iterations: 2,
        ),
      );
      await pumpEventQueue();

      expect(h.gateway.shown, hasLength(1));
      final shown = h.gateway.shown.single;
      expect(shown.key, 'turn:session-1:0');
      expect(shown.title, 'Turn finished');
      expect(shown.body, '3 open, 1 waiting on the build.');
      expect(shown.target, isA<SessionTarget>());
      expect((shown.target as SessionTarget).sessionId, 'session-1');
    });

    test('a backgrounded turn failing raises one notification with the error', () async {
      final h = StateHarness();
      await h.chat.send('do the thing');
      await pumpEventQueue();
      h.api.emit(const TurnErrorEvent(error: 'iteration cap reached', code: 'max_iterations'));
      await pumpEventQueue();

      expect(h.gateway.shown, hasLength(1));
      expect(h.gateway.shown.single.key, 'turn:session-1:0');
      expect(h.gateway.shown.single.title, 'Turn failed');
      expect(h.gateway.shown.single.body, 'iteration cap reached');
    });

    test('a backgrounded consent halt raises one notification with the question', () async {
      final h = StateHarness();
      await h.chat.send('push the branch');
      await pumpEventQueue();
      h.api.emit(
        const ConsentRequestedEvent(
          toolName: 'shell',
          toolCallId: 'call-9',
          question: 'Run git push?',
          options: <String>['approve', 'approve for this session', 'deny'],
        ),
      );
      await pumpEventQueue();
      // The done frame after the halt must not post a second notification.
      h.api.emit(
        const TurnDoneEvent(finalMessage: 'Run git push?', toolCalls: <String>[], iterations: 1),
      );
      await pumpEventQueue();

      expect(h.gateway.shown, hasLength(1));
      final shown = h.gateway.shown.single;
      expect(shown.key, 'consent:session-1:call-9');
      expect(shown.title, 'Consent needed');
      expect(shown.body, 'Run git push?');
      // Navigation only: no approve/deny labels leak into the notification.
      expect(shown.body, isNot(contains('approve')));
    });

    test('a backgrounded ask_user halt keeps the turn key', () async {
      final h = StateHarness();
      await h.chat.send('which branch?');
      await pumpEventQueue();
      h.api.emit(
        const AskUserEvent(question: 'Which branch?', options: <String>['main', 'feat']),
      );
      await pumpEventQueue();

      expect(h.gateway.shown, hasLength(1));
      final shown = h.gateway.shown.single;
      expect(shown.key, 'turn:session-1:0');
      expect(shown.body, 'Which branch?');
    });

    test('resumed suppresses local notifications: the screen is the notification', () async {
      final h = StateHarness(presence: presenceOf(resumed: true));
      expect(h.presence.resumed, isTrue);

      await h.chat.send('hello');
      await pumpEventQueue();
      h.api.emit(const TextDeltaEvent('Hi.'));
      await pumpEventQueue();
      h.api.emit(
        const TurnDoneEvent(finalMessage: 'Hi.', toolCalls: <String>[], iterations: 1),
      );
      await pumpEventQueue();
      h.center.onGoalTerminal(_completedGoal);

      expect(h.gateway.shown, isEmpty);
    });

    test('onTurnEnded composes a sensible default body for every status', () {
      final h = StateHarness();
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 3,
        status: TurnStatus.complete,
      );
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 4,
        status: TurnStatus.failed,
      );
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 5,
        status: TurnStatus.awaitingAnswer,
      );
      // Not a terminal/halting status: nothing.
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 6,
        status: TurnStatus.incomplete,
      );
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 7,
        status: TurnStatus.disconnected,
      );

      expect(h.gateway.shown, hasLength(3));
      expect(h.gateway.shown[0].key, 'turn:session-1:3');
      expect(h.gateway.shown[0].title, 'Turn finished');
      expect(h.gateway.shown[0].body, 'The turn ended.');
      expect(h.gateway.shown[1].key, 'turn:session-1:4');
      expect(h.gateway.shown[1].title, 'Turn failed');
      expect(h.gateway.shown[1].body, 'The turn failed.');
      expect(h.gateway.shown[2].key, 'turn:session-1:5');
      expect(h.gateway.shown[2].title, 'Consent needed');
      expect(h.gateway.shown[2].body, 'A tool call is waiting for your approval.');
    });
  });

  group('local notifications — goals', () {
    testWidgets('a polled goal reaching terminal raises one notification only while backgrounded',
        (tester) async {
      final api = FakeCortexApi(goals: <Goal>[_runningGoal]);
      final harness = await AppHarness.pump(tester, api: api);
      harness.presence.update(AppLifecycleState.paused);

      await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Goals')));
      await pumpFrames(tester, frames: 6);
      await tester.tap(find.text('Tidy the notes'));
      await pumpFrames(tester, frames: 8);
      expect(find.byType(GoalDetailScreen), findsOneWidget);

      api.goals = <Goal>[_completedGoal];
      await tester.pump(const Duration(seconds: 2));
      await pumpFrames(tester, frames: 8);

      expect(harness.gateway.shown, hasLength(1));
      final shown = harness.gateway.shown.single;
      expect(shown.key, 'goal:goal-1:completed');
      expect(shown.title, 'Goal completed');
      expect(shown.body, 'Tidy the notes');
      expect(shown.target, isA<GoalTarget>());
      expect((shown.target as GoalTarget).goalId, 'goal-1');
    });

    test('the terminal notification fires only on the non-terminal -> terminal transition', () async {
      final api = FakeCortexApi(goals: <Goal>[_runningGoal]);
      final h = StateHarness(api: api);
      await h.goals.open('goal-1');
      await pumpEventQueue();
      expect(h.gateway.shown, isEmpty);

      api.goals = <Goal>[_completedGoal];
      await h.goals.refresh('goal-1');
      await pumpEventQueue();
      expect(h.gateway.shown, hasLength(1));
      expect(h.gateway.shown.single.key, 'goal:goal-1:completed');

      // A refresh of the already-terminal goal must not notify again.
      await h.goals.refresh('goal-1');
      await pumpEventQueue();
      expect(h.gateway.shown, hasLength(1));
    });

    test('reopening an already-terminal goal never notifies, even when backgrounded', () async {
      final api = FakeCortexApi(goals: <Goal>[_completedGoal]);
      final h = StateHarness(api: api);
      await h.goals.open('goal-1');
      await pumpEventQueue();
      await h.goals.refresh('goal-1');
      await pumpEventQueue();
      expect(h.gateway.shown, isEmpty);
    });

    test('a goal polled to terminal while resumed does not notify', () async {
      final api = FakeCortexApi(goals: <Goal>[_runningGoal]);
      final h = StateHarness(api: api, presence: presenceOf(resumed: true));
      await h.goals.open('goal-1');
      await pumpEventQueue();
      api.goals = <Goal>[_completedGoal];
      await h.goals.refresh('goal-1');
      await pumpEventQueue();
      expect(h.gateway.shown, isEmpty);
    });

    test('onGoalTerminal composes the failed body and skips non-terminal goals', () {
      final h = StateHarness();
      h.center.onGoalTerminal(
        const Goal(
          id: 'goal-2',
          description: 'Run the nightly backup',
          status: 'failed',
          priority: 'normal',
          error: 'Max iterations exceeded',
        ),
      );
      h.center.onGoalTerminal(_runningGoal);

      expect(h.gateway.shown, hasLength(1));
      expect(h.gateway.shown.single.key, 'goal:goal-2:failed');
      expect(h.gateway.shown.single.title, 'Goal failed');
      expect(h.gateway.shown.single.body, 'Run the nightly backup — Max iterations exceeded');
    });
  });

  group('the one show path', () {
    test('the same key twice shows one notification', () {
      final h = StateHarness();
      h.center.onGoalTerminal(_completedGoal);
      h.center.onGoalTerminal(_completedGoal);

      expect(h.gateway.shown, hasLength(1));
      expect(h.gateway.shownNotificationIds, <int>[notificationIdFor('goal:goal-1:completed')]);
    });

    test('push and local for the same key produce one notification', () {
      final h = StateHarness();
      h.center.onGoalTerminal(_completedGoal);
      h.center.onPushMessage(_goalPayload(goalId: 'goal-1', status: 'completed'));
      h.center.onConsentHalted(
        sessionId: 'session-1',
        toolCallId: 'call-9',
        question: 'Approve shell to run rm -rf build/cache?',
      );
      h.center.onPushMessage(_consentPayload());
      h.center.onTurnEnded(
        sessionId: 'session-1',
        turnOrdinal: 0,
        status: TurnStatus.awaitingAnswer,
      );

      expect(h.gateway.keys, <String>[
        'goal:goal-1:completed',
        'consent:session-1:call-9',
        'turn:session-1:0',
      ]);
      expect(h.gateway.shown, hasLength(3));
    });

    test('a push delivered through the registrar seam reaches the one show path', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      await h.center.registerDevice();
      await pumpEventQueue();

      registrar.deliver(_goalPayload(goalId: 'goal-9'));
      await pumpEventQueue();
      expect(h.gateway.keys, <String>['goal:goal-9:completed']);
      expect(h.gateway.shown, hasLength(1));

      // The same key delivered again replaces in place: still one notification.
      registrar.deliver(_goalPayload(goalId: 'goal-9'));
      await pumpEventQueue();
      expect(h.gateway.shown, hasLength(1));

      // A push while the app is resumed is suppressed.
      h.presence.update(AppLifecycleState.resumed);
      registrar.deliver(_consentPayload(sessionId: 'session-1', toolCallId: 'call-9'));
      await pumpEventQueue();
      expect(h.gateway.shown, hasLength(1));
    });

    test('a push message is rendered from facts, never from server text', () {
      final h = StateHarness();
      h.center.onPushMessage(
        _goalPayload(
          goalId: 'goal-7',
          status: 'failed',
          description: 'Run the nightly backup',
          error: 'Max iterations exceeded',
        ),
      );
      h.center.onPushMessage(_consentPayload(sessionId: 'session-3', toolCallId: 'call-4'));

      expect(h.gateway.shown, hasLength(2));
      final goal = h.gateway.shown[0];
      expect(goal.key, 'goal:goal-7:failed');
      expect(goal.title, 'Goal failed');
      expect(goal.body, 'Run the nightly backup — Max iterations exceeded');
      expect((goal.target as GoalTarget).goalId, 'goal-7');

      final consent = h.gateway.shown[1];
      expect(consent.key, 'consent:session-3:call-4');
      expect(consent.title, 'Consent needed');
      expect(consent.body, 'Approve shell to run rm -rf build/cache?');
      expect((consent.target as SessionTarget).sessionId, 'session-3');
    });

    test('unknown or malformed push payloads are ignored', () {
      final h = StateHarness();
      h.center.onPushMessage('{"kind": "goal_progress", "goal_id": "g1"}');
      h.center.onPushMessage('not json');
      h.center.onPushMessage('{"kind": "goal_terminal", "status": "completed"}');
      h.center.onPushMessage('{"kind": "consent_pending", "session_id": "s1"}');
      expect(h.gateway.shown, isEmpty);
    });

    test('a push message is suppressed while the app is resumed', () {
      final h = StateHarness(presence: presenceOf(resumed: true));
      h.center.onPushMessage(_goalPayload());
      expect(h.gateway.shown, isEmpty);
    });
  });

  group('device registration', () {
    test('the endpoint is registered and its id stored; failures degrade to unregistered', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);

      await h.center.registerDevice();
      await pumpEventQueue();

      expect(registrar.startCalls, 1);
      expect(h.api.registeredEndpoints, <String>['https://ntfy.example/topic-a']);
      expect(h.centerState.registered, isTrue);
      expect(h.centerState.subscriptionId, isNotNull);
      expect(h.store.id, h.centerState.subscriptionId);

      // A second registerDevice for the same endpoint is a no-op.
      await h.center.registerDevice();
      await pumpEventQueue();
      expect(h.api.registeredEndpoints, hasLength(1));
    });

    test('a failed registration never throws and records not registered', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      h.api.registerSubscriptionError = const CortexApiException(message: 'server down');

      await h.center.registerDevice();
      await pumpEventQueue();

      expect(h.centerState.registered, isFalse);
      expect(h.centerState.subscriptionId, isNull);
      expect(h.store.id, isNull);
    });

    test('no distributor and no endpoint leaves the device unregistered, then a late endpoint registers',
        () async {
      final registrar = FakePushEndpointRegistrar();
      final h = StateHarness(registrar: registrar);

      await h.center.registerDevice();
      await pumpEventQueue();
      expect(h.api.registeredEndpoints, isEmpty);
      expect(h.centerState.registered, isFalse);

      // The distributor answers later; the endpoints subscription registers it.
      registrar.rotate('https://ntfy.example/late-topic');
      await pumpEventQueue();
      expect(h.api.registeredEndpoints, <String>['https://ntfy.example/late-topic']);
      expect(h.centerState.registered, isTrue);
      expect(h.store.id, isNotNull);
    });

    test('a rotated endpoint re-registers and replaces the stored id', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      await h.center.registerDevice();
      await pumpEventQueue();
      final firstId = h.store.id!;

      registrar.rotate('https://ntfy.example/topic-b');
      await pumpEventQueue();

      expect(h.api.registeredEndpoints, <String>[
        'https://ntfy.example/topic-a',
        'https://ntfy.example/topic-b',
      ]);
      expect(h.api.removedSubscriptionIds, <String>[firstId]);
      expect(h.api.subscriptionsByEndpoint.keys, <String>['https://ntfy.example/topic-b']);
      expect(h.store.id, isNot(firstId));
      expect(h.centerState.subscriptionId, h.store.id);
      expect(h.centerState.registered, isTrue);
    });

    test('a failed removal of the old endpoint still registers and stores the new id', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      await h.center.registerDevice();
      await pumpEventQueue();
      final firstId = h.store.id!;
      h.api.removeSubscriptionError = const CortexApiException(message: 'server down');

      registrar.rotate('https://ntfy.example/topic-b');
      await pumpEventQueue();

      expect(h.api.removedSubscriptionIds, <String>[firstId]);
      expect(h.api.registeredEndpoints, <String>[
        'https://ntfy.example/topic-a',
        'https://ntfy.example/topic-b',
      ]);
      expect(h.store.id, isNot(firstId));
      expect(h.centerState.subscriptionId, h.store.id);
      expect(h.centerState.registered, isTrue);
    });

    test('unregister removes the stored subscription, clears it and stops the registrar', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      await h.center.registerDevice();
      await pumpEventQueue();
      final id = h.store.id!;

      await h.center.unregisterDevice();

      expect(h.api.removedSubscriptionIds, <String>[id]);
      expect(h.store.id, isNull);
      expect(registrar.stopCalls, 1);
      expect(h.centerState.registered, isFalse);
      expect(h.centerState.subscriptionId, isNull);
    });

    test('a failed removal still clears the store and never throws', () async {
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final h = StateHarness(registrar: registrar);
      await h.center.registerDevice();
      await pumpEventQueue();
      final id = h.store.id!;
      h.api.removeSubscriptionError = const CortexApiException(message: 'server down');

      await h.center.unregisterDevice();

      expect(h.api.removedSubscriptionIds, <String>[id]);
      expect(h.store.id, isNull);
      expect(h.centerState.registered, isFalse);
      expect(registrar.stopCalls, 1);
    });
  });

  group('permission and the rationale', () {
    testWidgets('the rationale is never shown while unpaired', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: false);
      await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
      );
      await pumpTransition(tester);

      expect(find.byType(PairingScreen), findsOneWidget);
      expect(find.text('Get told when Cortex needs you'), findsNothing);
      expect(store.rationaleShown, isFalse);
    });

    testWidgets('after pairing the rationale explains notifications and Not now is remembered',
        (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: false);
      final harness = await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
      );
      // Start unpaired, pair through the screen.
      expect(find.byType(PairingScreen), findsOneWidget);
      expect(find.text('Get told when Cortex needs you'), findsNothing);

      await harness.pairThroughScreen(tester);

      expect(find.text('Get told when Cortex needs you'), findsOneWidget);
      expect(find.text('When a goal you started finishes or fails.'), findsOneWidget);
      expect(find.text('When a host call is waiting for your consent.'), findsOneWidget);
      expect(find.text('When a turn ends while you are in another app.'), findsOneWidget);
      expect(find.text('Turn on notifications'), findsOneWidget);
      expect(find.text('Not now'), findsOneWidget);

      await tester.tap(find.text('Not now'));
      await pumpTransition(tester);

      expect(find.text('Get told when Cortex needs you'), findsNothing);
      expect(store.rationaleShown, isTrue);
      expect(harness.gateway.requestCalls, 0);
    });

    testWidgets('Not now saves the answer and the rationale never shows again', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: false);
      final harness = await AppHarness.pump(tester, store: store);
      await pumpTransition(tester);
      expect(find.text('Get told when Cortex needs you'), findsOneWidget);

      await tester.tap(find.text('Not now'));
      await pumpTransition(tester);
      expect(store.rationaleShown, isTrue);

      // A fresh launch with the same store: the sheet stays away.
      await AppHarness.pump(tester, store: store);
      await pumpTransition(tester);
      expect(find.text('Get told when Cortex needs you'), findsNothing);
      expect(harness.store.rationaleShown, isTrue);
    });

    testWidgets('Turn on notifications asks the OS for permission and saves the answer',
        (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: false);
      final gateway = FakeNotificationGateway(permissionState: NotificationPermissionState.notRequested)
        ..requestedPermission = NotificationPermissionState.granted;
      await AppHarness.pump(tester, store: store, gateway: gateway);
      await pumpTransition(tester);

      await tester.tap(find.text('Turn on notifications'));
      await pumpTransition(tester);

      expect(gateway.requestCalls, 1);
      expect(store.rationaleShown, isTrue);
      expect(find.text('Get told when Cortex needs you'), findsNothing);
    });

    testWidgets('denied permission shows in Status and the app still works', (tester) async {
      final gateway = FakeNotificationGateway(permissionState: NotificationPermissionState.denied);
      final api = FakeCortexApi();
      final harness = await AppHarness.pump(tester, gateway: gateway, api: api);

      await harness.openStatus(tester);

      expect(find.text('Notifications off'), findsOneWidget);
      expect(
        find.text('Android blocked them for Cortex. Goals and consent requests will not alert you.'),
        findsOneWidget,
      );
      expect(find.text('Open system settings'), findsOneWidget);
      expect(find.text('Notifications on'), findsNothing);

      await tester.tap(find.text('Open system settings'));
      await pumpFrames(tester);
      expect(gateway.openSettingsCalls, 1);

      // The app still works: chat is usable.
      await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Chat')));
      await pumpFrames(tester, frames: 6);
      expect(find.byType(ChatScreen), findsOneWidget);
      await tester.enterText(find.byType(TextField), 'still works');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 6);
      expect(api.sentMessages, <String>['still works']);
    });
  });

  group('Status — notifications section', () {
    testWidgets('shows the permission state, the push subscription and the footer truth',
        (tester) async {
      final store = MemoryPushSubscriptionStore(id: 'subscription-0', rationaleShown: true);
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic');
      final harness = await AppHarness.pump(tester, store: store, registrar: registrar);

      await harness.openStatus(tester);

      expect(find.text('Notifications on'), findsOneWidget);
      expect(find.text('Goals ending and consent requests alert you.'), findsOneWidget);
      expect(find.text('Push subscription'), findsOneWidget);
      expect(find.text('Registered · this device'), findsOneWidget);

      // The footer sits below the fold: scroll to it and read the corrected copy.
      await tester.scrollUntilVisible(
        find.textContaining('no background polling'),
        200,
        scrollable: find
            .descendant(of: find.byType(RefreshIndicator), matching: find.byType(Scrollable))
            .first,
      );
      expect(find.textContaining('no background polling'), findsOneWidget);
      expect(find.textContaining('push is inbound'), findsOneWidget);
      expect(find.textContaining('the app polls nothing'), findsWidgets);
    });

    testWidgets('shows not registered when there is no subscription', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: true);
      final gateway = FakeNotificationGateway(permissionState: NotificationPermissionState.notRequested)
        ..requestedPermission = NotificationPermissionState.granted;
      final harness = await AppHarness.pump(tester, store: store, gateway: gateway);

      await harness.openStatus(tester);

      expect(find.text('Notifications off'), findsOneWidget);
      expect(find.text('Turn on notifications'), findsOneWidget);
      expect(find.text('Push subscription'), findsOneWidget);
      expect(find.text('Not registered'), findsOneWidget);

      await tester.tap(find.text('Turn on notifications'));
      await pumpFrames(tester, frames: 6);
      expect(gateway.requestCalls, 1);
      expect(find.text('Notifications on'), findsOneWidget);
    });
  });

  group('pairing and unpairing the device subscription', () {
    testWidgets('pairing registers this device endpoint and stores the returned id', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: true);
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/device-topic');
      final harness = await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
        registrar: registrar,
      );

      await harness.pairThroughScreen(tester);

      expect(find.byType(HomeShell), findsOneWidget);
      expect(harness.api.registeredEndpoints, <String>['https://ntfy.example/device-topic']);
      final subscription = harness.api.subscriptionsByEndpoint['https://ntfy.example/device-topic']!;
      expect(store.id, subscription.id);
    });

    testWidgets('a rotated endpoint re-registers and keeps one row per endpoint', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: true);
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final harness = await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
        registrar: registrar,
      );
      await harness.pairThroughScreen(tester);
      final firstId = store.id!;

      registrar.rotate('https://ntfy.example/topic-b');
      await pumpFrames(tester, frames: 10);

      expect(harness.api.subscriptionsByEndpoint.keys, <String>[
        'https://ntfy.example/topic-b',
      ]);
      expect(harness.api.removedSubscriptionIds, <String>[firstId]);
      expect(store.id, isNot(firstId));
      expect(store.id, harness.api.subscriptionsByEndpoint['https://ntfy.example/topic-b']!.id);
    });

    testWidgets('Unpair removes the subscription and clears the stored id', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: true);
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final harness = await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
        registrar: registrar,
      );
      await harness.pairThroughScreen(tester);
      final id = store.id!;

      await harness.openStatus(tester);
      await tester.tap(find.widgetWithText(OutlinedButton, 'Unpair'));
      await pumpFrames(tester, frames: 6);
      await tester.tap(find.widgetWithText(FilledButton, 'Unpair'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 12);

      expect(harness.api.removedSubscriptionIds, <String>[id]);
      expect(store.id, isNull);
      expect(harness.pairingStore.pairing, isNull);
      expect(find.byType(PairingScreen), findsOneWidget);
    });

    testWidgets('a failed removal never blocks unpair', (tester) async {
      final store = MemoryPushSubscriptionStore(rationaleShown: true);
      final registrar = FakePushEndpointRegistrar(endpoint: 'https://ntfy.example/topic-a');
      final harness = await AppHarness.pump(
        tester,
        pairing: null,
        pairingStore: MemoryPairingStore(),
        store: store,
        registrar: registrar,
      );
      await harness.pairThroughScreen(tester);
      final id = store.id!;
      harness.api.removeSubscriptionError = const CortexApiException(message: 'server down');

      await harness.openStatus(tester);
      await tester.tap(find.widgetWithText(OutlinedButton, 'Unpair'));
      await pumpFrames(tester, frames: 6);
      await tester.tap(find.widgetWithText(FilledButton, 'Unpair'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 12);

      expect(harness.api.removedSubscriptionIds, <String>[id]);
      expect(store.id, isNull);
      expect(harness.pairingStore.pairing, isNull);
      expect(find.byType(PairingScreen), findsOneWidget);
    });
  });

  group('tap navigation', () {
    testWidgets('a goal notification tap opens GoalDetailScreen by id, every time', (tester) async {
      final api = FakeCortexApi(
        goals: <Goal>[
          const Goal(
            id: 'goal-1',
            description: 'Find TODOs in the repo',
            status: 'completed',
            priority: 'normal',
            resultMessage: 'All tidy',
          ),
        ],
      );
      final harness = await AppHarness.pump(tester, api: api);

      harness.gateway.tap(const GoalTarget('goal-1'));
      await pumpTransition(tester);

      expect(find.byType(GoalDetailScreen), findsOneWidget);
      expect(find.text('Find TODOs in the repo'), findsOneWidget);

      // Back, then tap again: the pending goal was consumed and cleared.
      tester.state<NavigatorState>(find.byType(Navigator).first).pop();
      await pumpTransition(tester);
      expect(find.byType(GoalDetailScreen), findsNothing);

      harness.gateway.tap(const GoalTarget('goal-1'));
      await pumpTransition(tester);
      expect(find.byType(GoalDetailScreen), findsOneWidget);
    });

    testWidgets('a cold-start launch target opens the goal detail once', (tester) async {
      final api = FakeCortexApi(
        goals: <Goal>[
          const Goal(
            id: 'goal-1',
            description: 'Find TODOs in the repo',
            status: 'completed',
            priority: 'normal',
          ),
        ],
      );
      final gateway = FakeNotificationGateway()..launchTargetValue = const GoalTarget('goal-1');
      await AppHarness.pump(tester, api: api, gateway: gateway);
      await pumpTransition(tester);

      expect(gateway.launchTargetCalls, 1);
      expect(find.byType(GoalDetailScreen), findsOneWidget);
    });

    testWidgets(
        'a consent tap opens Chat, shows the loading card then the frozen card, and sends the label verbatim',
        (tester) async {
      final api = FakeCortexApi(
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'Tidy the temp files in my project'),
          ChatMessage(
            id: 'm2',
            role: 'assistant',
            content: 'Approve shell to run rm -rf build/cache?',
          ),
        ],
      );
      final gate = Completer<PendingConsent?>();
      api.pendingConsentGate = gate;
      const serverOptions = <String>['deny', 'approve', 'approve for this session'];
      api.pendingConsentResponse = const PendingConsent(
        sessionId: 'session-1',
        toolName: 'shell',
        toolCallId: 'call-9',
        question: 'Approve shell to run rm -rf build/cache?',
        options: serverOptions,
      );
      final harness = await AppHarness.pump(tester, api: api);

      // Start elsewhere: the tap must bring Chat to the front.
      await harness.openStatus(tester);
      harness.gateway.tap(const SessionTarget('session-1'));
      await pumpFrames(tester, frames: 10);

      expect(
        tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
        0,
      );
      expect(api.pendingConsentCalls, 1);

      // While the read is in flight: the loading card, never a guessed card.
      expect(find.text('Checking for a pending consent…'), findsOneWidget);
      expect(find.byType(ConsentCardView), findsNothing);

      gate.complete(api.pendingConsentResponse);
      await pumpFrames(tester, frames: 10);

      expect(find.text('Checking for a pending consent…'), findsNothing);
      expect(find.byType(ConsentCardView), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(ConsentCardView),
          matching: find.text('Approve shell to run rm -rf build/cache?'),
        ),
        findsOneWidget,
      );
      expect(find.text('Pending call: shell'), findsOneWidget);
      final labels = tester
          .widgetList<CortexChip>(
            find.descendant(of: find.byType(ConsentCardView), matching: find.byType(CortexChip)),
          )
          .map((chip) => chip.label)
          .toList(growable: false);
      expect(labels, serverOptions);

      await tester.tap(find.text('approve for this session'));
      await pumpFrames(tester, frames: 8);

      expect(api.sentMessages, <String>['approve for this session']);
      expect(api.sentSessions, <String>['session-1']);
      expect(find.text('Answer sent: approve for this session'), findsOneWidget);
    });

    testWidgets('a 404 pending-consent read leaves the stored question as text and no card',
        (tester) async {
      final api = FakeCortexApi(
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'Tidy the temp files in my project'),
          ChatMessage(
            id: 'm2',
            role: 'assistant',
            content: 'Approve shell to run rm -rf build/cache?',
          ),
        ],
      );
      final harness = await AppHarness.pump(tester, api: api);

      harness.gateway.tap(const SessionTarget('session-1'));
      await pumpFrames(tester, frames: 10);

      expect(api.pendingConsentCalls, 1);
      expect(find.text('Checking for a pending consent…'), findsNothing);
      expect(find.byType(ConsentCardView), findsNothing);
      expect(hasRichText(tester, 'Approve shell to run rm -rf build/cache?'), isTrue);

      // The composer is active: the session stays usable.
      await tester.enterText(find.byType(TextField), 'never mind');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 6);
      expect(api.sentMessages, <String>['never mind']);
    });

    testWidgets('a failed pending-consent read leaves no card and the composer active',
        (tester) async {
      final api = FakeCortexApi(
        storedMessages: const <ChatMessage>[
          ChatMessage(id: 'm1', role: 'user', content: 'Tidy the temp files in my project'),
          ChatMessage(
            id: 'm2',
            role: 'assistant',
            content: 'Approve shell to run rm -rf build/cache?',
          ),
        ],
      );
      api.pendingConsentError = const CortexApiException(message: 'boom', statusCode: 500);
      final harness = await AppHarness.pump(tester, api: api);

      harness.gateway.tap(const SessionTarget('session-1'));
      await pumpFrames(tester, frames: 10);

      expect(find.text('Checking for a pending consent…'), findsNothing);
      expect(find.byType(ConsentCardView), findsNothing);
      expect(hasRichText(tester, 'Approve shell to run rm -rf build/cache?'), isTrue);

      await tester.enterText(find.byType(TextField), 'try again');
      await tester.pump();
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 6);
      expect(api.sentMessages, <String>['try again']);
    });
  });
}
