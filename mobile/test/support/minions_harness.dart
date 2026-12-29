/// Shared harness for the read-only minions suites: the fake API with a gated
/// list, the pump helpers, the error fixtures and the no-write-control scan.
library;

import 'dart:async';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/minions_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'fakes.dart';

/// The paired server the minions suites drive.
const Pairing minionsPairing = Pairing(
  baseUrl: 'http://10.0.2.2:8000',
  token: 'ctx_test',
);

/// A list API whose `listMinions` stays pending until the test completes it.
class GatedListApi extends FakeCortexApi {
  GatedListApi(this.gate);

  final Completer<List<Minion>> gate;

  @override
  Future<List<Minion>> listMinions() {
    listMinionsCalls++;
    return gate.future;
  }
}

/// One error fixture shared by the list and detail error tests.
typedef MinionErrorFixture = ({String key, CortexApiException error});

/// The three minion error cases: 401 unauthorized, transport and 500.
const List<MinionErrorFixture> minionErrorFixtures = <MinionErrorFixture>[
  (
    key: '401',
    error: CortexApiException(
      statusCode: 401,
      code: 'unauthorized',
      message: 'Invalid API token',
    ),
  ),
  (
    key: 'transport',
    error: CortexApiException(message: 'connection refused'),
  ),
  (
    key: '500',
    error: CortexApiException(
      statusCode: 500,
      code: 'internal_error',
      message: 'Internal Server Error',
    ),
  ),
];

/// Pump the whole paired app, with the fakes wired to [api].
Future<void> pumpMinionsApp(
  WidgetTester tester,
  CortexApi api, {
  Size size = const Size(420, 900),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      key: UniqueKey(),
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(minionsPairing)),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
        cortexApiProvider.overrideWithValue(api),
        historyCacheProvider.overrideWithValue(MemoryHistoryCache()),
      ],
      child: const CortexApp(),
    ),
  );
  await pumpFrames(tester, frames: 10);
}

/// Select the Status tab in the app's bottom navigation bar.
Future<void> openStatusTab(WidgetTester tester) async {
  await tester.tap(
    find.descendant(of: find.byType(NavigationBar), matching: find.text('Status')),
  );
  await pumpFrames(tester, frames: 6);
}

/// Pump the minions list screen alone against [api].
Future<void> pumpMinionsScreen(
  WidgetTester tester,
  CortexApi api, {
  Size size = const Size(420, 900),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      key: UniqueKey(),
      overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      child: MaterialApp(
        theme: CortexTheme.dark(),
        home: MediaQuery(
          data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
          child: const MinionsScreen(),
        ),
      ),
    ),
  );
  await pumpFrames(tester, frames: 6);
}

/// Pump one minion's detail screen alone against [api].
Future<void> pumpMinionDetail(
  WidgetTester tester,
  CortexApi api, {
  String minionId = 'laptop-minion',
  Size size = const Size(420, 900),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      key: UniqueKey(),
      overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      child: MaterialApp(
        theme: CortexTheme.dark(),
        home: MediaQuery(
          data: MediaQueryData(size: size, textScaler: TextScaler.linear(textScale)),
          child: MinionDetailScreen(minionId: minionId),
        ),
      ),
    ),
  );
  await pumpFrames(tester, frames: 6);
}

/// Fail if the current screen renders any write-looking control.
void expectNoWriteControls({bool hasTiles = false}) {
  expect(find.byType(FloatingActionButton), findsNothing);
  expect(find.byType(TextField), findsNothing);
  final forbidden = RegExp(
    r'(token|config|create|revoke|edit|delete|push)',
    caseSensitive: false,
  );
  final tappable = <String>[];
  for (final element in find.byType(IconButton).evaluate()) {
    tappable.add((element.widget as IconButton).tooltip ?? '');
  }
  void collectTextsUnder(Finder finder) {
    for (final element in finder.evaluate()) {
      final texts = find
          .descendant(
            of: find.byElementPredicate((candidate) => candidate == element),
            matching: find.byType(Text),
          )
          .evaluate()
          .map((text) => (text.widget as Text).data ?? '')
          .join(' ');
      tappable.add(texts);
    }
  }

  collectTextsUnder(find.byType(InkWell));
  collectTextsUnder(find.byType(FilledButton));
  if (hasTiles) expect(tappable, isNotEmpty);
  for (final label in tappable) {
    expect(forbidden.hasMatch(label), isFalse, reason: 'write control: $label');
  }
}
