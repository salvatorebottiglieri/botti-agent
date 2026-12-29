/// The demo of the read-only minions surface (#256, ticket #270), driven
/// through the public app seams: the real app and the real `HttpCortexApi`
/// over a recording `MockClient` for the read-only boundary and the paired
/// app flow, plus the shared fakes for the screen states.
///
/// Each test names the acceptance criterion it shows so the demo script
/// (`tests/app/demo/mobile-minions.py`) can match them in the output.
library;

import 'dart:async';
import 'dart:convert';

import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/ui/minions_screen.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'support/fakes.dart';
import 'support/minions_harness.dart';

void main() {
  setUpAll(serveTestAssets);

  testWidgets('AC-1 — Status shows the passive Registered minions card, then the list loads rows in order',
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
        ),
        const Minion(minionId: 'phone-minion', minionType: 'phone', state: 'offline'),
      ];
    await pumpMinionsApp(tester, api, size: const Size(420, 1600));
    await openStatusTab(tester);

    expect(find.byType(StatusScreen), findsOneWidget);
    expect(find.text('Registered minions'), findsOneWidget);
    expect(api.listMinionsCalls, 0, reason: 'building Status must not fetch minions');

    await tester.tap(find.text('Registered minions'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 6);

    expect(find.byType(MinionsScreen), findsOneWidget);
    expect(api.listMinionsCalls, 1);
    expect(find.text('laptop-minion'), findsOneWidget);
    expect(find.text('phone-minion'), findsOneWidget);
    expect(find.text('laptop · v0.2.0'), findsOneWidget);
    expect(find.text('phone · version unknown'), findsOneWidget);
    expect(find.text('online'), findsOneWidget);
    expect(find.text('offline'), findsOneWidget);
    expect(find.text('4 min ago'), findsOneWidget);
    expect(find.text('never'), findsOneWidget);
    expect(
      tester.getTopLeft(find.text('laptop-minion')).dy,
      lessThan(tester.getTopLeft(find.text('phone-minion')).dy),
      reason: 'rows keep the server order',
    );
  });

  testWidgets('AC-2 — the detail renders fields, nulls and metadata, with 404, errors and refresh',
      (tester) async {
    final now = DateTime.now();
    final fullApi = FakeCortexApi()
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
    await pumpMinionDetail(tester, fullApi);

    expect(find.text('IDENTITY'), findsOneWidget);
    expect(find.text('TIMELINE'), findsOneWidget);
    expect(find.text('METADATA'), findsOneWidget);
    expect(find.text('online'), findsWidgets);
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

    final nullApi = FakeCortexApi()
      ..minionDetail = const Minion(
        minionId: 'phone-minion',
        minionType: 'phone',
        state: 'offline',
      );
    await pumpMinionDetail(tester, nullApi, minionId: 'phone-minion');
    expect(find.text('unknown'), findsNWidgets(3));
    expect(find.text('never'), findsOneWidget);
    expect(find.text('METADATA'), findsNothing);
    expect(find.text('offline'), findsWidgets);

    final missingApi = FakeCortexApi()
      ..minions = const <Minion>[
        Minion(minionId: 'gone-minion', minionType: 'phone', state: 'offline'),
      ]
      ..minionDetailError = const CortexApiException(
        statusCode: 404,
        code: 'not_found',
        message: 'Minion not found',
      );
    await pumpMinionsScreen(tester, missingApi);
    await tester.tap(find.text('gone-minion'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 6);
    expect(find.text('Minion not found'), findsOneWidget);
    expect(find.text('This minion is no longer registered with Cortex.'), findsOneWidget);
    expect(find.text('Back to the list'), findsOneWidget);
    await tester.tap(find.text('Back to the list'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 6);
    expect(find.byType(MinionDetailScreen), findsNothing);
    expect(find.byType(MinionsScreen), findsOneWidget);

    for (final entry in minionErrorFixtures) {
      final error = entry.error;
      final api = FakeCortexApi()..minionDetailError = error;
      await pumpMinionDetail(tester, api);
      expect(find.text('The minion did not load'), findsOneWidget);
      expect(find.text(error.message), findsOneWidget);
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
    }

    final refreshApi = FakeCortexApi()
      ..minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        minionVersion: '0.2.0',
        state: 'online',
        lastKnownIp: '192.168.1.5',
      );
    await pumpMinionDetail(tester, refreshApi);
    expect(find.text('192.168.1.5'), findsOneWidget);
    refreshApi.minionDetail = const Minion(
      minionId: 'laptop-minion',
      minionType: 'laptop',
      state: 'offline',
      lastKnownIp: '10.0.0.9',
    );
    await tester.tap(find.byTooltip('Refresh minion'));
    await pumpFrames(tester);
    expect(refreshApi.requestedMinions.length, 2);
    expect(find.text('10.0.0.9'), findsOneWidget);
    expect(find.text('never'), findsOneWidget);
  });

  testWidgets('AC-3 — the list shows loading, empty, error and refresh, and 320 dp text scale 2 fits',
      (tester) async {
    final gate = Completer<List<Minion>>();
    final gated = GatedListApi(gate);
    await pumpMinionsScreen(tester, gated);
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

    final emptyApi = FakeCortexApi();
    await pumpMinionsScreen(tester, emptyApi);
    expect(find.text('No minions registered'), findsOneWidget);
    expect(
      find.textContaining('A minion appears here once Cortex has a registration for it'),
      findsOneWidget,
    );
    expect(find.text('Try again'), findsOneWidget);
    expect(emptyApi.listMinionsCalls, 1);
    emptyApi.minions = const <Minion>[
      Minion(minionId: 'card-minion', minionType: 'card', state: 'online'),
    ];
    await tester.tap(find.text('Try again'));
    await pumpFrames(tester);
    expect(emptyApi.listMinionsCalls, 2);
    expect(find.text('card-minion'), findsOneWidget);

    for (final entry in minionErrorFixtures) {
      final error = entry.error;
      final api = FakeCortexApi()..minionsError = error;
      await pumpMinionsScreen(tester, api);
      expect(find.text('The minion list did not load'), findsOneWidget);
      expect(find.text(error.message), findsOneWidget);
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
    }

    final refreshApi = FakeCortexApi()
      ..minions = const <Minion>[
        Minion(minionId: 'first-minion', minionType: 'laptop', state: 'online'),
      ];
    await pumpMinionsScreen(tester, refreshApi);
    expect(refreshApi.listMinionsCalls, 1);
    refreshApi.minions = const <Minion>[
      Minion(minionId: 'second-minion', minionType: 'laptop', state: 'online'),
    ];
    await tester.tap(find.byTooltip('Refresh minions'));
    await pumpFrames(tester);
    expect(refreshApi.listMinionsCalls, 2);
    expect(find.text('second-minion'), findsOneWidget);
    refreshApi.minions = const <Minion>[
      Minion(minionId: 'third-minion', minionType: 'laptop', state: 'online'),
    ];
    await tester.fling(find.byType(ListView), const Offset(0, 400), 1200);
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    await pumpFrames(tester);
    expect(refreshApi.listMinionsCalls, 3);
    expect(find.text('third-minion'), findsOneWidget);

    final longId = 'laptop-minion-living-room-desk-with-a-very-long-name-that-keeps-going';
    final edgeApi = FakeCortexApi()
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
      edgeApi,
      size: const Size(320, 640),
      textScale: 2.0,
    );
    expect(tester.takeException(), isNull);
    expect(find.text(longId), findsOneWidget);

    final longDetailId = 'laptop-minion-living-room-desk-with-a-very-long-name';
    final edgeDetailApi = FakeCortexApi()
      ..minionDetail = Minion(
        minionId: longDetailId,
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
      edgeDetailApi,
      minionId: longDetailId,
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

  testWidgets('AC-4 — every minions request is a GET under /admin/minions and no write control exists',
      (tester) async {
    final recorded = <http.Request>[];
    final client = MockClient((request) async {
      recorded.add(request);
      if (request.url.path.endsWith('/admin/minions')) {
        return http.Response(jsonEncode(<Object?>[]), 200);
      }
      return http.Response(
        jsonEncode(<String, Object?>{
          'minion_id': 'a b/c',
          'minion_type': 'phone',
          'state': 'offline',
        }),
        200,
      );
    });
    final api = HttpCortexApi(
      baseUrl: 'https://cortex.example.test/cortex/',
      token: 'ctx_read_only',
      client: client,
    );
    addTearDown(api.close);

    await api.listMinions();
    await api.getMinion('a b/c');

    expect(
      recorded.map((request) => '${request.method} ${request.url}').toList(),
      <String>[
        'GET https://cortex.example.test/cortex/admin/minions',
        'GET https://cortex.example.test/cortex/admin/minions/a%20b%2Fc',
      ],
    );
    expect(recorded.every((request) => request.method == 'GET'), isTrue);
    expect(
      recorded.every((request) => request.url.path.startsWith('/cortex/admin/minions')),
      isTrue,
    );
    expect(
      recorded.every(
        (request) => !RegExp(r'/(token|config)(/|$)').hasMatch(request.url.path),
      ),
      isTrue,
    );
    expect(
      recorded.every((request) => request.headers['authorization'] == 'Bearer ctx_read_only'),
      isTrue,
    );

    final fake = FakeCortexApi()
      ..minions = const <Minion>[
        Minion(minionId: 'laptop-minion', minionType: 'laptop', state: 'online'),
      ]
      ..minionDetail = const Minion(
        minionId: 'laptop-minion',
        minionType: 'laptop',
        state: 'online',
      );
    await pumpMinionsScreen(tester, fake);
    expectNoWriteControls(hasTiles: true);
    await tester.tap(find.text('laptop-minion'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 6);
    expect(find.byType(MinionDetailScreen), findsOneWidget);
    expectNoWriteControls(hasTiles: false);
  });

  testWidgets('AC-7 — the paired app flows Status to Minions to detail to refresh through two GET routes',
      (tester) async {
    final recorded = <http.Request>[];
    final now = DateTime.now().toUtc();
    Map<String, Object?> row() => <String, Object?>{
          'id': 'uuid-1',
          'minion_id': 'laptop-minion',
          'minion_type': 'laptop',
          'minion_version': '0.2.0',
          'state': 'online',
          'registered_at': now.subtract(const Duration(days: 1)).toIso8601String(),
          'last_heartbeat_at': now.subtract(const Duration(minutes: 2)).toIso8601String(),
          'last_known_ip': '192.168.1.5',
          'metadata': <String, Object?>{'host': 'laptop'},
        };
    final client = MockClient((request) async {
      recorded.add(request);
      final path = request.url.path;
      if (path == '/health') {
        return http.Response(
          jsonEncode(<String, Object?>{
            'status': 'healthy',
            'components': <String, Object?>{},
            'version': '0.1.0',
          }),
          200,
        );
      }
      if (path == '/sessions' || path == '/goals') {
        return http.Response('[]', 200);
      }
      if (path == '/admin/minions') {
        return http.Response(jsonEncode(<Object?>[row()]), 200);
      }
      if (path == '/admin/minions/laptop-minion') {
        return http.Response(jsonEncode(row()), 200);
      }
      return http.Response(
        jsonEncode(<String, Object?>{
          'detail': <String, Object?>{'error': 'not_found', 'detail': 'not found'},
        }),
        404,
      );
    });
    final api = HttpCortexApi(
      baseUrl: minionsPairing.baseUrl,
      token: minionsPairing.token,
      client: client,
    );
    addTearDown(api.close);

    await pumpMinionsApp(tester, api, size: const Size(420, 1600));
    await openStatusTab(tester);
    expect(find.text('Registered minions'), findsOneWidget);
    expect(
      recorded.where((request) => request.url.path.startsWith('/admin/minions')),
      isEmpty,
      reason: 'building Status issues no minions request',
    );

    await tester.tap(find.text('Registered minions'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 8);
    expect(find.byType(MinionsScreen), findsOneWidget);
    expect(find.text('laptop-minion'), findsOneWidget);

    await tester.tap(find.text('laptop-minion'));
    await pumpTransition(tester);
    await pumpFrames(tester, frames: 8);
    expect(find.byType(MinionDetailScreen), findsOneWidget);
    expect(find.text('192.168.1.5'), findsOneWidget);

    await tester.tap(find.byTooltip('Refresh minion'));
    await pumpFrames(tester, frames: 8);
    expect(find.text('192.168.1.5'), findsOneWidget);

    final minionRequests = recorded
        .where((request) => request.url.path.startsWith('/admin/minions'))
        .map((request) => '${request.method} ${request.url}')
        .toList();
    expect(minionRequests, <String>[
      'GET http://10.0.2.2:8000/admin/minions',
      'GET http://10.0.2.2:8000/admin/minions/laptop-minion',
      'GET http://10.0.2.2:8000/admin/minions/laptop-minion',
    ]);
    expect(recorded.every((request) => request.method == 'GET'), isTrue);
    expect(
      recorded.every(
        (request) => !RegExp(r'/(token|config)(/|$)').hasMatch(request.url.path),
      ),
      isTrue,
    );
    expect(
      recorded.every((request) => request.url.path == '/health' ||
          request.url.path == '/sessions' ||
          request.url.path == '/goals' ||
          request.url.path.startsWith('/admin/minions')),
      isTrue,
      reason: 'no other route is called',
    );
  });
}
