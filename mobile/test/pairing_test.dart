/// Pairing: the address, the token, the connection test and unpairing.
library;

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/home_shell.dart';
import 'package:cortex_mobile/src/ui/pairing_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Health _healthy = Health(
  status: 'healthy',
  components: <String, HealthComponent>{
    'database': HealthComponent(name: 'database', status: 'healthy', latencyMs: 2.5),
    'mqtt': HealthComponent(name: 'mqtt', status: 'unknown'),
  },
  version: '0.1.0',
);

Future<MemoryPairingStore> pumpApp(
  WidgetTester tester, {
  PairingStore? store,
  FakeCortexApi? api,
  ConnectionTester? tester0,
}) async {
  final pairing = store ?? MemoryPairingStore();
  tester.view.physicalSize = const Size(400, 900);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);

  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(pairing),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        cortexApiProvider.overrideWithValue(api ?? FakeCortexApi()),
        connectionTesterProvider.overrideWithValue(
          tester0 ?? (url, token) async => _healthy,
        ),
      ],
      child: const CortexApp(),
    ),
  );
  await pumpFrames(tester);
  return pairing as MemoryPairingStore;
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets('unpaired, the app asks for a URL and a token', (tester) async {
    await pumpApp(tester);
    expect(find.byType(PairingScreen), findsOneWidget);
    expect(find.text('Base URL'), findsOneWidget);
    expect(find.text('Token'), findsOneWidget);
    expect(find.byType(HomeShell), findsNothing);
  });

  testWidgets('the connection test shows every component before saving', (tester) async {
    final store = await pumpApp(tester);

    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), '10.0.2.2:8000');
    await tester.enterText(find.widgetWithText(TextField, 'Token'), 'ctx_abc');
    await tester.tap(find.text('Test connection'));
    await pumpFrames(tester);

    expect(find.text('database'), findsOneWidget);
    expect(find.text('3 ms'), findsOneWidget);
    expect(find.text('mqtt'), findsOneWidget);
    expect(find.text('version 0.1.0'), findsOneWidget);
    expect(find.text('reachable'), findsOneWidget);
    // Testing does not pair on its own.
    expect(store.pairing, isNull);
    expect(find.byType(PairingScreen), findsOneWidget);
  });

  testWidgets('a bad address is refused with a sentence', (tester) async {
    await pumpApp(tester);
    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), 'http://');
    await tester.tap(find.text('Test connection'));
    await pumpFrames(tester);
    expect(find.textContaining('That is not an address'), findsOneWidget);

    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), 'ftp://192.168.1.10');
    await tester.tap(find.text('Test connection'));
    await pumpFrames(tester);
    expect(find.textContaining('Only http and https'), findsOneWidget);
  });

  testWidgets('pairing stores the URL and the token, and unpairing clears both',
      (tester) async {
    final store = await pumpApp(tester);

    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), 'http://10.0.2.2:8000/');
    await tester.enterText(find.widgetWithText(TextField, 'Token'), ' ctx_abc ');
    await tester.tap(find.text('Pair'));
    await pumpFrames(tester, frames: 6);

    expect(store.pairing, isNotNull);
    expect(store.pairing!.baseUrl, 'http://10.0.2.2:8000');
    expect(store.pairing!.token, 'ctx_abc');
    expect(find.byType(HomeShell), findsOneWidget);

    // Status holds the pairing controls.
    await tester.tap(find.text('Status'));
    await pumpFrames(tester, frames: 6);
    expect(find.text('http://10.0.2.2:8000'), findsOneWidget);

    await tester.tap(find.text('Unpair'));
    await pumpFrames(tester);
    expect(find.text('Unpair this phone?'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Unpair'));
    await pumpFrames(tester, frames: 6);

    expect(store.pairing, isNull);
    expect(find.byType(PairingScreen), findsOneWidget);
  });

  testWidgets('a failed connection test keeps the error and stays unpaired', (tester) async {
    await pumpApp(
      tester,
      tester0: (url, token) async => throw Exception('connection refused'),
    );
    await tester.enterText(find.widgetWithText(TextField, 'Base URL'), 'http://10.0.2.2:8000');
    await tester.enterText(find.widgetWithText(TextField, 'Token'), 'ctx_abc');
    await tester.tap(find.text('Test connection'));
    await pumpFrames(tester);

    expect(find.textContaining('connection refused'), findsOneWidget);
    expect(find.byType(PairingScreen), findsOneWidget);
  });
}
