/// The entry point: edge-to-edge, dark by default, and pairing from device
/// storage.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app.dart';
import 'src/state/providers.dart';
import 'src/storage/history_cache.dart';
import 'src/storage/pairing_store.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await SystemChrome.setEnabledSystemUIMode(SystemUiMode.edgeToEdge);
  SystemChrome.setSystemUIOverlayStyle(
    const SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      systemNavigationBarColor: Colors.transparent,
      statusBarIconBrightness: Brightness.light,
      systemNavigationBarIconBrightness: Brightness.light,
    ),
  );

  SharedPreferences? preferences;
  try {
    preferences = await SharedPreferences.getInstance();
  } catch (_) {
    // Storage unavailable: the app still runs, unpaired and without a cache.
    preferences = null;
  }

  final PairingStore store = preferences != null
      ? DevicePairingStore(preferences: preferences)
      : DevicePairingStore();
  final HistoryCache historyCache = preferences != null
      ? SharedPreferencesHistoryCache(preferences: preferences)
      : SharedPreferencesHistoryCache();

  runApp(
    ProviderScope(
      overrides: [
        pairingStoreProvider.overrideWithValue(store),
        historyCacheProvider.overrideWithValue(historyCache),
      ],
      child: const CortexApp(),
    ),
  );
}
