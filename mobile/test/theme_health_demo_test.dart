/// The demo of the persisted theme choice and the per-component health history
/// (#255), driven through the public Dart seams: the real stores, controllers,
/// `CortexApp` and `StatusScreen`, with existing fake API and notification
/// doubles — no real `MethodChannel` is constructed.
///
/// Each test names the acceptance criterion it shows so the demo script
/// (`tests/app/demo/mobile-theme-health.py`) can match them in the output.
library;

import 'dart:io';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/main.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/presence.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/state/health_history.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/tabs.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/storage/theme_store.dart';
import 'package:cortex_mobile/src/ui/format.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/fakes.dart';

/// A theme store whose save always fails, to prove the in-memory choice stands.
class _FailingThemeStore implements ThemeStore {
  @override
  ThemeMode load() => ThemeMode.dark;

  @override
  Future<void> save(ThemeMode mode) async {
    throw StateError('storage unavailable');
  }
}

Future<void> _pumpApp(
  WidgetTester tester, {
  required ThemeStore themeStore,
  Pairing? pairing,
  FakeCortexApi? api,
}) async {
  tester.view.physicalSize = const Size(420, 1400);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  final registrar = FakePushEndpointRegistrar();
  addTearDown(registrar.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(pairing)),
        themeStoreProvider.overrideWithValue(themeStore),
        cortexApiProvider.overrideWithValue(api ?? FakeCortexApi()),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushEndpointRegistrarProvider.overrideWithValue(registrar),
        appPresenceProvider.overrideWithValue(presenceOf(resumed: true)),
      ],
      child: const CortexApp(),
    ),
  );
}

/// Evidence that the design-system scanner and its raw-number regression test exist.
void _expectDesignSystemScannerExists() {
  final scanner = File('test/design_system_test.dart').readAsStringSync();
  expect(scanner, contains('no magic numbers outside lib/design'));
  expect(scanner, contains('no widget file carries a raw construction number'));
  expect(scanner, contains('nonDesignSources'));
  expect(scanner, contains('magicNumberPatterns'));
}

/// Evidence that the caption line is styled from design tokens, not literals.
void _expectCaptionUsesTokens() {
  final source = File('lib/src/ui/status_screen.dart').readAsStringSync();
  expect(source, contains('trendCaption(trend)'));
  expect(source, contains('context.cortexText.labelSmall'));
  expect(source, contains('colors.textMuted'));
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets('AC-1 — stored light is restored on the first frame with dark overlay icons',
      (tester) async {
    SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'light'});
    final prefs = await SharedPreferences.getInstance();
    final store = DeviceThemeStore(preferences: prefs);
    expect(store.load(), ThemeMode.light);

    await _pumpApp(tester, themeStore: store);

    final app = tester.widget<MaterialApp>(find.byType(MaterialApp));
    expect(app.themeMode, ThemeMode.light);
    final scaffold = tester.element(find.byType(Scaffold).first);
    expect(Theme.of(scaffold).brightness, Brightness.light);
    final overlay = appOverlayStyle(tester);
    expect(overlay.statusBarIconBrightness, Brightness.dark);
    expect(overlay.systemNavigationBarIconBrightness, Brightness.dark);
  });

  testWidgets('AC-2 — dark persists across a cold start and a fresh install opens dark',
      (tester) async {
    SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'light'});
    final prefs = await SharedPreferences.getInstance();
    final container = ProviderContainer(
      overrides: <Override>[
        themeStoreProvider.overrideWithValue(DeviceThemeStore(preferences: prefs)),
      ],
    );
    addTearDown(container.dispose);

    container.read(themeModeProvider.notifier).set(ThemeMode.dark);
    await tester.pump();
    await tester.pump();
    expect(prefs.getString('cortex.theme_mode'), 'dark');

    // A fresh store reads the persisted dark on a cold start.
    await _pumpApp(tester, themeStore: DeviceThemeStore(preferences: prefs));
    expect(tester.widget<MaterialApp>(find.byType(MaterialApp)).themeMode, ThemeMode.dark);

    // A first launch with nothing stored also opens dark.
    SharedPreferences.setMockInitialValues(<String, Object>{});
    final fresh = await SharedPreferences.getInstance();
    await _pumpApp(tester, themeStore: DeviceThemeStore(preferences: fresh));
    expect(tester.widget<MaterialApp>(find.byType(MaterialApp)).themeMode, ThemeMode.dark);
  });

  testWidgets('AC-3 — unknown storage and a failed write stay dark without error',
      (tester) async {
    SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'sepia'});
    final prefs = await SharedPreferences.getInstance();
    final unknown = DeviceThemeStore(preferences: prefs);
    expect(unknown.load(), ThemeMode.dark);

    await _pumpApp(tester, themeStore: unknown);
    expect(tester.widget<MaterialApp>(find.byType(MaterialApp)).themeMode, ThemeMode.dark);
    expect(tester.takeException(), isNull);

    // Unavailable storage falls back to the in-memory dark store through the
    // bootstrap loader; a failing write keeps the choice made for this process.
    final fallback = await loadBootstrapStores(
      getPreferences: () async => throw StateError('unavailable'),
    );
    expect(fallback.pairingStore, isA<DevicePairingStore>());
    expect(fallback.themeStore, isA<MemoryThemeStore>());
    expect(fallback.themeStore.load(), ThemeMode.dark);
    await fallback.themeStore.save(ThemeMode.light);
    expect(fallback.themeStore.load(), ThemeMode.light);
    final container = ProviderContainer(
      overrides: <Override>[
        themeStoreProvider.overrideWithValue(_FailingThemeStore()),
      ],
    );
    addTearDown(container.dispose);
    container.read(themeModeProvider.notifier).set(ThemeMode.light);
    await tester.pump();
    await tester.pump();
    expect(container.read(themeModeProvider), ThemeMode.light);
  });

  test('AC-4 — unpair removes the pairing keys and keeps the theme choice', () async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      'cortex.base_url': 'http://10.0.2.2:8000',
      'cortex.theme_mode': 'light',
    });
    FlutterSecureStorage.setMockInitialValues(<String, String>{'cortex.token': 'ctx_test'});
    final prefs = await SharedPreferences.getInstance();
    final pairingStore = DevicePairingStore(preferences: prefs);
    final themeStore = DeviceThemeStore(preferences: prefs);

    expect((await pairingStore.load())?.baseUrl, 'http://10.0.2.2:8000');
    expect(themeStore.load(), ThemeMode.light);

    await pairingStore.clear();

    expect(await pairingStore.load(), isNull);
    expect(prefs.getString('cortex.base_url'), isNull);
    expect(await const FlutterSecureStorage().read(key: 'cortex.token'), isNull);
    expect(prefs.getString('cortex.theme_mode'), 'light');
    expect(themeStore.load(), ThemeMode.light);
  });

  testWidgets('AC-5 — status and navigation icon brightness follows the active theme',
      (tester) async {
    final light = CortexTheme.overlayStyle(Brightness.light);
    expect(light.statusBarIconBrightness, Brightness.dark);
    expect(light.systemNavigationBarIconBrightness, Brightness.dark);
    final dark = CortexTheme.overlayStyle(Brightness.dark);
    expect(dark.statusBarIconBrightness, Brightness.light);
    expect(dark.systemNavigationBarIconBrightness, Brightness.light);

    await _pumpApp(tester, themeStore: MemoryThemeStore(initial: ThemeMode.light));
    expect(appOverlayStyle(tester).statusBarIconBrightness, Brightness.dark);
    expect(appOverlayStyle(tester).systemNavigationBarIconBrightness, Brightness.dark);

    final container = ProviderScope.containerOf(tester.element(find.byType(CortexApp)));
    container.read(themeModeProvider.notifier).toggle();
    await tester.pump();

    expect(tester.widget<MaterialApp>(find.byType(MaterialApp)).themeMode, ThemeMode.dark);
    expect(appOverlayStyle(tester).statusBarIconBrightness, Brightness.light);
    expect(appOverlayStyle(tester).systemNavigationBarIconBrightness, Brightness.light);
  });

  testWidgets(
      'AC-6 — theme restore, toggle, fallback and unpair tests and the design-system scanner exist',
      (tester) async {
    final store = MemoryThemeStore();
    await _pumpApp(tester, themeStore: store, pairing: testPairing);
    await pumpFrames(tester, frames: 8);
    await tester.tap(
      find.descendant(of: find.byType(NavigationBar), matching: find.text('Status')),
    );
    await pumpFrames(tester, frames: 8);

    expect(find.byType(SwitchListTile), findsOneWidget);
    await tester.tap(find.byType(SwitchListTile));
    await pumpFrames(tester);
    expect(store.load(), ThemeMode.light);

    await tester.tap(find.byType(SwitchListTile));
    await pumpFrames(tester);
    expect(store.load(), ThemeMode.dark);

    final persistence = File('test/theme_persistence_test.dart').readAsStringSync();
    for (final name in <String>[
      'a store holding light opens the first frame in light',
      'toggling Light theme updates the mode and writes the store',
      'unknown stored value resolves to dark',
      'unpair removes the pairing URL and token but keeps the theme preference',
    ]) {
      expect(persistence, contains(name), reason: 'theme_persistence_test.dart misses $name');
    }
    _expectDesignSystemScannerExists();
    _expectCaptionUsesTokens();
  });

  test('AC-7 — successful health answers record samples and a failure keeps history',
      () async {
    final api = FlakyHealthApi(
      healthResponse: healthOf(<String, HealthComponent>{
        'database': componentOf('database', 'healthy', 3.0),
      }),
    );
    final container = ProviderContainer.test(
      overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
    );

    await container.read(healthProvider.future);
    expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

    api.healthResponse = healthOf(<String, HealthComponent>{
      'database': componentOf('database', 'healthy', 4.0),
    });
    await container.read(healthProvider.notifier).refresh();
    expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(2));

    api.failHealth = true;
    await container.read(healthProvider.notifier).refresh();
    expect(container.read(healthProvider).hasError, isTrue);
    expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(2));
  });

  test('AC-8 — each component keeps at most the last 12 samples', () {
    expect(CortexHealthHistory.capacity, 12);
    var history = const HealthHistory();
    for (var i = 0; i < 13; i++) {
      history = history.record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', i.toDouble()),
        }),
        observedAt: testObservedAt.add(Duration(minutes: i)),
      );
    }

    final samples = history.samplesFor('database');
    expect(samples, hasLength(12));
    expect(samples.first.latencyMs, 1.0);
    expect(samples.last.latencyMs, 12.0);
  });

  testWidgets('AC-9 — no caption is drawn under a component row before two samples',
      (tester) async {
    final api = FakeCortexApi(
      healthResponse: healthOf(<String, HealthComponent>{
        'database': componentOf('database', 'healthy', 2.5),
      }),
    );
    await pumpStatusScreen(tester, api: api);

    expect(find.byType(ComponentRow), findsOneWidget);
    expect(
      find.descendant(
        of: find.byType(ComponentRow),
        matching: find.textContaining('stable '),
      ),
      findsNothing,
    );
    expect(
      find.descendant(
        of: find.byType(ComponentRow),
        matching: find.textContaining('last change:'),
      ),
      findsNothing,
    );
  });

  test('AC-10 — the caption shows the exact stable, last-change and latency forms', () {
    expect(CortexHealthHistory.minLatencyDeltaMs, 0.5);
    expect(
      trendCaption(const ComponentTrend(checks: 5, status: 'healthy')),
      'stable healthy for 5 checks',
    );
    expect(
      trendCaption(const ComponentTrend(checks: 1, status: 'healthy')),
      'stable healthy for 1 check',
    );
    expect(
      trendCaption(
        const ComponentTrend(
          checks: 2,
          status: 'healthy',
          lastChangeAgo: 1,
          previousStatus: 'unhealthy',
        ),
      ),
      'last change: unhealthy → healthy, 1 check ago',
    );
    expect(
      trendCaption(
        const ComponentTrend(
          checks: 5,
          status: 'healthy',
          lastChangeAgo: 3,
          previousStatus: 'unhealthy',
        ),
      ),
      'last change: unhealthy → healthy, 3 checks ago',
    );
    expect(
      trendCaption(
        const ComponentTrend(
          checks: 2,
          status: 'healthy',
          latencyDeltaMs: -3,
          latencyTrend: LatencyTrend.faster,
        ),
      ),
      'stable healthy for 2 checks · 3 ms faster',
    );
    expect(
      trendCaption(
        const ComponentTrend(
          checks: 5,
          status: 'healthy',
          lastChangeAgo: 1,
          previousStatus: 'unhealthy',
          latencyDeltaMs: 38,
          latencyTrend: LatencyTrend.slower,
        ),
      ),
      'last change: unhealthy → healthy, 1 check ago · 38 ms slower',
    );
    expect(
      trendCaption(
        const ComponentTrend(
          checks: 12,
          status: 'healthy',
          latencyDeltaMs: 0.2,
          latencyTrend: LatencyTrend.unchanged,
        ),
      ),
      'stable healthy for 12 checks · unchanged',
    );
    expect(
      trendCaption(const ComponentTrend(checks: 2, status: 'healthy')),
      'stable healthy for 2 checks',
    );

    final history = HealthHistory(<String, List<HealthSample>>{
      'database': <HealthSample>[
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy', latencyMs: 10.2),
      ],
    });
    expect(history.trendFor('database')!.latencyTrend, LatencyTrend.unchanged);
  });

  test('AC-11 — unpairing or pairing a different server clears the component history',
      () async {
    final pairingStore = MemoryPairingStore();
    final registrar = FakePushEndpointRegistrar();
    addTearDown(registrar.dispose);
    final container = ProviderContainer.test(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(pairingStore),
        cortexApiProvider.overrideWithValue(FakeCortexApi()),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushEndpointRegistrarProvider.overrideWithValue(registrar),
        pushSubscriptionStoreProvider.overrideWithValue(MemoryPushSubscriptionStore()),
      ],
    );

    container.read(healthHistoryProvider.notifier).record(
          healthOf(<String, HealthComponent>{
            'database': componentOf('database', 'healthy', 3.0),
          }),
          observedAt: testObservedAt,
        );
    expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

    await container.read(pairingProvider.notifier).save(testPairing);
    expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);

    container.read(healthHistoryProvider.notifier).record(
          healthOf(<String, HealthComponent>{
            'database': componentOf('database', 'healthy', 5.0),
          }),
          observedAt: testObservedAt.add(const Duration(minutes: 1)),
        );
    expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

    await container.read(pairingProvider.notifier).unpair();
    expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
    expect(pairingStore.pairing, isNull);
  });

  testWidgets('AC-12 — the caption uses tokens and wraps at 320 dp with 2.0x text',
      (tester) async {
    const String longName = 'host_access_sidecar_gateway';
    final api = FakeCortexApi(
      healthResponse: healthOf(<String, HealthComponent>{
        longName: componentOf(longName, 'unhealthy', 1320),
      }),
    );
    await pumpStatusScreen(
      tester,
      api: api,
      size: const Size(320, 3000),
      textScale: 2.0,
    );

    api.healthResponse = healthOf(<String, HealthComponent>{
      longName: componentOf(longName, 'healthy', 1320),
    });
    await tester.tap(find.byTooltip('Refresh health'));
    await pumpFrames(tester, frames: 8);

    api.healthResponse = healthOf(<String, HealthComponent>{
      longName: componentOf(longName, 'healthy', 1200),
    });
    await tester.tap(find.byTooltip('Refresh health'));
    await pumpFrames(tester, frames: 8);

    expect(tester.takeException(), isNull);
    expect(find.text(longName), findsOneWidget);
    expect(
      find.text('last change: unhealthy → healthy, 2 checks ago · 120 ms faster'),
      findsOneWidget,
    );
    _expectDesignSystemScannerExists();
    _expectCaptionUsesTokens();
  });
}
