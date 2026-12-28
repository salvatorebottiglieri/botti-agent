/// The demo of the home widget and launcher shortcuts (#250), driven through
/// the public Dart seams: the real app, fakes for the launch source, widget
/// bridge, pairing store and API — no real `MethodChannel` is constructed.
///
/// Each test names the acceptance criterion it shows so the demo script
/// (`tests/app/demo/mobile-home-widget.py`) can match them in the output.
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

/// A launch source the demo drives: a cold initial tab and warm `openTab`.
class DemoLaunchSource implements LaunchSource {
  DemoLaunchSource({String? initial}) : _initial = initial;

  String? _initial;
  int initialCalls = 0;
  void Function(String tabId)? _handler;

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

  void emitOpenTab(String tabId) => _handler?.call(tabId);
}

/// A widget bridge that records every push the publisher makes.
class DemoWidgetBridge implements WidgetBridge {
  final List<String?> pairings = <String?>[];
  final List<MascotState> mascots = <MascotState>[];
  final List<WidgetHealth> healths = <WidgetHealth>[];

  @override
  Future<void> setPairing(String? baseUrl) async => pairings.add(baseUrl);

  @override
  Future<void> setMascotState(MascotState state) async => mascots.add(state);

  @override
  Future<void> setHealth(WidgetHealth health) async => healths.add(health);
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
class _Demo {
  _Demo({
    required this.tester,
    required this.container,
    required this.launch,
    required this.api,
    required this.store,
    required this.bridge,
  });

  final WidgetTester tester;
  final ProviderContainer container;
  final DemoLaunchSource launch;
  final FakeCortexApi api;
  final MemoryPairingStore store;
  final DemoWidgetBridge bridge;

  static Future<_Demo> pump(
    WidgetTester tester, {
    String? initialTab,
    Pairing? pairing,
    FakeCortexApi? api,
    MemoryPairingStore? store,
    DemoWidgetBridge? bridge,
  }) async {
    final launch = DemoLaunchSource(initial: initialTab);
    final pairingStore = store ?? MemoryPairingStore(pairing);
    final fakeApi = api ?? FakeCortexApi();
    final widgetBridge = bridge ?? DemoWidgetBridge();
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
      UncontrolledProviderScope(container: container, child: const CortexApp()),
    );
    await pumpFrames(tester, frames: 8);
    return _Demo(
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

  testWidgets('AC-1 — launcher shortcuts route cold and warm to their tabs',
      (tester) async {
    for (final entry in <String, HomeTab>{
      'chat': HomeTab.chat,
      'goals': HomeTab.goals,
      'status': HomeTab.status,
    }.entries) {
      final app = await _Demo.pump(tester, pairing: _pairing, initialTab: entry.key);
      expect(app.tab, entry.value, reason: 'cold shortcut ${entry.key}');
      expect(app.selectedNavIndex, entry.value.index);
      expect(app.launch.initialCalls, 1, reason: 'the initial tab is asked once');
      await tester.pumpWidget(const SizedBox.shrink());
    }

    final warm = await _Demo.pump(tester, pairing: _pairing);
    expect(warm.tab, HomeTab.chat);
    await warm.openTab('goals');
    expect(warm.tab, HomeTab.goals);
    expect(warm.selectedNavIndex, HomeTab.goals.index);
    await warm.openTab('status');
    expect(warm.tab, HomeTab.status);
    expect(warm.selectedNavIndex, HomeTab.status.index);
    await warm.openTab('bogus');
    expect(warm.tab, HomeTab.status, reason: 'an unknown id changes nothing');
    expect(find.byType(HomeShell), findsOneWidget);
  });

  testWidgets('AC-2 — New chat selects Chat without creating a session or clearing the turn',
      (tester) async {
    final api = FakeCortexApi();
    final app = await _Demo.pump(
      tester,
      pairing: _pairing,
      initialTab: 'goals',
      api: api,
    );
    expect(app.tab, HomeTab.goals);
    expect(api.createSessionCalls, 0);

    await app.container.read(chatProvider.notifier).send('in progress');
    await pumpFrames(tester, frames: 3);
    final before = app.container.read(chatProvider);
    expect(before.turns, hasLength(1));
    expect(before.lastTurn!.streaming, isTrue);
    expect(api.createSessionCalls, 1);

    await app.openTab('chat');
    expect(app.tab, HomeTab.chat);
    expect(app.selectedNavIndex, HomeTab.chat.index);
    final after = app.container.read(chatProvider);
    expect(identical(after, before), isTrue, reason: 'the conversation is untouched');
    expect(after.turns, hasLength(1));
    expect(after.lastTurn!.streaming, isTrue);
    expect(api.createSessionCalls, 1, reason: 'New chat never creates a session');
    expect(
      find.byWidgetPredicate(
        (widget) => widget is SelectableText && widget.data == 'in progress',
      ),
      findsOneWidget,
    );
  });

  testWidgets('AC-3 — an unpaired shortcut waits for pairing and then lands on its tab',
      (tester) async {
    final store = MemoryPairingStore();
    final app = await _Demo.pump(tester, initialTab: 'status', store: store);
    expect(find.byType(PairingScreen), findsOneWidget);
    expect(app.tab, HomeTab.chat);
    expect(app.launchState.pending, 'status');

    await app.openTab('goals');
    expect(app.launchState.pending, 'goals');
    expect(app.tab, HomeTab.chat);

    await app.savePairing(_pairing);
    expect(find.byType(HomeShell), findsOneWidget);
    expect(app.tab, HomeTab.goals, reason: 'the latest requested tab wins');
    expect(app.selectedNavIndex, HomeTab.goals.index);
    expect(app.launchState.pending, isNull);

    await app.openTab('chat');
    expect(app.tab, HomeTab.chat);
    await app.savePairing(
      const Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_other'),
    );
    expect(app.tab, HomeTab.chat, reason: 'the pending tab is applied only once');
    expect(app.launchState.pending, isNull);
  });

  testWidgets('AC-7 — the publisher mirrors pairing, mascot and health on startup and change',
      (tester) async {
    final api = FakeCortexApi();
    final app = await _Demo.pump(tester, pairing: _pairing, api: api);
    final bridge = app.bridge;

    expect(bridge.pairings.last, _pairing.baseUrl);
    expect(bridge.mascots.first, MascotState.idle);
    expect(bridge.healths, hasLength(1));
    expect(bridge.healths.single.status, WidgetHealthStatus.healthy);
    expect(bridge.healths.single.version, '0.1.0');

    await app.container.read(chatProvider.notifier).send('hello');
    await pumpFrames(tester, frames: 4);
    expect(bridge.mascots.last, MascotState.thinking);

    api.emit(const ToolStartEvent(toolName: 'file_read', toolCallId: 'c1'));
    await pumpFrames(tester);
    expect(bridge.mascots.last, MascotState.acting);

    api.emit(const TurnErrorEvent(error: 'boom'));
    await pumpFrames(tester);
    expect(bridge.mascots.last, MascotState.error);

    api.healthResponse = const Health(
      status: 'unhealthy',
      components: <String, HealthComponent>{},
      version: '0.2.0',
    );
    await app.container.read(healthProvider.notifier).refresh();
    await pumpFrames(tester);
    expect(bridge.healths.last.status, WidgetHealthStatus.unhealthy);
    expect(bridge.healths.last.version, '0.2.0');
  });

  testWidgets('AC-9 — unpair clears the widget server state and no token reaches the bridge',
      (tester) async {
    final app = await _Demo.pump(tester, pairing: _pairing);
    final bridge = app.bridge;
    expect(bridge.pairings.last, _pairing.baseUrl);
    expect(bridge.healths, hasLength(1));
    final healthCount = bridge.healths.length;

    await app.container.read(pairingProvider.notifier).unpair();
    await pumpFrames(tester, frames: 4);

    expect(app.store.pairing, isNull);
    expect(bridge.pairings.last, isNull, reason: 'unpair pushes a null base URL');
    expect(bridge.healths.length, healthCount);

    final recorded = <String>[
      for (final pairing in bridge.pairings) pairing ?? '',
      for (final health in bridge.healths) '${health.status.name} ${health.version ?? ''}',
    ];
    expect(recorded.any((value) => value.contains(_pairing.token)), isFalse);
    expect(recorded.any((value) => value.toLowerCase().contains('token')), isFalse);
    expect(recorded.any((value) => value.contains('Authorization')), isFalse);
  });

  testWidgets('AC-13 — health loading keeps the previous answer and an error pushes offline',
      (tester) async {
    final api = _GatedHealthApi();
    final app = await _Demo.pump(tester, pairing: _pairing, api: api);
    final bridge = app.bridge;
    expect(bridge.healths, hasLength(1));
    expect(bridge.healths.single.status, WidgetHealthStatus.healthy);

    final gate = Completer<Health>();
    api.pending = gate;
    final refresh = app.container.read(healthProvider.notifier).refresh();
    await pumpFrames(tester, frames: 3);
    expect(bridge.healths, hasLength(1), reason: 'loading keeps the previous record');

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
    final offline = bridge.healths.last;
    expect(offline.status, WidgetHealthStatus.offline);
    expect(offline.version, isNull);
    expect(
      offline.at.difference(DateTime.now()).abs(),
      lessThan(const Duration(minutes: 1)),
    );
  });
}
