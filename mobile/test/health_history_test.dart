/// Per-component health history: the in-memory sample buffer, the trend
/// derivation, the Status captions and the provider wiring.
library;

import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/state/health_history.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/format.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

final DateTime _at = DateTime.utc(2026, 12, 28, 12, 30);

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

/// A fake API whose health route can be told to fail.
class _FlakyHealthApi extends FakeCortexApi {
  _FlakyHealthApi({super.healthResponse});

  bool failHealth = false;

  @override
  Future<Health> health() async {
    if (failHealth) {
      throw const CortexApiException(message: 'health unreachable');
    }
    return super.health();
  }
}

/// Pump the Status screen with fake seams and a chosen theme, viewport and
/// text scale.
Future<void> _pumpStatusScreen(
  WidgetTester tester, {
  required FakeCortexApi api,
  ThemeMode mode = ThemeMode.dark,
  Size size = const Size(420, 1400),
  double textScale = 1.0,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(api),
        notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
        pushSubscriptionStoreProvider.overrideWithValue(
          MemoryPushSubscriptionStore(rationaleShown: true),
        ),
      ],
      child: MaterialApp(
        theme: CortexTheme.light(),
        darkTheme: CortexTheme.dark(),
        themeMode: mode,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: const StatusScreen(),
      ),
    ),
  );
  await pumpFrames(tester, frames: 8);
}

const Health _emptyHealth = Health(
  status: 'healthy',
  components: <String, HealthComponent>{},
  version: '0.1.0',
);

Health _healthOf(Map<String, HealthComponent> components) {
  return Health(status: 'healthy', components: components, version: '0.1.0');
}

HealthComponent _component(String name, String status, [double? latencyMs]) {
  return HealthComponent(name: name, status: status, latencyMs: latencyMs);
}

HealthSample _sample(String status, {double? latencyMs}) {
  return HealthSample(status: status, latencyMs: latencyMs, observedAt: _at);
}

HealthHistory _withSamples(List<HealthSample> samples, {String name = 'database'}) {
  return HealthHistory(<String, List<HealthSample>>{name: samples});
}

void main() {
  setUpAll(serveTestAssets);

  group('CortexHealthHistory constants', () {
    test('capacity and latency threshold are the named constants', () {
      expect(CortexHealthHistory.capacity, 12);
      expect(CortexHealthHistory.minLatencyDeltaMs, 0.5);
    });
  });

  group('HealthHistory.record', () {
    test('appends one sample per named component with status, latency and time', () {
      final next = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.2),
          'mqtt': _component('mqtt', 'unknown'),
        }),
        observedAt: _at,
      );

      final database = next.samplesFor('database');
      expect(database, hasLength(1));
      expect(database.single.status, 'healthy');
      expect(database.single.latencyMs, 3.2);
      expect(database.single.observedAt, _at);

      final mqtt = next.samplesFor('mqtt');
      expect(mqtt, hasLength(1));
      expect(mqtt.single.status, 'unknown');
      expect(mqtt.single.latencyMs, isNull);
      expect(mqtt.single.observedAt, _at);

      expect(next.samplesFor('missing'), isEmpty);
    });

    test('keys the sample by the component name, not the map key', () {
      final next = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'wire-key': _component('database', 'healthy', 1.0),
        }),
        observedAt: _at,
      );

      expect(next.samplesFor('database'), hasLength(1));
      expect(next.samplesFor('wire-key'), isEmpty);
    });

    test('defaults observedAt to the clock when no time is passed', () {
      final before = DateTime.now();
      final next = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{'database': _component('database', 'healthy')}),
      );
      final after = DateTime.now();

      final observedAt = next.samplesFor('database').single.observedAt;
      expect(observedAt.isBefore(before), isFalse);
      expect(observedAt.isAfter(after), isFalse);
    });

    test('caps each component list at 12 samples, dropping the oldest', () {
      var history = const HealthHistory();
      for (var i = 0; i < 13; i++) {
        history = history.record(
          _healthOf(<String, HealthComponent>{
            'database': _component('database', 'healthy', i.toDouble()),
          }),
          observedAt: _at.add(Duration(minutes: i)),
        );
      }

      final samples = history.samplesFor('database');
      expect(samples, hasLength(CortexHealthHistory.capacity));
      expect(samples.first.latencyMs, 1.0);
      expect(samples.last.latencyMs, 12.0);
    });

    test('keeps a missing component list unchanged when the answer omits it', () {
      final first = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.0),
          'llm': _component('llm', 'healthy', 1.0),
        }),
        observedAt: _at,
      );
      final next = first.record(
        _healthOf(<String, HealthComponent>{
          'llm': _component('llm', 'healthy', 2.0),
        }),
        observedAt: _at.add(const Duration(minutes: 1)),
      );

      expect(next.samplesFor('database'), hasLength(1));
      expect(next.samplesFor('database').single.latencyMs, 3.0);
      expect(next.samplesFor('llm'), hasLength(2));
      expect(next.samplesFor('llm').last.latencyMs, 2.0);
    });

    test('returns the same history when the answer has no components', () {
      final before = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.0),
        }),
        observedAt: _at,
      );

      final after = before.record(_emptyHealth, observedAt: _at);

      expect(identical(after, before), isTrue);
      expect(after.samplesFor('database'), hasLength(1));
    });

    test('never mutates the previous history or its lists', () {
      final first = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.0),
        }),
        observedAt: _at,
      );
      final firstList = first.samplesFor('database');
      final firstSample = firstList.single;

      final second = first.record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'unhealthy', 4.0),
        }),
        observedAt: _at.add(const Duration(minutes: 1)),
      );

      expect(firstList, hasLength(1));
      expect(first.samplesFor('database'), hasLength(1));
      expect(first.samplesFor('database').single, same(firstSample));
      expect(second.samplesFor('database'), hasLength(2));
      expect(second.samplesFor('database').first, same(firstSample));
    });

    test('isolates each component name in its own list', () {
      var history = const HealthHistory();
      history = history.record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.0),
          'llm': _component('llm', 'healthy', 1.0),
        }),
        observedAt: _at,
      );
      history = history.record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'unhealthy', 9.0),
        }),
        observedAt: _at.add(const Duration(minutes: 1)),
      );

      expect(history.samplesFor('database'), hasLength(2));
      expect(history.samplesFor('database').last.status, 'unhealthy');
      expect(history.samplesFor('llm'), hasLength(1));
      expect(history.samplesFor('llm').single.status, 'healthy');
      expect(history.samplesFor('other'), isEmpty);
    });
  });

  group('HealthHistory.clear', () {
    test('returns an empty history and leaves the original intact', () {
      final history = const HealthHistory().record(
        _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.0),
        }),
        observedAt: _at,
      );

      final cleared = history.clear();

      expect(cleared.samplesFor('database'), isEmpty);
      expect(cleared.trendFor('database'), isNull);
      expect(history.samplesFor('database'), hasLength(1));
    });

    test('is idempotent on an already empty history', () {
      const empty = HealthHistory();
      final first = empty.clear();
      final second = first.clear();

      expect(first.samplesFor('database'), isEmpty);
      expect(second.samplesFor('database'), isEmpty);
      expect(empty.samplesFor('database'), isEmpty);
    });
  });

  group('HealthHistory.trendFor', () {
    test('returns null with fewer than two samples or an unknown name', () {
      expect(const HealthHistory().trendFor('database'), isNull);

      final one = _withSamples(<HealthSample>[_sample('healthy', latencyMs: 3)]);
      expect(one.trendFor('database'), isNull);
      expect(one.trendFor('other'), isNull);
    });

    test('reports the check count and latest status when all statuses match', () {
      final history = _withSamples(<HealthSample>[
        _sample('healthy'),
        _sample('healthy'),
        _sample('healthy'),
        _sample('healthy'),
        _sample('healthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.checks, 5);
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, isNull);
      expect(trend.previousStatus, isNull);
      expect(trend.latencyDeltaMs, isNull);
      expect(trend.latencyTrend, isNull);
    });

    test('finds a change against the previous check as one check ago', () {
      final history = _withSamples(<HealthSample>[
        _sample('unhealthy'),
        _sample('healthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, 1);
      expect(trend.previousStatus, 'unhealthy');
    });

    test('scans older transitions and reports how many checks ago it was', () {
      final history = _withSamples(<HealthSample>[
        _sample('healthy'),
        _sample('unhealthy'),
        _sample('healthy'),
        _sample('healthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, 2);
      expect(trend.previousStatus, 'unhealthy');
    });

    test('picks the latest transition when several are buffered', () {
      final history = _withSamples(<HealthSample>[
        _sample('unhealthy'),
        _sample('healthy'),
        _sample('healthy'),
        _sample('healthy'),
        _sample('unhealthy'),
        _sample('unhealthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'unhealthy');
      expect(trend.lastChangeAgo, 2);
      expect(trend.previousStatus, 'healthy');
    });

    test('reports a faster latency delta against the previous check', () {
      final history = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10),
        _sample('healthy', latencyMs: 7),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(-3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.faster);
    });

    test('reports a slower latency delta against the previous check', () {
      final history = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 7),
        _sample('healthy', latencyMs: 10),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.slower);
    });

    test('uses only the latest two samples for the latency delta', () {
      final history = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 100),
        _sample('healthy', latencyMs: 10),
        _sample('healthy', latencyMs: 7),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(-3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.faster);
    });

    test('treats a sub-half-millisecond movement as unchanged', () {
      final slower = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10),
        _sample('healthy', latencyMs: 10.49),
      ]).trendFor('database')!;
      expect(slower.latencyDeltaMs, closeTo(0.49, 1e-9));
      expect(slower.latencyTrend, LatencyTrend.unchanged);

      final faster = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10.49),
        _sample('healthy', latencyMs: 10),
      ]).trendFor('database')!;
      expect(faster.latencyDeltaMs, closeTo(-0.49, 1e-9));
      expect(faster.latencyTrend, LatencyTrend.unchanged);
    });

    test('treats exactly half a millisecond as faster or slower, not unchanged', () {
      final faster = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10.5),
        _sample('healthy', latencyMs: 10),
      ]).trendFor('database')!;
      expect(faster.latencyDeltaMs, closeTo(-0.5, 1e-9));
      expect(faster.latencyTrend, LatencyTrend.faster);

      final slower = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10),
        _sample('healthy', latencyMs: 10.5),
      ]).trendFor('database')!;
      expect(slower.latencyDeltaMs, closeTo(0.5, 1e-9));
      expect(slower.latencyTrend, LatencyTrend.slower);
    });

    test('omits the latency trend when either of the last two samples lacks latency', () {
      final latestMissing = _withSamples(<HealthSample>[
        _sample('healthy', latencyMs: 10),
        _sample('healthy'),
      ]).trendFor('database')!;
      expect(latestMissing.latencyDeltaMs, isNull);
      expect(latestMissing.latencyTrend, isNull);
      expect(latestMissing.checks, 2);
      expect(latestMissing.status, 'healthy');

      final previousMissing = _withSamples(<HealthSample>[
        _sample('healthy'),
        _sample('healthy', latencyMs: 10),
      ]).trendFor('database')!;
      expect(previousMissing.latencyDeltaMs, isNull);
      expect(previousMissing.latencyTrend, isNull);
    });
  });

  group('trendCaption', () {
    test('stable status uses the check count with singular and plural', () {
      expect(
        trendCaption(const ComponentTrend(checks: 5, status: 'healthy')),
        'stable healthy for 5 checks',
      );
      expect(
        trendCaption(const ComponentTrend(checks: 1, status: 'healthy')),
        'stable healthy for 1 check',
      );
    });

    test('last change names the previous and current status with one check ago', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 2,
            status: 'healthy',
            lastChangeAgo: 1,
            previousStatus: 'unhealthy',
          ),
        ),
        'last change: unhealthy → healthy, 1 check ago',
      );
    });

    test('last change uses checks ago when older than one check', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 5,
            status: 'healthy',
            lastChangeAgo: 3,
            previousStatus: 'unhealthy',
          ),
        ),
        'last change: unhealthy → healthy, 3 checks ago',
      );
    });

    test('appends a faster delta formatted with the duration helper', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 2,
            status: 'healthy',
            latencyDeltaMs: -3,
            latencyTrend: LatencyTrend.faster,
          ),
        ),
        'stable healthy for 2 checks · 3 ms faster',
      );
    });

    test('appends a slower delta formatted with the duration helper', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 5,
            status: 'healthy',
            lastChangeAgo: 1,
            previousStatus: 'unhealthy',
            latencyDeltaMs: 38,
            latencyTrend: LatencyTrend.slower,
          ),
        ),
        'last change: unhealthy → healthy, 1 check ago · 38 ms slower',
      );
    });

    test('renders unchanged literally without a duration', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 12,
            status: 'healthy',
            latencyDeltaMs: 0.2,
            latencyTrend: LatencyTrend.unchanged,
          ),
        ),
        'stable healthy for 12 checks · unchanged',
      );
    });

    test('formats second-scale deltas through formatDuration', () {
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 2,
            status: 'healthy',
            latencyDeltaMs: -1200,
            latencyTrend: LatencyTrend.faster,
          ),
        ),
        'stable healthy for 2 checks · 1.2 s faster',
      );
    });

    test('omits the latency suffix when delta or trend is missing', () {
      expect(
        trendCaption(const ComponentTrend(checks: 2, status: 'healthy')),
        'stable healthy for 2 checks',
      );
      expect(
        trendCaption(
          const ComponentTrend(checks: 2, status: 'healthy', latencyDeltaMs: 3),
        ),
        'stable healthy for 2 checks',
      );
      expect(
        trendCaption(
          const ComponentTrend(
            checks: 2,
            status: 'healthy',
            latencyTrend: LatencyTrend.faster,
          ),
        ),
        'stable healthy for 2 checks',
      );
    });
  });

  group('health history providers', () {
    test('healthHistoryProvider starts empty and records or clears through its controller', () {
      final container = ProviderContainer.test();

      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);

      container.read(healthHistoryProvider.notifier).record(
            _healthOf(<String, HealthComponent>{
              'database': _component('database', 'healthy', 3.0),
            }),
            observedAt: _at,
          );
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      container.read(healthHistoryProvider.notifier).record(
            _healthOf(<String, HealthComponent>{
              'database': _component('database', 'healthy', 5.0),
            }),
            observedAt: _at.add(const Duration(minutes: 1)),
          );
      final trend = container.read(healthHistoryProvider).trendFor('database');
      expect(trend, isNotNull);
      expect(trend!.checks, 2);
      expect(trend.latencyTrend, LatencyTrend.slower);

      container.read(healthHistoryProvider.notifier).clear();
      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
    });

    test('HealthController.build records a sample for every component of a successful answer', () async {
      final api = FakeCortexApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.2),
          'llm': _component('llm', 'healthy', 0.4),
          'mqtt': _component('mqtt', 'unknown'),
        }),
      );
      final container = ProviderContainer.test(
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      final health = await container.read(healthProvider.future);
      expect(health.components, hasLength(3));

      final history = container.read(healthHistoryProvider);
      final database = history.samplesFor('database').single;
      expect(database.status, 'healthy');
      expect(database.latencyMs, 3.2);
      expect(history.samplesFor('llm').single.latencyMs, 0.4);
      expect(history.samplesFor('mqtt').single.status, 'unknown');
      expect(history.samplesFor('mqtt').single.latencyMs, isNull);
    });

    test('HealthController.refresh appends a sample on a successful answer', () async {
      final api = FakeCortexApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.2),
        }),
      );
      final container = ProviderContainer.test(
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      await container.read(healthProvider.future);
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      api.healthResponse = _healthOf(<String, HealthComponent>{
        'database': _component('database', 'healthy', 4.2),
      });
      await container.read(healthProvider.notifier).refresh();

      final history = container.read(healthHistoryProvider);
      expect(history.samplesFor('database'), hasLength(2));
      final trend = history.trendFor('database')!;
      expect(trend.checks, 2);
      expect(trend.status, 'healthy');
      expect(trend.latencyDeltaMs, closeTo(1.0, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.slower);
    });

    test('a failed refresh appends nothing and preserves the prior history', () async {
      final api = _FlakyHealthApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 3.2),
        }),
      );
      final container = ProviderContainer.test(
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      await container.read(healthProvider.future);
      final before = container.read(healthHistoryProvider).samplesFor('database');
      expect(before, hasLength(1));
      final priorSample = before.single;

      api.failHealth = true;
      await container.read(healthProvider.notifier).refresh();
      expect(container.read(healthProvider).hasError, isTrue);

      final after = container.read(healthHistoryProvider).samplesFor('database');
      expect(after, hasLength(1));
      expect(after.single, same(priorSample));
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
    });

    test('a failed initial answer records no sample', () async {
      final api = _FlakyHealthApi()..failHealth = true;
      final container = ProviderContainer.test(
        // The initial build failure must surface immediately instead of the
        // default Riverpod retry loop (refresh failures are guarded and do not
        // retry).
        retry: (_, _) => null,
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      await expectLater(
        container.read(healthProvider.future),
        throwsA(isA<CortexApiException>()),
      );
      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
    });

    test('a fail-then-recover refresh keeps the earlier sample and shows the trend', () async {
      final api = _FlakyHealthApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'unhealthy', 10.0),
        }),
      );
      final container = ProviderContainer.test(
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      await container.read(healthProvider.future);
      api.failHealth = true;
      await container.read(healthProvider.notifier).refresh();
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      api.failHealth = false;
      api.healthResponse = _healthOf(<String, HealthComponent>{
        'database': _component('database', 'healthy', 12.0),
      });
      await container.read(healthProvider.notifier).refresh();

      final history = container.read(healthHistoryProvider);
      expect(history.samplesFor('database'), hasLength(2));
      expect(history.samplesFor('database').first.latencyMs, 10.0);
      final trend = history.trendFor('database')!;
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, 1);
      expect(trend.previousStatus, 'unhealthy');
      expect(trend.latencyTrend, LatencyTrend.slower);
    });

    test('PairingController.save clears the component history and keeps the pairing', () async {
      final pairingStore = MemoryPairingStore();
      final registrar = FakePushEndpointRegistrar();
      addTearDown(registrar.dispose);
      final container = ProviderContainer.test(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(pairingStore),
          cortexApiProvider.overrideWithValue(FakeCortexApi()),
          notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
          pushEndpointRegistrarProvider.overrideWithValue(registrar),
          pushSubscriptionStoreProvider.overrideWithValue(MemoryPushSubscriptionStore()),
        ],
      );

      container.read(healthHistoryProvider.notifier).record(
            _healthOf(<String, HealthComponent>{
              'database': _component('database', 'healthy', 3.0),
            }),
            observedAt: _at,
          );
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      await container.read(pairingProvider.notifier).save(_pairing);

      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
      expect(pairingStore.pairing?.baseUrl, _pairing.baseUrl);
      expect(pairingStore.pairing?.token, _pairing.token);
      expect(container.read(pairingProvider).value?.baseUrl, _pairing.baseUrl);
    });

    test('PairingController.unpair clears the component history and the pairing', () async {
      final pairingStore = MemoryPairingStore(_pairing);
      final registrar = FakePushEndpointRegistrar();
      addTearDown(registrar.dispose);
      final container = ProviderContainer.test(
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(pairingStore),
          cortexApiProvider.overrideWithValue(FakeCortexApi()),
          notificationGatewayProvider.overrideWithValue(FakeNotificationGateway()),
          pushEndpointRegistrarProvider.overrideWithValue(registrar),
          pushSubscriptionStoreProvider.overrideWithValue(MemoryPushSubscriptionStore()),
        ],
      );

      await container.read(pairingProvider.future);
      expect(container.read(pairingProvider).value, isNotNull);
      container.read(healthHistoryProvider.notifier).record(
            _healthOf(<String, HealthComponent>{
              'database': _component('database', 'healthy', 3.0),
            }),
            observedAt: _at,
          );
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      await container.read(pairingProvider.notifier).unpair();

      expect(pairingStore.pairing, isNull);
      expect(container.read(pairingProvider).value, isNull);
      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
    });
  });

  group('Status history captions', () {
    testWidgets('no caption is shown with fewer than two samples', (tester) async {
      final api = FakeCortexApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 2.5),
        }),
      );

      await _pumpStatusScreen(tester, api: api);

      expect(find.byType(ComponentRow), findsOneWidget);
      expect(
        find.descendant(
          of: find.byType(ComponentRow),
          matching: find.textContaining('stable '),
        ),
        findsNothing,
      );
      expect(
        find.descendant(
          of: find.byType(ComponentRow),
          matching: find.textContaining('last change:'),
        ),
        findsNothing,
      );
    });

    testWidgets('the caption appears after refresh with two samples', (tester) async {
      final api = FakeCortexApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'healthy', 2.5),
        }),
      );

      await _pumpStatusScreen(tester, api: api);
      expect(find.text('stable healthy for 2 checks · unchanged'), findsNothing);

      await tester.tap(find.byTooltip('Refresh health'));
      await pumpFrames(tester, frames: 8);

      expect(find.text('stable healthy for 2 checks · unchanged'), findsOneWidget);
    });

    testWidgets('a failed refresh preserves history and recovery shows the trend', (tester) async {
      final api = _FlakyHealthApi(
        healthResponse: _healthOf(<String, HealthComponent>{
          'database': _component('database', 'unhealthy', 10.0),
        }),
      );

      await _pumpStatusScreen(tester, api: api);
      expect(
        find.descendant(
          of: find.byType(ComponentRow),
          matching: find.textContaining('last change:'),
        ),
        findsNothing,
      );

      api.failHealth = true;
      await tester.tap(find.byTooltip('Refresh health'));
      await pumpFrames(tester, frames: 8);
      expect(find.text('Your Cortex did not answer'), findsOneWidget);
      final container = ProviderScope.containerOf(tester.element(find.byType(StatusScreen)));
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      api.failHealth = false;
      api.healthResponse = _healthOf(<String, HealthComponent>{
        'database': _component('database', 'healthy', 12.0),
      });
      await tester.tap(find.text('Try again'));
      await pumpFrames(tester, frames: 8);

      expect(
        find.text('last change: unhealthy → healthy, 1 check ago · 2 ms slower'),
        findsOneWidget,
      );
    });

    for (final mode in <ThemeMode>[ThemeMode.dark, ThemeMode.light]) {
      testWidgets(
          'long component name and caption wrap at 320 dp and 2.0x text in ${mode.name}',
          (tester) async {
        final api = FakeCortexApi(
          healthResponse: _healthOf(<String, HealthComponent>{
            'host_access_sidecar_gateway': _component(
              'host_access_sidecar_gateway',
              'unhealthy',
              1320,
            ),
          }),
        );

        await _pumpStatusScreen(
          tester,
          api: api,
          mode: mode,
          size: const Size(320, 3000),
          textScale: 2.0,
        );

        api.healthResponse = _healthOf(<String, HealthComponent>{
          'host_access_sidecar_gateway': _component(
            'host_access_sidecar_gateway',
            'healthy',
            1320,
          ),
        });
        await tester.tap(find.byTooltip('Refresh health'));
        await pumpFrames(tester, frames: 8);

        api.healthResponse = _healthOf(<String, HealthComponent>{
          'host_access_sidecar_gateway': _component(
            'host_access_sidecar_gateway',
            'healthy',
            1200,
          ),
        });
        await tester.tap(find.byTooltip('Refresh health'));
        await pumpFrames(tester, frames: 8);

        expect(tester.takeException(), isNull);
        expect(find.text('host_access_sidecar_gateway'), findsOneWidget);
        expect(
          find.text('last change: unhealthy → healthy, 2 checks ago · 120 ms faster'),
          findsOneWidget,
        );
        expect(find.text('1.2 s'), findsOneWidget);
      });
    }
  });
}
