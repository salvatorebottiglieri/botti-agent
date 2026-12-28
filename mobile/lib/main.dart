/// The entry point: edge-to-edge, the stored theme from the first frame, and
/// pairing from device storage.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app.dart';
import 'design/theme.dart';
import 'src/state/notifications_bootstrap.dart';
import 'src/state/providers.dart';
import 'src/storage/pairing_store.dart';
import 'src/storage/theme_store.dart';

/// The stores the app boots from: one `SharedPreferences` instance feeds both
/// the pairing and theme stores; unavailable storage falls back to unpaired
/// and the in-memory dark theme so the app still starts.
Future<({PairingStore pairingStore, ThemeStore themeStore})> loadBootstrapStores({
  Future<SharedPreferences> Function()? getPreferences,
}) async {
  try {
    // One `SharedPreferences` instance feeds both stores: the pairing URL and
    // the theme preference share the `cortex.*` namespace.
    final preferences = getPreferences == null
        ? await SharedPreferences.getInstance()
        : await getPreferences();
    return (
      pairingStore: DevicePairingStore(preferences: preferences),
      themeStore: DeviceThemeStore(preferences: preferences),
    );
  } catch (_) {
    // Storage unavailable: the app still runs, unpaired, in dark, and says so.
    final fallbackPairingStore = DevicePairingStore();
    final fallbackThemeStore = MemoryThemeStore();
    return (pairingStore: fallbackPairingStore, themeStore: fallbackThemeStore);
  }
}

Future<void> main(List<String> args) async {
  if (isUnifiedPushBackground(args)) {
    await runUnifiedPushBackground();
    return;
  }
  WidgetsFlutterBinding.ensureInitialized();
  await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);

  final stores = await loadBootstrapStores();
  final pairingStore = stores.pairingStore;
  final themeStore = stores.themeStore;

  SystemChrome.setSystemUIOverlayStyle(
    CortexTheme.overlayStyle(
      themeStore.load() == ThemeMode.light ? Brightness.light : Brightness.dark,
    ),
  );

  runApp(
    ProviderScope(
      overrides: [
        pairingStoreProvider.overrideWithValue(pairingStore),
        themeStoreProvider.overrideWithValue(themeStore),
      ],
      child: const CortexApp(),
    ),
  );
}
