/// The read-only minions surface: providers, the Status entry, the list and
/// detail screens, edge layouts and the read-only boundary.
library;

import 'dart:async';

import 'package:cortex_mobile/app.dart';
import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/design/tokens.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/minions_screen.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

class _GatedListApi extends FakeCortexApi {
  _GatedListApi(this.gate);

  final Completer<List<Minion>> gate;

  @override
  Future<List<Minion>> listMinions() {
    listMinionsCalls++;
    return gate.future;
  }
}

Future<FakeCortexApi> pumpMinionsApp(
  WidgetTester tester,
  FakeCortexApi api, {
  Size size = const Size(420, 900),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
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
  return api;
}

Future<void> openStatusTab(WidgetTester tester) async {
  await tester.tap(
    find.descendant(of: find.byType(NavigationBar), matching: find.text('Status')),
  );
  await pumpFrames(tester, frames: 6);
}

Future<void> pumpMinionsScreen(
  WidgetTester tester,
  FakeCortexApi api, {
  Size size = const Size(420, 900),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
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

Future<void> pumpMinionDetail(
  WidgetTester tester,
  FakeCortexApi api, {
  String minionId = 'laptop-minion',
  Size size = const Size(420, 900),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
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

class _GatedMinionApi extends FakeCortexApi {
  _GatedMinionApi(this.gate);

  final Completer<Minion> gate;

  @override
  Future<Minion> getMinion(String minionId) {
    requestedMinions.add(minionId);
    return gate.future;
  }
}

ProviderContainer partialContainer(FakeCortexApi api) {
  final overrides = <Override>[cortexApiProvider.overrideWithValue(api)];
  return ProviderContainer(overrides: overrides);
}

void main() {
  group('minion providers', () {
    test('minionsProvider lists minions in server order and refresh re-fetches', () async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'laptop-minion', minionType: 'laptop', state: 'online'),
          Minion(minionId: 'phone-minion', minionType: 'phone', state: 'offline'),
        ];
      final container = partialContainer(api);
      addTearDown(container.dispose);

      final first = await container.read(minionsProvider.future);
      expect(first.map((m) => m.minionId), <String>['laptop-minion', 'phone-minion']);
      expect(api.listMinionsCalls, 1);

      api.minions = const <Minion>[
        Minion(minionId: 'card-minion', minionType: 'card', state: 'online'),
      ];
      await container.read(minionsProvider.notifier).refresh();
      final refreshed = container.read(minionsProvider).value!;
      expect(refreshed.map((m) => m.minionId), <String>['card-minion']);
      expect(api.listMinionsCalls, 2);
    });

    test('minionDetailProvider opens, refreshes, maps 404 and other errors', () async {
      final api = FakeCortexApi()
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
        );
      final container = partialContainer(api);
      addTearDown(container.dispose);
      final controller = container.read(minionDetailProvider.notifier);

      await controller.open('laptop-minion');
      var state = container.read(minionDetailProvider);
      expect(state.loading, isFalse);
      expect(state.error, isNull);
      expect(state.notFound, isFalse);
      expect(state.minion?.minionId, 'laptop-minion');
      expect(state.minion?.minionVersion, '0.2.0');
      expect(api.requestedMinions, <String>['laptop-minion']);

      api.minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        state: 'offline',
      );
      await controller.refresh('laptop-minion');
      state = container.read(minionDetailProvider);
      expect(state.minion?.state, 'offline');
      expect(state.minion?.minionVersion, isNull);
      expect(api.requestedMinions, <String>['laptop-minion', 'laptop-minion']);

      api.minionDetailError = const CortexApiException(
        statusCode: 404,
        code: 'not_found',
        message: 'Minion not found',
      );
      await controller.refresh('laptop-minion');
      state = container.read(minionDetailProvider);
      expect(state.notFound, isTrue);
      expect(state.error, isNull);
      expect(state.minion, isNull);
      expect(state.loading, isFalse);

      api.minionDetailError = const CortexApiException(
        statusCode: 500,
        code: 'internal_error',
        message: 'Internal Server Error',
      );
      await controller.open('phone-minion');
      state = container.read(minionDetailProvider);
      expect(state.notFound, isFalse);
      expect(state.error, 'Internal Server Error');
      expect(state.minion, isNull);
      expect(state.loading, isFalse);
    });

    test('minionDetailProvider ignores an answer after the container is disposed', () async {
      final gate = Completer<Minion>();
      final api = _GatedMinionApi(gate);
      final container = partialContainer(api);
      final controller = container.read(minionDetailProvider.notifier);
      unawaited(controller.open('late-minion'));
      container.dispose();
      gate.complete(
        const Minion(minionId: 'late-minion', minionType: 'laptop', state: 'online'),
      );
      await Future<void>.delayed(Duration.zero);
      expect(api.requestedMinions, <String>['late-minion']);
    });
  });

  group('Status entry and list', () {
    testWidgets('Status shows Registered minions between Components and Appearance without fetching',
        (tester) async {
      final api = FakeCortexApi();
      await pumpMinionsApp(tester, api, size: const Size(420, 1600));
      await openStatusTab(tester);

      expect(find.byType(StatusScreen), findsOneWidget);
      expect(find.text('Registered minions'), findsOneWidget);
      expect(
        find.text('Which sensors are up, and when they were last seen.'),
        findsOneWidget,
      );
      expect(api.listMinionsCalls, 0);
      expect(find.byType(NavigationDestination), findsNWidgets(4));

      final componentsY = tester.getTopLeft(find.text('COMPONENTS')).dy;
      final minionsY = tester.getTopLeft(find.text('MINIONS')).dy;
      final appearanceY = tester.getTopLeft(find.text('APPEARANCE')).dy;
      expect(componentsY, lessThan(minionsY));
      expect(minionsY, lessThan(appearanceY));

      final cardTap = find.ancestor(
        of: find.text('Registered minions'),
        matching: find.byType(InkWell),
      );
      expect(
        tester.getSize(cardTap).height,
        greaterThanOrEqualTo(CortexSize.touchTarget),
      );
    });

    testWidgets('tapping the Status card opens the list and fetches once', (tester) async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'laptop-minion', minionType: 'laptop', minionVersion: '0.2.0', state: 'online'),
        ];
      await pumpMinionsApp(tester, api);
      await openStatusTab(tester);

      await tester.tap(find.text('Registered minions'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);

      expect(find.byType(MinionsScreen), findsOneWidget);
      expect(api.listMinionsCalls, 1);
      expect(find.text('laptop-minion'), findsOneWidget);
    });

    testWidgets('the list shows rows in server order with id, type, version, state dot and last seen',
        (tester) async {
      final now = DateTime.now();
      final api = FakeCortexApi()
        ..minions = <Minion>[
          Minion(
            minionId: 'laptop-minion',
            minionType: 'laptop',
            minionVersion: '0.2.0',
            state: 'online',
            lastHeartbeatAt: now.subtract(const Duration(minutes: 4)),
            metadata: const <String, dynamic>{'host': 'hidden-metadata'},
          ),
          const Minion(minionId: 'phone-minion', minionType: 'phone', state: 'offline'),
        ];
      await pumpMinionsScreen(tester, api);

      expect(find.text('laptop-minion'), findsOneWidget);
      expect(find.text('phone-minion'), findsOneWidget);
      expect(find.text('laptop · v0.2.0'), findsOneWidget);
      expect(find.text('phone · version unknown'), findsOneWidget);
      expect(find.text('online'), findsOneWidget);
      expect(find.text('offline'), findsOneWidget);
      expect(find.text('4 min ago'), findsOneWidget);
      expect(find.text('never'), findsOneWidget);
      expect(find.textContaining('hidden-metadata'), findsNothing);
      expect(
        find.textContaining('Tokens and config stay in the CLI / admin page'),
        findsOneWidget,
      );

      final laptopY = tester.getTopLeft(find.text('laptop-minion')).dy;
      final phoneY = tester.getTopLeft(find.text('phone-minion')).dy;
      expect(laptopY, lessThan(phoneY));

      final dots = tester.widgetList<StatusDot>(find.byType(StatusDot)).toList();
      expect(dots, hasLength(2));
      expect(dots[0].color, CortexColors.dark.success);
      expect(dots[1].color, CortexColors.dark.neutral);
    });

    testWidgets('the list shows a spinner while loading and never the empty state', (tester) async {
      final gate = Completer<List<Minion>>();
      final api = _GatedListApi(gate);
      await pumpMinionsScreen(tester, api);

      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.text('No minions registered'), findsNothing);

      gate.complete(
        const <Minion>[
          Minion(minionId: 'late-minion', minionType: 'laptop', state: 'online'),
        ],
      );
      await pumpFrames(tester);
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('late-minion'), findsOneWidget);
    });

    testWidgets('the empty list is honest and Try again re-fetches', (tester) async {
      final api = FakeCortexApi();
      await pumpMinionsScreen(tester, api);

      expect(find.byType(CortexEmptyState), findsOneWidget);
      expect(find.text('No minions registered'), findsOneWidget);
      expect(
        find.textContaining('A minion appears here once Cortex has a registration for it'),
        findsOneWidget,
      );
      expect(find.text('Try again'), findsOneWidget);
      expect(api.listMinionsCalls, 1);

      api.minions = const <Minion>[
        Minion(minionId: 'card-minion', minionType: 'card', state: 'online'),
      ];
      await tester.tap(find.text('Try again'));
      await pumpFrames(tester);
      expect(api.listMinionsCalls, 2);
      expect(find.text('card-minion'), findsOneWidget);
    });

    final errors = <String, CortexApiException>{
      '401': const CortexApiException(
        statusCode: 401,
        code: 'unauthorized',
        message: 'Invalid API token',
      ),
      'transport': const CortexApiException(message: 'connection refused'),
      '500': const CortexApiException(
        statusCode: 500,
        code: 'internal_error',
        message: 'Internal Server Error',
      ),
    };
    for (final entry in errors.entries) {
      testWidgets('list ${entry.key} error shows the message and Try again re-fetches',
          (tester) async {
        final api = FakeCortexApi()..minionsError = entry.value;
        await pumpMinionsScreen(tester, api);

        expect(find.text('The minion list did not load'), findsOneWidget);
        expect(find.text(entry.value.message), findsOneWidget);
        expect(find.text('Try again'), findsOneWidget);
        expect(api.listMinionsCalls, 1);

        api.minionsError = null;
        api.minions = const <Minion>[
          Minion(minionId: 'recovered-minion', minionType: 'laptop', state: 'online'),
        ];
        await tester.tap(find.text('Try again'));
        await pumpFrames(tester);
        expect(api.listMinionsCalls, 2);
        expect(find.text('recovered-minion'), findsOneWidget);
      });
    }

    testWidgets('app bar refresh and pull-to-refresh both re-fetch', (tester) async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'first-minion', minionType: 'laptop', state: 'online'),
        ];
      await pumpMinionsScreen(tester, api);
      expect(api.listMinionsCalls, 1);

      api.minions = const <Minion>[
        Minion(minionId: 'second-minion', minionType: 'laptop', state: 'online'),
      ];
      await tester.tap(find.byTooltip('Refresh minions'));
      await pumpFrames(tester);
      expect(api.listMinionsCalls, 2);
      expect(find.text('second-minion'), findsOneWidget);

      api.minions = const <Minion>[
        Minion(minionId: 'third-minion', minionType: 'laptop', state: 'online'),
      ];
      await tester.fling(find.byType(ListView), const Offset(0, 400), 1200);
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await pumpFrames(tester);
      expect(api.listMinionsCalls, 3);
      expect(find.text('third-minion'), findsOneWidget);
    });

    testWidgets('tapping a tile opens the detail and calls getMinion with the id', (tester) async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'laptop-minion', minionType: 'laptop', minionVersion: '0.2.0', state: 'online'),
        ]
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
          lastKnownIp: '192.168.1.5',
        );
      await pumpMinionsScreen(tester, api);
      expect(find.text('laptop-minion'), findsOneWidget);

      await tester.tap(find.text('laptop-minion'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);

      expect(find.byType(MinionDetailScreen), findsOneWidget);
      expect(api.requestedMinions, <String>['laptop-minion']);
      expect(find.text('192.168.1.5'), findsOneWidget);
    });
  });

  group('minion detail', () {
    testWidgets('renders state banner, identity, timeline, IP and metadata', (tester) async {
      final now = DateTime.now();
      final api = FakeCortexApi()
        ..minionDetail = Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
          registeredAt: now.subtract(const Duration(days: 3)),
          lastHeartbeatAt: now.subtract(const Duration(minutes: 2)),
          lastKnownIp: '192.168.1.5',
          metadata: const <String, dynamic>{
            'host': 'laptop',
            'sensors': <String>['screen', 'keyboard'],
          },
        );
      await pumpMinionDetail(tester, api);

      expect(api.requestedMinions, <String>['laptop-minion']);
      final dot = tester.widget<StatusDot>(find.byType(StatusDot).first);
      expect(dot.color, CortexColors.dark.success);
      expect(find.text('online'), findsWidgets);
      expect(find.text('IDENTITY'), findsOneWidget);
      expect(find.text('TIMELINE'), findsOneWidget);
      expect(find.text('METADATA'), findsOneWidget);
      expect(find.text('laptop-minion'), findsWidgets);
      for (final text in <String>[
        'minion_id',
        'type',
        'laptop',
        'version',
        '0.2.0',
        'state',
        'registered',
        '3 d ago',
        'last heartbeat',
        '2 min ago',
        'last known IP',
        '192.168.1.5',
        'host: laptop',
        'sensors: ["screen","keyboard"]',
      ]) {
        expect(find.text(text), findsOneWidget, reason: text);
      }
    });

    testWidgets('null fields fall back to unknown and never, and empty metadata is omitted',
        (tester) async {
      final api = FakeCortexApi()
        ..minionDetail = const Minion(
          minionId: 'phone-minion',
          minionType: 'phone',
          state: 'offline',
        );
      await pumpMinionDetail(tester, api, minionId: 'phone-minion');

      expect(find.text('unknown'), findsNWidgets(3));
      expect(find.text('never'), findsOneWidget);
      expect(find.text('METADATA'), findsNothing);
      expect(find.text('offline'), findsWidgets);
      final dot = tester.widget<StatusDot>(find.byType(StatusDot).first);
      expect(dot.color, CortexColors.dark.neutral);
    });

    testWidgets('a 404 shows Minion not found and Back returns to the list', (tester) async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'gone-minion', minionType: 'phone', state: 'offline'),
        ]
        ..minionDetailError = const CortexApiException(
          statusCode: 404,
          code: 'not_found',
          message: 'Minion not found',
        );
      await pumpMinionsScreen(tester, api);
      expect(find.text('gone-minion'), findsOneWidget);

      await tester.tap(find.text('gone-minion'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);

      expect(find.text('Minion not found'), findsOneWidget);
      expect(
        find.text('This minion is no longer registered with Cortex.'),
        findsOneWidget,
      );
      expect(find.text('Back to the list'), findsOneWidget);

      await tester.tap(find.text('Back to the list'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);
      expect(find.byType(MinionDetailScreen), findsNothing);
      expect(find.byType(MinionsScreen), findsOneWidget);
    });

    final detailErrors = <String, CortexApiException>{
      '401': const CortexApiException(
        statusCode: 401,
        code: 'unauthorized',
        message: 'Invalid API token',
      ),
      'transport': const CortexApiException(message: 'connection refused'),
      '500': const CortexApiException(
        statusCode: 500,
        code: 'internal_error',
        message: 'Internal Server Error',
      ),
    };
    for (final entry in detailErrors.entries) {
      testWidgets('detail ${entry.key} error shows the message and Try again re-fetches',
          (tester) async {
        final api = FakeCortexApi()..minionDetailError = entry.value;
        await pumpMinionDetail(tester, api);

        expect(find.text('The minion did not load'), findsOneWidget);
        expect(find.text(entry.value.message), findsOneWidget);
        expect(find.text('Try again'), findsOneWidget);
        expect(api.requestedMinions, <String>['laptop-minion']);

        api.minionDetailError = null;
        api.minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          state: 'online',
          lastKnownIp: '10.0.0.9',
        );
        await tester.tap(find.text('Try again'));
        await pumpFrames(tester);
        expect(api.requestedMinions, <String>['laptop-minion', 'laptop-minion']);
        expect(find.text('10.0.0.9'), findsOneWidget);
      });
    }

    testWidgets('refresh action and pull-to-refresh reload the detail', (tester) async {
      final api = FakeCortexApi()
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
          lastKnownIp: '192.168.1.5',
        );
      await pumpMinionDetail(tester, api);
      expect(find.text('192.168.1.5'), findsOneWidget);

      api.minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        state: 'offline',
        lastKnownIp: '10.0.0.9',
      );
      await tester.tap(find.byTooltip('Refresh minion'));
      await pumpFrames(tester);
      expect(api.requestedMinions.length, 2);
      expect(find.text('10.0.0.9'), findsOneWidget);
      expect(find.text('never'), findsOneWidget);

      api.minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        state: 'online',
        lastKnownIp: '10.0.0.10',
      );
      await tester.fling(find.byType(ListView), const Offset(0, 400), 1200);
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      await pumpFrames(tester);
      expect(api.requestedMinions.length, 3);
      expect(find.text('10.0.0.10'), findsOneWidget);
    });

    testWidgets('a failed refresh keeps the visible minion and shows the error banner',
        (tester) async {
      final api = FakeCortexApi()
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
          lastKnownIp: '192.168.1.5',
        );
      await pumpMinionDetail(tester, api);
      expect(find.text('192.168.1.5'), findsOneWidget);

      api.minionDetailError = const CortexApiException(
        statusCode: 500,
        code: 'internal_error',
        message: 'Internal Server Error',
      );
      await tester.tap(find.byTooltip('Refresh minion'));
      await pumpFrames(tester);
      expect(find.text('192.168.1.5'), findsOneWidget);
      expect(find.text('Internal Server Error'), findsOneWidget);
      expect(find.text('Try again'), findsOneWidget);

      api.minionDetailError = null;
      api.minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        minionVersion: '0.2.0',
        state: 'online',
        lastKnownIp: '10.0.0.9',
      );
      await tester.tap(find.text('Try again'));
      await pumpFrames(tester);
      expect(find.text('10.0.0.9'), findsOneWidget);
      expect(find.text('Internal Server Error'), findsNothing);
    });

    testWidgets('detail shows a spinner until the first answer arrives', (tester) async {
      final gate = Completer<Minion>();
      final api = _GatedMinionApi(gate);
      await pumpMinionDetail(tester, api);

      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.text('The minion did not load'), findsNothing);

      gate.complete(
        const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          state: 'online',
          lastKnownIp: '192.168.1.7',
        ),
      );
      await pumpFrames(tester);
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('192.168.1.7'), findsOneWidget);
    });
  });

  group('edge layout and read-only boundary', () {
    testWidgets('long list content fits a 320 dp screen at text scale 2.0', (tester) async {
      final longId = 'laptop-minion-living-room-desk-with-a-very-long-name-that-keeps-going';
      final api = FakeCortexApi()
        ..minions = <Minion>[
          Minion(
            minionId: longId,
            minionType: 'laptop',
            minionVersion: '0.2.0',
            state: 'online',
            lastHeartbeatAt: DateTime.now().subtract(const Duration(minutes: 3)),
          ),
        ];
      await pumpMinionsScreen(
        tester,
        api,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      expect(tester.takeException(), isNull);
      expect(find.text(longId), findsOneWidget);
    });

    testWidgets('long detail content and metadata fit a 320 dp screen at text scale 2.0',
        (tester) async {
      final longId = 'laptop-minion-living-room-desk-with-a-very-long-name';
      final api = FakeCortexApi()
        ..minionDetail = Minion(
          minionId: longId,
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
          registeredAt: DateTime.now().subtract(const Duration(days: 3)),
          lastHeartbeatAt: DateTime.now().subtract(const Duration(minutes: 3)),
          lastKnownIp: '2001:0db8:85a3:0000:0000:8a2e:0370:7334',
          metadata: const <String, dynamic>{
            'note':
                'a very long free-form value that must wrap inside the card instead of spilling past the right edge',
            'sensors': <String>['screen', 'keyboard'],
          },
        );
      await pumpMinionDetail(
        tester,
        api,
        minionId: longId,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      expect(tester.takeException(), isNull);
      await tester.scrollUntilVisible(
        find.textContaining('a very long free-form value'),
        200,
        scrollable: find.byType(Scrollable).first,
      );
      expect(find.textContaining('a very long free-form value'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('list and detail targets are at least 48 dp and labelled', (tester) async {
      final handle = tester.ensureSemantics();
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(
            minionId: 'laptop-minion',
            minionType: 'laptop',
            minionVersion: '0.2.0',
            state: 'online',
          ),
        ]
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          minionVersion: '0.2.0',
          state: 'online',
        );
      await pumpMinionsScreen(tester, api);

      final tileTap = find.descendant(
        of: find.byType(MinionTile),
        matching: find.byType(InkWell),
      );
      expect(tileTap, findsOneWidget);
      expect(
        tester.getSize(tileTap).height,
        greaterThanOrEqualTo(CortexSize.touchTarget),
      );
      expect(
        tester.getSize(find.byTooltip('Refresh minions')).height,
        greaterThanOrEqualTo(CortexSize.touchTarget),
      );
      expect(
        find.bySemanticsLabel(
          RegExp(r'laptop-minion.*laptop.*0\.2\.0.*online'),
        ),
        findsWidgets,
      );

      await tester.tap(find.text('laptop-minion'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);
      expect(
        tester.getSize(find.byTooltip('Refresh minion')).height,
        greaterThanOrEqualTo(CortexSize.touchTarget),
      );
      expect(find.bySemanticsLabel(RegExp('laptop-minion')), findsWidgets);
      handle.dispose();
    });

    testWidgets('neither screen renders a write affordance', (tester) async {
      final api = FakeCortexApi()
        ..minions = const <Minion>[
          Minion(minionId: 'laptop-minion', minionType: 'laptop', state: 'online'),
        ]
        ..minionDetail = const Minion(
          minionId: 'laptop-minion',
          minionType: 'laptop',
          state: 'online',
        );
      await pumpMinionsScreen(tester, api);

      final forbidden = RegExp(
        r'(token|config|create|revoke|edit|delete|push)',
        caseSensitive: false,
      );
      void noWriteControls({required bool hasTiles}) {
        expect(find.byType(FloatingActionButton), findsNothing);
        expect(find.byType(TextField), findsNothing);
        final tappable = <String>[];
        for (final element in find.byType(IconButton).evaluate()) {
          final widget = element.widget as IconButton;
          tappable.add(widget.tooltip ?? '');
        }
        for (final element in find.byType(InkWell).evaluate()) {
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
        for (final element in find.byType(FilledButton).evaluate()) {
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
        if (hasTiles) expect(tappable, isNotEmpty);
        for (final label in tappable) {
          expect(forbidden.hasMatch(label), isFalse, reason: 'write control: $label');
        }
      }

      noWriteControls(hasTiles: true);
      expect(
        find.textContaining('Tokens and config stay in the CLI / admin page'),
        findsOneWidget,
      );

      await tester.tap(find.text('laptop-minion'));
      await pumpTransition(tester);
      await pumpFrames(tester, frames: 6);
      expect(find.byType(MinionDetailScreen), findsOneWidget);
      noWriteControls(hasTiles: false);
    });
  });
}
