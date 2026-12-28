/// The entry point: edge-to-edge, the stored theme from the first frame,
/// pairing and the device history cache from device storage.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app.dart';
import 'design/theme.dart';
import 'src/state/history_cache.dart';
import 'src/state/notifications_bootstrap.dart';
import 'src/state/providers.dart';
import 'src/storage/pairing_store.dart';
import 'src/storage/theme_store.dart';

/// The stores the app boots from: one `SharedPreferences` instance feeds the
/// pairing store, the theme store and the history cache; unavailable storage
/// falls back to unpaired, the in-memory dark theme and no cache so the app
/// still starts.
Future<({
  PairingStore pairingStore,
  ThemeStore themeStore,
  HistoryCache historyCache,
})> loadBootstrapStores({
  Future<SharedPreferences> Function()? getPreferences,
}) async {
  try {
    // One `SharedPreferences` instance feeds all three stores: the pairing
    // URL, the theme preference and the history cache share the `cortex.*`
    // namespace.
    final preferences = getPreferences == null
        ? await SharedPreferences.getInstance()
        : await getPreferences();
    return (
      pairingStore: DevicePairingStore(preferences: preferences),
      themeStore: DeviceThemeStore(preferences: preferences),
      historyCache: SharedPreferencesHistoryCache(preferences: preferences),
    );
  } catch (_) {
    // Storage unavailable: the app still runs, unpaired, in dark, without a
    // cache, and says so.
    final fallbackPairingStore = DevicePairingStore();
    final fallbackThemeStore = MemoryThemeStore();
    final fallbackHistoryCache = SharedPreferencesHistoryCache();
    return (
      pairingStore: fallbackPairingStore,
      themeStore: fallbackThemeStore,
      historyCache: fallbackHistoryCache,
    );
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
  final historyCache = stores.historyCache;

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
        historyCacheProvider.overrideWithValue(historyCache),
      ],
      child: const CortexApp(),
    ),
  );
}
