/// The entry point: edge-to-edge, the stored theme from the first frame, and
/// pairing from device storage.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app.dart';
import 'src/state/notifications_bootstrap.dart';
import 'src/state/providers.dart';
import 'src/storage/pairing_store.dart';
import 'src/storage/theme_store.dart';

Future<void> main(List<String> args) async {
  if (isUnifiedPushBackground(args)) {
    await runUnifiedPushBackground();
    return;
  }
  WidgetsFlutterBinding.ensureInitialized();
  await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);

  PairingStore pairingStore;
  ThemeStore themeStore;
  try {
    // One `SharedPreferences` instance feeds both stores: the pairing URL and
    // the theme preference share the `cortex.*` namespace.
    final preferences = await SharedPreferences.getInstance();
    pairingStore = DevicePairingStore(preferences: preferences);
    themeStore = DeviceThemeStore(preferences: preferences);
  } catch (_) {
    // Storage unavailable: the app still runs, unpaired, in dark, and says so.
    pairingStore = DevicePairingStore();
    themeStore = MemoryThemeStore();
  }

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
