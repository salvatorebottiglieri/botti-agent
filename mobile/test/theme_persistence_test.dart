/// Persisted theme choice: the store mapping, the first frame, toggle writes,
/// failure fallback, unpair survival and the system overlay style.
library;

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/main.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/presence.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/tabs.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/storage/theme_store.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'support/fakes.dart';

/// A theme store whose save fails asynchronously: the in-memory choice stands
/// and no error leaks.
class _AsyncFailingThemeStore implements ThemeStore {
  final List<ThemeMode> saves = <ThemeMode>[];

  @override
  ThemeMode load() => ThemeMode.dark;

  @override
  Future<void> save(ThemeMode mode) {
    saves.add(mode);
    return Future<void>.error(StateError('storage unavailable'));
  }
}

/// A theme store whose save throws synchronously, for the same proof.
class _SyncFailingThemeStore implements ThemeStore {
  final List<ThemeMode> saves = <ThemeMode>[];

  @override
  ThemeMode load() => ThemeMode.dark;

  @override
  Future<void> save(ThemeMode mode) {
    saves.add(mode);
    throw StateError('storage unavailable');
  }
}

/// A `SharedPreferences` whose write throws, to prove the device store
/// swallows a storage failure instead of crashing the UI.
class _ThrowingPreferences implements SharedPreferences {
  @override
  String? getString(String key) => null;

  @override
  Future<bool> setString(String key, String value) async {
    throw PlatformException(code: 'write_failed');
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Future<void> _pumpCortexApp(
  WidgetTester tester, {
  required ThemeStore themeStore,
  Pairing? pairing,
  MemoryPushSubscriptionStore? pushStore,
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
        cortexApiProvider.overrideWithValue(FakeCortexApi()),
        pushSubscriptionStoreProvider.overrideWithValue(
          pushStore ?? MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushEndpointRegistrarProvider.overrideWithValue(registrar),
        appPresenceProvider.overrideWithValue(presenceOf(resumed: true)),
      ],
      child: const CortexApp(),
    ),
  );
}

void main() {
  setUpAll(serveTestAssets);

  group('DeviceThemeStore', () {
    test('stored light restores light', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'light'});
      final prefs = await SharedPreferences.getInstance();
      final store = DeviceThemeStore(preferences: prefs);

      expect(DeviceThemeStore.themeKey, 'cortex.theme_mode');
      expect(store.load(), ThemeMode.light);
    });

    test('missing key resolves to dark', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final prefs = await SharedPreferences.getInstance();
      final store = DeviceThemeStore(preferences: prefs);

      expect(store.load(), ThemeMode.dark);
    });

    test('unknown stored value resolves to dark', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'sepia'});
      final prefs = await SharedPreferences.getInstance();
      final store = DeviceThemeStore(preferences: prefs);

      expect(store.load(), ThemeMode.dark);
    });

    test('saving light writes light and a fresh store reads it back', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final prefs = await SharedPreferences.getInstance();
      final store = DeviceThemeStore(preferences: prefs);

      await store.save(ThemeMode.light);

      expect(prefs.getString('cortex.theme_mode'), 'light');
      expect(DeviceThemeStore.lightValue, 'light');
      expect(DeviceThemeStore(preferences: prefs).load(), ThemeMode.light);
    });

    test('saving dark persists dark over a stored light', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{'cortex.theme_mode': 'light'});
      final prefs = await SharedPreferences.getInstance();
      final store = DeviceThemeStore(preferences: prefs);

      await store.save(ThemeMode.dark);

      expect(prefs.getString('cortex.theme_mode'), 'dark');
      expect(DeviceThemeStore.darkValue, 'dark');
      expect(DeviceThemeStore(preferences: prefs).load(), ThemeMode.dark);
    });

    test('a storage write failure is swallowed', () async {
      final store = DeviceThemeStore(preferences: _ThrowingPreferences());

      await expectLater(store.save(ThemeMode.light), completes);
    });
  });

  group('MemoryThemeStore', () {
    test('starts dark or from its initial choice and saves in memory', () async {
      expect(MemoryThemeStore().load(), ThemeMode.dark);
      expect(MemoryThemeStore(initial: ThemeMode.light).load(), ThemeMode.light);

      final store = MemoryThemeStore();
      await store.save(ThemeMode.light);
      expect(store.load(), ThemeMode.light);

      await store.save(ThemeMode.dark);
      expect(store.load(), ThemeMode.dark);
    });
  });

  group('bootstrap stores', () {
    test('loadBootstrapStores falls back to the in-memory dark theme when storage is unavailable',
        () async {
      final stores = await loadBootstrapStores(
        getPreferences: () async => throw StateError('unavailable'),
      );

      expect(stores.pairingStore, isA<DevicePairingStore>());
      expect(stores.themeStore, isA<MemoryThemeStore>());
      expect(stores.themeStore.load(), ThemeMode.dark);
      await stores.themeStore.save(ThemeMode.light);
      expect(stores.themeStore.load(), ThemeMode.light);
    });
  });

  group('themeModeProvider', () {
    test('default provider is the in-memory fallback and starts dark', () {
      final container = ProviderContainer();
      addTearDown(container.dispose);

      expect(container.read(themeStoreProvider), isA<MemoryThemeStore>());
      expect(container.read(themeModeProvider), ThemeMode.dark);
    });

    test('starts light when the store already holds light', () {
      final container = ProviderContainer(
        overrides: <Override>[
          themeStoreProvider.overrideWithValue(
            MemoryThemeStore(initial: ThemeMode.light),
          ),
        ],
      );
      addTearDown(container.dispose);

      expect(container.read(themeModeProvider), ThemeMode.light);
    });

    test('set and toggle update the state and write light/dark to the store', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final prefs = await SharedPreferences.getInstance();
      final container = ProviderContainer(
        overrides: <Override>[
          themeStoreProvider.overrideWithValue(DeviceThemeStore(preferences: prefs)),
        ],
      );
      addTearDown(container.dispose);

      expect(container.read(themeModeProvider), ThemeMode.dark);

      container.read(themeModeProvider.notifier).set(ThemeMode.light);
      expect(container.read(themeModeProvider), ThemeMode.light);
      await pumpEventQueue();
      expect(prefs.getString('cortex.theme_mode'), 'light');

      container.read(themeModeProvider.notifier).toggle();
      expect(container.read(themeModeProvider), ThemeMode.dark);
      await pumpEventQueue();
      expect(prefs.getString('cortex.theme_mode'), 'dark');

      container.read(themeModeProvider.notifier).set(ThemeMode.light);
      await pumpEventQueue();
      expect(prefs.getString('cortex.theme_mode'), 'light');
      expect(DeviceThemeStore(preferences: prefs).load(), ThemeMode.light);
    });

    test('a failed async save keeps the in-memory mode and leaks no error', () async {
      final store = _AsyncFailingThemeStore();
      final container = ProviderContainer(
        overrides: <Override>[themeStoreProvider.overrideWithValue(store)],
      );
      addTearDown(container.dispose);

      container.read(themeModeProvider.notifier).set(ThemeMode.light);
      expect(container.read(themeModeProvider), ThemeMode.light);
      await pumpEventQueue();

      expect(store.saves, <ThemeMode>[ThemeMode.light]);
      expect(container.read(themeModeProvider), ThemeMode.light);
    });

    test('a synchronously throwing save keeps the in-memory mode', () async {
      final store = _SyncFailingThemeStore();
      final container = ProviderContainer(
        overrides: <Override>[themeStoreProvider.overrideWithValue(store)],
      );
      addTearDown(container.dispose);

      container.read(themeModeProvider.notifier).toggle();
      expect(container.read(themeModeProvider), ThemeMode.light);
      await pumpEventQueue();

      expect(store.saves, <ThemeMode>[ThemeMode.light]);
      expect(container.read(themeModeProvider), ThemeMode.light);
    });
  });

  group('unpair and theme', () {
    test('unpair removes the pairing URL and token but keeps the theme preference', () async {
      SharedPreferences.setMockInitialValues(<String, Object>{
        'cortex.base_url': 'http://10.0.2.2:8000',
        'cortex.theme_mode': 'light',
      });
      FlutterSecureStorage.setMockInitialValues(<String, String>{
        'cortex.token': 'ctx_test',
      });
      final prefs = await SharedPreferences.getInstance();
      final pairingStore = DevicePairingStore(preferences: prefs);
      final themeStore = DeviceThemeStore(preferences: prefs);

      expect((await pairingStore.load())?.baseUrl, 'http://10.0.2.2:8000');
      expect(themeStore.load(), ThemeMode.light);

      await pairingStore.clear();

      expect(await pairingStore.load(), isNull);
      expect(prefs.getString('cortex.base_url'), isNull);
      expect(prefs.getString('cortex.token'), isNull);
      expect(prefs.getString('cortex.theme_mode'), 'light');
      expect(themeStore.load(), ThemeMode.light);
    });
  });

  group('theme at first frame', () {
    testWidgets('a store holding light opens the first frame in light', (tester) async {
      await _pumpCortexApp(
        tester,
        themeStore: MemoryThemeStore(initial: ThemeMode.light),
      );

      final app = tester.widget<MaterialApp>(find.byType(MaterialApp));
      expect(app.themeMode, ThemeMode.light);
      final scaffold = tester.element(find.byType(Scaffold).first);
      expect(Theme.of(scaffold).brightness, Brightness.light);
    });

    testWidgets('first launch with nothing stored opens dark', (tester) async {
      SharedPreferences.setMockInitialValues(<String, Object>{});
      final prefs = await SharedPreferences.getInstance();

      await _pumpCortexApp(
        tester,
        themeStore: DeviceThemeStore(preferences: prefs),
      );

      final app = tester.widget<MaterialApp>(find.byType(MaterialApp));
      expect(app.themeMode, ThemeMode.dark);
      final scaffold = tester.element(find.byType(Scaffold).first);
      expect(Theme.of(scaffold).brightness, Brightness.dark);
    });
  });

  group('system overlay style', () {
    test('light theme gets dark status and navigation icons on transparent bars', () {
      final style = CortexTheme.overlayStyle(Brightness.light);

      expect(style.statusBarColor, Colors.transparent);
      expect(style.systemNavigationBarColor, Colors.transparent);
      expect(style.statusBarIconBrightness, Brightness.dark);
      expect(style.systemNavigationBarIconBrightness, Brightness.dark);
    });

    test('dark theme gets light status and navigation icons on transparent bars', () {
      final style = CortexTheme.overlayStyle(Brightness.dark);

      expect(style.statusBarColor, Colors.transparent);
      expect(style.systemNavigationBarColor, Colors.transparent);
      expect(style.statusBarIconBrightness, Brightness.light);
      expect(style.systemNavigationBarIconBrightness, Brightness.light);
    });

    test('each theme carries its overlay style on the app bar', () {
      expect(
        CortexTheme.light().appBarTheme.systemOverlayStyle?.statusBarIconBrightness,
        Brightness.dark,
      );
      expect(
        CortexTheme.light().appBarTheme.systemOverlayStyle?.systemNavigationBarIconBrightness,
        Brightness.dark,
      );
      expect(
        CortexTheme.dark().appBarTheme.systemOverlayStyle?.statusBarIconBrightness,
        Brightness.light,
      );
      expect(
        CortexTheme.dark().appBarTheme.systemOverlayStyle?.systemNavigationBarIconBrightness,
        Brightness.light,
      );
    });

    testWidgets('CortexApp applies the overlay style matching each mode', (tester) async {
      await _pumpCortexApp(
        tester,
        themeStore: MemoryThemeStore(initial: ThemeMode.light),
      );

      expect(
        find.ancestor(of: find.byType(MaterialApp), matching: overlayRegions),
        findsOneWidget,
      );
      final light = appOverlayStyle(tester);
      expect(light.statusBarColor, Colors.transparent);
      expect(light.systemNavigationBarColor, Colors.transparent);
      expect(light.statusBarIconBrightness, Brightness.dark);
      expect(light.systemNavigationBarIconBrightness, Brightness.dark);

      final container = ProviderScope.containerOf(tester.element(find.byType(CortexApp)));
      container.read(themeModeProvider.notifier).toggle();
      await tester.pump();

      final dark = appOverlayStyle(tester);
      expect(dark.statusBarIconBrightness, Brightness.light);
      expect(dark.systemNavigationBarIconBrightness, Brightness.light);
    });

    testWidgets('a first launch in dark applies light overlay icons', (tester) async {
      await _pumpCortexApp(tester, themeStore: MemoryThemeStore());

      expect(
        find.ancestor(of: find.byType(MaterialApp), matching: overlayRegions),
        findsOneWidget,
      );
      final style = appOverlayStyle(tester);
      expect(style.statusBarIconBrightness, Brightness.light);
      expect(style.systemNavigationBarIconBrightness, Brightness.light);
    });
  });

  group('Status theme switch', () {
    testWidgets('toggling Light theme updates the mode and writes the store', (tester) async {
      final themeStore = MemoryThemeStore();
      await _pumpCortexApp(tester, themeStore: themeStore, pairing: testPairing);
      await pumpFrames(tester, frames: 8);

      await tester.tap(
        find.descendant(of: find.byType(NavigationBar), matching: find.text('Status')),
      );
      await pumpFrames(tester, frames: 8);

      expect(find.text('Light theme'), findsOneWidget);
      expect(tester.widget<SwitchListTile>(find.byType(SwitchListTile)).value, isFalse);
      expect(themeStore.load(), ThemeMode.dark);

      await tester.tap(find.byType(SwitchListTile));
      await pumpFrames(tester);

      expect(themeStore.load(), ThemeMode.light);
      expect(tester.widget<SwitchListTile>(find.byType(SwitchListTile)).value, isTrue);

      await tester.tap(find.byType(SwitchListTile));
      await pumpFrames(tester);

      expect(themeStore.load(), ThemeMode.dark);
      expect(tester.widget<SwitchListTile>(find.byType(SwitchListTile)).value, isFalse);
    });
  });
}
