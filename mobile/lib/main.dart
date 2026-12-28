/// The entry point: edge-to-edge, dark by default, and pairing from device
/// storage.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'app.dart';
import 'src/state/notifications_bootstrap.dart';
import 'src/state/providers.dart';
import 'src/storage/pairing_store.dart';

Future<void> main(List<String> args) async {
  if (isUnifiedPushBackground(args)) {
    await runUnifiedPushBackground();
    return;
  }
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

  PairingStore store;
  try {
    store = DevicePairingStore(preferences: await SharedPreferences.getInstance());
  } catch (_) {
    // Storage unavailable: the app still runs, unpaired, and says so.
    store = DevicePairingStore();
  }

  runApp(
    ProviderScope(
      overrides: [pairingStoreProvider.overrideWithValue(store)],
      child: const CortexApp(),
    ),
  );
}
