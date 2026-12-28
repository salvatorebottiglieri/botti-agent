/// Launcher shortcuts route to tabs: cold, warm and across the first pairing.
///
/// The launch source is a fake: these tests never construct a real channel.
library;

import 'dart:async';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/platform/launch_source.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/platform/widget_bridge.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/launch_controller.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/tabs.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/home_shell.dart';
import 'package:cortex_mobile/src/ui/pairing_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

/// A launch source the test drives: a cold initial tab and warm `openTab`.
class FakeLaunchSource implements LaunchSource {
  FakeLaunchSource({String? initial}) : _initial = initial;

  String? _initial;

  /// How many times the app asked for the cold-start tab.
  int initialCalls = 0;

  void Function(String tabId)? _handler;

  /// Whether the controller currently holds the listener.
  bool get hasHandler => _handler != null;

  /// Queue the tab the next `initialTab` call answers with.
  void queueInitialTab(String? tabId) => _initial = tabId;

  @override
  Future<String?> initialTab() async {
    initialCalls++;
    final value = _initial;
    _initial = null;
    return value;
  }

  @override
  void setTabHandler(void Function(String tabId)? handler) => _handler = handler;

  /// Deliver a warm `openTab` the way `MainActivity.onNewIntent` does.
  void emitOpenTab(String tabId) => _handler?.call(tabId);
}

/// A widget bridge the test drives: every push the publisher makes.
class FakeWidgetBridge implements WidgetBridge {
  final List<String> calls = <String>[];
  final List<String?> pairings = <String?>[];
  final List<MascotState> mascots = <MascotState>[];
  final List<WidgetHealth> healths = <WidgetHealth>[];

  @override
  Future<void> setPairing(String? baseUrl) async {
    calls.add('setPairing');
    pairings.add(baseUrl);
  }

  @override
  Future<void> setMascotState(MascotState state) async {
    calls.add('setMascotState');
    mascots.add(state);
  }

  @override
  Future<void> setHealth(WidgetHealth health) async {
    calls.add('setHealth');
    healths.add(health);
  }
}

/// An API whose health answer can be held open or failed on demand.
class _GatedHealthApi extends FakeCortexApi {
  Completer<Health>? pending;
  Object? failure;

  @override
  Future<Health> health() async {
    final error = failure;
    if (error != null) throw error;
    final gate = pending;
    if (gate != null) {
      pending = null;
      return gate.future;
    }
    return super.health();
  }
}

/// The app under test, with its container and fakes in hand.
class _App {
  _App({
    required this.tester,
    required this.container,
    required this.launch,
    required this.api,
    required this.store,
    required this.bridge,
  });

  final WidgetTester tester;
  final ProviderContainer container;
  final FakeLaunchSource launch;
  final FakeCortexApi api;
  final MemoryPairingStore store;
  final FakeWidgetBridge bridge;

  static Future<_App> pump(
    WidgetTester tester, {
    String? initialTab,
    Pairing? pairing,
    FakeCortexApi? api,
    MemoryPairingStore? store,
    FakeWidgetBridge? bridge,
  }) async {
    final launch = FakeLaunchSource(initial: initialTab);
    final pairingStore = store ?? MemoryPairingStore(pairing);
    final fakeApi = api ?? FakeCortexApi();
    final widgetBridge = bridge ?? FakeWidgetBridge();
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(pairingStore),
        cortexApiProvider.overrideWithValue(fakeApi),
        launchSourceProvider.overrideWithValue(launch),
        widgetBridgeProvider.overrideWithValue(widgetBridge),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushEndpointRegistrarProvider.overrideWithValue(FakePushEndpointRegistrar()),
        pushSubscriptionStoreProvider.overrideWithValue(MemoryPushSubscriptionStore()),
      ],
    );
    addTearDown(container.dispose);
    tester.view.physicalSize = const Size(420, 900);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: const CortexApp(),
      ),
    );
    await pumpFrames(tester, frames: 8);
    return _App(
      tester: tester,
      container: container,
      launch: launch,
      api: fakeApi,
      store: pairingStore,
      bridge: widgetBridge,
    );
  }

  HomeTab get tab => container.read(tabProvider);

  LaunchState get launchState => container.read(launchControllerProvider);

  int? get selectedNavIndex {
    final finder = find.byType(NavigationBar);
    if (finder.evaluate().isEmpty) return null;
    return tester.widget<NavigationBar>(finder).selectedIndex;
  }

  Future<void> openTab(String id) async {
    launch.emitOpenTab(id);
    await pumpFrames(tester, frames: 4);
  }

  Future<void> savePairing(Pairing pairing) async {
    await container.read(pairingProvider.notifier).save(pairing);
    await pumpFrames(tester, frames: 8);
  }
}

void main() {
  setUpAll(serveTestAssets);

  test('homeTabFromShortcutId maps only the three shortcut ids', () {
    expect(homeTabFromShortcutId('chat'), HomeTab.chat);
    expect(homeTabFromShortcutId('goals'), HomeTab.goals);
    expect(homeTabFromShortcutId('status'), HomeTab.status);
    expect(homeTabFromShortcutId('sessions'), isNull);
    expect(homeTabFromShortcutId('nope'), isNull);
    expect(homeTabFromShortcutId(''), isNull);
    expect(homeTabFromShortcutId(null), isNull);
  });

  testWidgets('launch_routes_every_shortcut_to_its_tab', (tester) async {
    for (final entry in <String, HomeTab>{
      'chat': HomeTab.chat,
      'goals': HomeTab.goals,
      'status': HomeTab.status,
    }.entries) {
      final api = FakeCortexApi();
      final app = await _App.pump(
        tester,
        pairing: _pairing,
        initialTab: entry.key,
        api: api,
      );

      expect(app.tab, entry.value, reason: 'cold shortcut ${entry.key}');
      expect(app.selectedNavIndex, entry.value.index, reason: 'shell shows ${entry.key}');
      expect(app.launch.initialCalls, 1, reason: 'initialTab is asked once');
      expect(api.createSessionCalls, 0, reason: 'a shortcut never creates a session');

      // Rebuilding the app must not re-consume the initial tab.
      await tester.pump(const Duration(milliseconds: 50));
      expect(app.tab, entry.value);
      expect(app.launch.initialCalls, 1);

      await tester.pumpWidget(const SizedBox.shrink());
    }
  });

  testWidgets('unknown_and_missing_ids_leave_the_tab_unchanged', (tester) async {
    // No shortcut at all: the default Chat tab.
    final missing = await _App.pump(tester, pairing: _pairing);
    expect(missing.tab, HomeTab.chat);
    expect(missing.launchState.pending, isNull);

    // Warm unknown/missing ids are ignored, and `sessions` is not a shortcut.
    await missing.openTab('bogus');
    expect(missing.tab, HomeTab.chat);
    await missing.openTab('sessions');
    expect(missing.tab, HomeTab.chat);
    await missing.openTab('');
    expect(missing.tab, HomeTab.chat);
    expect(missing.launchState.pending, isNull);
    await tester.pumpWidget(const SizedBox.shrink());

    // An unknown cold id is ignored; a later valid id still lands.
    final unknown = await _App.pump(
      tester,
      pairing: _pairing,
      initialTab: 'bogus',
    );
    expect(unknown.tab, HomeTab.chat);
    expect(unknown.launchState.pending, isNull);
    await unknown.openTab('goals');
    expect(unknown.tab, HomeTab.goals);
    await unknown.openTab('nope');
    expect(unknown.tab, HomeTab.goals);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('warm_open_tab_switches_tab_in_place', (tester) async {
    final app = await _App.pump(tester, pairing: _pairing);
    expect(app.tab, HomeTab.chat);
    expect(find.byType(HomeShell), findsOneWidget);

    await app.openTab('goals');
    expect(app.tab, HomeTab.goals);
    expect(app.selectedNavIndex, HomeTab.goals.index);

    await app.openTab('status');
    expect(app.tab, HomeTab.status);
    expect(app.selectedNavIndex, HomeTab.status.index);

    await app.openTab('chat');
    expect(app.tab, HomeTab.chat);
    expect(app.selectedNavIndex, HomeTab.chat.index);

    // The shell was never torn down or restarted, and initialTab was not re-read.
    expect(find.byType(HomeShell), findsOneWidget);
    expect(app.launch.initialCalls, 1);
  });

  testWidgets('unpaired_launch_waits_then_lands_on_requested_tab', (tester) async {
    final store = MemoryPairingStore();
    final app = await _App.pump(tester, store: store);
    expect(find.byType(PairingScreen), findsOneWidget);
    expect(app.tab, HomeTab.chat);

    await app.openTab('goals');
    expect(find.byType(PairingScreen), findsOneWidget, reason: 'pairing comes first');
    expect(app.tab, HomeTab.chat, reason: 'the shell is not shown yet');
    expect(app.launchState.pending, 'goals');

    await app.savePairing(_pairing);
    expect(find.byType(HomeShell), findsOneWidget);
    expect(app.tab, HomeTab.goals);
    expect(app.selectedNavIndex, HomeTab.goals.index);
    expect(app.launchState.pending, isNull);

    // Applied once: a later openTab switches normally, and saving the pairing
    // again does not re-apply the old pending tab.
    await app.openTab('chat');
    expect(app.tab, HomeTab.chat);
    await app.savePairing(
      const Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_other'),
    );
    expect(app.tab, HomeTab.chat);
    expect(app.launchState.pending, isNull);
  });

  testWidgets('unpaired_cold_shortcut_waits_then_lands_on_requested_tab', (tester) async {
    final app = await _App.pump(tester, initialTab: 'status');
    expect(find.byType(PairingScreen), findsOneWidget);
    expect(app.tab, HomeTab.chat);
    expect(app.launchState.pending, 'status');

    await app.savePairing(_pairing);
    expect(find.byType(HomeShell), findsOneWidget);
    expect(app.tab, HomeTab.status);
    expect(app.selectedNavIndex, HomeTab.status.index);
    expect(app.launchState.pending, isNull);
  });

  testWidgets('new_chat_never_creates_a_session_or_clears_the_conversation', (tester) async {
    final api = FakeCortexApi();
    final app = await _App.pump(
      tester,
      pairing: _pairing,
      initialTab: 'goals',
      api: api,
    );
    expect(app.tab, HomeTab.goals);
    expect(api.createSessionCalls, 0);

    // A streaming turn already in flight: one session was created by sending.
    await app.container.read(chatProvider.notifier).send('in progress');
    await pumpFrames(tester, frames: 3);
    final before = app.container.read(chatProvider);
    expect(before.turns, hasLength(1));
    expect(before.lastTurn!.streaming, isTrue);
    expect(api.streaming, isTrue);
    expect(api.createSessionCalls, 1);
    final sentBefore = List<String>.from(api.sentMessages);

    // New chat selects Chat only: no POST /sessions, no clear, no stream restart.
    await app.openTab('chat');
    expect(app.tab, HomeTab.chat);
    expect(app.selectedNavIndex, HomeTab.chat.index);

    final after = app.container.read(chatProvider);
    expect(identical(after, before), isTrue, reason: 'the conversation state is untouched');
    expect(after.turns, hasLength(1));
    expect(after.lastTurn!.streaming, isTrue);
    expect(api.createSessionCalls, 1, reason: 'New chat does not create a session');
    expect(api.sentMessages, sentBefore);
    expect(api.streaming, isTrue);
    expect(
      find.byWidgetPredicate(
        (widget) => widget is SelectableText && widget.data == 'in progress',
      ),
      findsOneWidget,
      reason: 'the conversation is still on screen',
    );
  });

  testWidgets('publisher_syncs_pairing_mascot_and_health', (tester) async {
    final api = FakeCortexApi();
    final app = await _App.pump(tester, pairing: _pairing, api: api);
    final bridge = app.bridge;

    // Startup publishes the current pairing, mascot and health.
    expect(bridge.pairings, isNotEmpty);
    expect(bridge.pairings.last, _pairing.baseUrl);
    expect(bridge.mascots, isNotEmpty);
    expect(bridge.mascots.first, MascotState.idle);
    expect(bridge.healths, hasLength(1));
    final startupHealth = bridge.healths.single;
    expect(startupHealth.status, WidgetHealthStatus.healthy);
    expect(startupHealth.version, '0.1.0');
    expect(
      startupHealth.at.difference(DateTime.now()).abs(),
      lessThan(const Duration(minutes: 1)),
    );

    // Mascot transitions follow presenceState(chatProvider).
    await app.container.read(chatProvider.notifier).send('hello');
    await pumpFrames(tester, frames: 4);
    expect(bridge.mascots.last, MascotState.thinking);

    api.emit(const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'));
    await pumpFrames(tester);
    expect(bridge.mascots.last, MascotState.acting);

    api.emit(const TurnErrorEvent(error: 'boom'));
    await pumpFrames(tester);
    expect(bridge.mascots.last, MascotState.error);
    expect(
      bridge.mascots,
      containsAllInOrder(<MascotState>[
        MascotState.idle,
        MascotState.thinking,
        MascotState.acting,
        MascotState.error,
      ]),
    );

    // A health refresh pushes the new answer and its version.
    api.healthResponse = const Health(
      status: 'unhealthy',
      components: <String, HealthComponent>{},
      version: '0.2.0',
    );
    await app.container.read(healthProvider.notifier).refresh();
    await pumpFrames(tester);
    expect(bridge.healths.last.status, WidgetHealthStatus.unhealthy);
    expect(bridge.healths.last.version, '0.2.0');

    // Saving a pairing pushes the new base URL.
    await app.savePairing(
      const Pairing(baseUrl: 'http://10.0.2.2:9000', token: 'ctx_other'),
    );
    expect(bridge.pairings.last, 'http://10.0.2.2:9000');

    // Nothing the bridge saw carries the pairing token.
    final recorded = <String>[
      for (final pairing in bridge.pairings) pairing ?? '',
      for (final health in bridge.healths) '${health.status.name} ${health.version ?? ''}',
    ];
    expect(recorded.any((value) => value.contains(_pairing.token)), isFalse);
    expect(recorded.any((value) => value.toLowerCase().contains('token')), isFalse);
    expect(recorded.any((value) => value.contains('Authorization')), isFalse);
  });

  testWidgets('unpair_clears_widget_server_state_without_token', (tester) async {
    final app = await _App.pump(tester, pairing: _pairing);
    final bridge = app.bridge;
    expect(bridge.pairings.last, _pairing.baseUrl);
    expect(bridge.healths, hasLength(1));
    final healthCount = bridge.healths.length;

    await app.container.read(pairingProvider.notifier).unpair();
    await pumpFrames(tester, frames: 4);

    expect(app.store.pairing, isNull);
    expect(bridge.pairings.length, greaterThanOrEqualTo(2));
    expect(bridge.pairings.last, isNull, reason: 'unpair pushes a null base URL');
    expect(
      bridge.healths.length,
      healthCount,
      reason: 'unpair adds no health record after clearing',
    );

    final recorded = <String>[
      for (final pairing in bridge.pairings) pairing ?? '',
      for (final health in bridge.healths) '${health.status.name} ${health.version ?? ''}',
    ];
    expect(recorded.any((value) => value.contains(_pairing.token)), isFalse);
    expect(recorded.any((value) => value.toLowerCase().contains('token')), isFalse);
    expect(recorded.any((value) => value.contains('Authorization')), isFalse);
  });

  testWidgets('publisher_keeps_previous_health_while_loading_and_reports_offline_on_error',
      (tester) async {
    final api = _GatedHealthApi();
    final app = await _App.pump(tester, pairing: _pairing, api: api);
    final bridge = app.bridge;

    expect(bridge.healths, hasLength(1));
    expect(bridge.healths.single.status, WidgetHealthStatus.healthy);

    final gate = Completer<Health>();
    api.pending = gate;
    final refresh = app.container.read(healthProvider.notifier).refresh();
    await pumpFrames(tester, frames: 3);
    expect(
      bridge.healths,
      hasLength(1),
      reason: 'loading keeps the previous health record',
    );

    gate.complete(
      const Health(
        status: 'unhealthy',
        components: <String, HealthComponent>{},
        version: '0.3.0',
      ),
    );
    await refresh;
    await pumpFrames(tester, frames: 3);
    expect(bridge.healths, hasLength(2));
    expect(bridge.healths.last.status, WidgetHealthStatus.unhealthy);
    expect(bridge.healths.last.version, '0.3.0');

    api.failure = Exception('health unreachable');
    await app.container.read(healthProvider.notifier).refresh();
    await pumpFrames(tester, frames: 3);
    expect(bridge.healths, hasLength(3));
    final offline = bridge.healths.last;
    expect(offline.status, WidgetHealthStatus.offline);
    expect(offline.version, isNull);
    expect(
      offline.at.difference(DateTime.now()).abs(),
      lessThan(const Duration(minutes: 1)),
    );
  });

  testWidgets('unpaired_start_publishes_no_health_record', (tester) async {
    final app = await _App.pump(tester);
    expect(app.bridge.pairings, isNotEmpty);
    expect(app.bridge.pairings.last, isNull);
    expect(
      app.bridge.healths,
      isEmpty,
      reason: 'an unpaired start has no health record to publish',
    );
  });
}
