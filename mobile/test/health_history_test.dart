/// Per-component health history: the in-memory sample buffer, the trend
/// derivation, the Status captions and the provider wiring.
library;

import 'package:cortex_mobile/src/api/cortex_api.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/platform/notifications.dart';
import 'package:cortex_mobile/src/platform/unified_push.dart';
import 'package:cortex_mobile/src/state/health_history.dart';
import 'package:cortex_mobile/src/state/notification_center.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/ui/format.dart';
import 'package:cortex_mobile/src/ui/status_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Health _emptyHealth = Health(
  status: 'healthy',
  components: <String, HealthComponent>{},
  version: '0.1.0',
);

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
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.2),
          'mqtt': componentOf('mqtt', 'unknown'),
        }),
        observedAt: testObservedAt,
      );

      final database = next.samplesFor('database');
      expect(database, hasLength(1));
      expect(database.single.status, 'healthy');
      expect(database.single.latencyMs, 3.2);
      expect(database.single.observedAt, testObservedAt);

      final mqtt = next.samplesFor('mqtt');
      expect(mqtt, hasLength(1));
      expect(mqtt.single.status, 'unknown');
      expect(mqtt.single.latencyMs, isNull);
      expect(mqtt.single.observedAt, testObservedAt);

      expect(next.samplesFor('missing'), isEmpty);
    });

    test('keys the sample by the component name, not the map key', () {
      final next = const HealthHistory().record(
        healthOf(<String, HealthComponent>{
          'wire-key': componentOf('database', 'healthy', 1.0),
        }),
        observedAt: testObservedAt,
      );

      expect(next.samplesFor('database'), hasLength(1));
      expect(next.samplesFor('wire-key'), isEmpty);
    });

    test('defaults observedAt to the clock when no time is passed', () {
      final before = DateTime.now();
      final next = const HealthHistory().record(
        healthOf(<String, HealthComponent>{'database': componentOf('database', 'healthy')}),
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
          healthOf(<String, HealthComponent>{
            'database': componentOf('database', 'healthy', i.toDouble()),
          }),
          observedAt: testObservedAt.add(Duration(minutes: i)),
        );
      }

      final samples = history.samplesFor('database');
      expect(samples, hasLength(CortexHealthHistory.capacity));
      expect(samples.first.latencyMs, 1.0);
      expect(samples.last.latencyMs, 12.0);
    });

    test('keeps a missing component list unchanged when the answer omits it', () {
      final first = const HealthHistory().record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.0),
          'llm': componentOf('llm', 'healthy', 1.0),
        }),
        observedAt: testObservedAt,
      );
      final next = first.record(
        healthOf(<String, HealthComponent>{
          'llm': componentOf('llm', 'healthy', 2.0),
        }),
        observedAt: testObservedAt.add(const Duration(minutes: 1)),
      );

      expect(next.samplesFor('database'), hasLength(1));
      expect(next.samplesFor('database').single.latencyMs, 3.0);
      expect(next.samplesFor('llm'), hasLength(2));
      expect(next.samplesFor('llm').last.latencyMs, 2.0);
    });

    test('returns the same history when the answer has no components', () {
      final before = const HealthHistory().record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.0),
        }),
        observedAt: testObservedAt,
      );

      final after = before.record(_emptyHealth, observedAt: testObservedAt);

      expect(identical(after, before), isTrue);
      expect(after.samplesFor('database'), hasLength(1));
    });

    test('never mutates the previous history or its lists', () {
      final first = const HealthHistory().record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.0),
        }),
        observedAt: testObservedAt,
      );
      final firstList = first.samplesFor('database');
      final firstSample = firstList.single;

      final second = first.record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'unhealthy', 4.0),
        }),
        observedAt: testObservedAt.add(const Duration(minutes: 1)),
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
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.0),
          'llm': componentOf('llm', 'healthy', 1.0),
        }),
        observedAt: testObservedAt,
      );
      history = history.record(
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'unhealthy', 9.0),
        }),
        observedAt: testObservedAt.add(const Duration(minutes: 1)),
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
        healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.0),
        }),
        observedAt: testObservedAt,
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

      final one = _withSamples(<HealthSample>[sampleAt('healthy', latencyMs: 3)]);
      expect(one.trendFor('database'), isNull);
      expect(one.trendFor('other'), isNull);
    });

    test('reports the check count and latest status when all statuses match', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('healthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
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
        sampleAt('unhealthy'),
        sampleAt('healthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, 1);
      expect(trend.previousStatus, 'unhealthy');
    });

    test('scans older transitions and reports how many checks ago it was', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('healthy'),
        sampleAt('unhealthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'healthy');
      expect(trend.lastChangeAgo, 2);
      expect(trend.previousStatus, 'unhealthy');
    });

    test('picks the latest transition when several are buffered', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('unhealthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
        sampleAt('healthy'),
        sampleAt('unhealthy'),
        sampleAt('unhealthy'),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.status, 'unhealthy');
      expect(trend.lastChangeAgo, 2);
      expect(trend.previousStatus, 'healthy');
    });

    test('reports a faster latency delta against the previous check', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy', latencyMs: 7),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(-3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.faster);
    });

    test('reports a slower latency delta against the previous check', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 7),
        sampleAt('healthy', latencyMs: 10),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.slower);
    });

    test('uses only the latest two samples for the latency delta', () {
      final history = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 100),
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy', latencyMs: 7),
      ]);

      final trend = history.trendFor('database')!;
      expect(trend.latencyDeltaMs, closeTo(-3, 1e-9));
      expect(trend.latencyTrend, LatencyTrend.faster);
    });

    test('treats a sub-half-millisecond movement as unchanged', () {
      final slower = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy', latencyMs: 10.49),
      ]).trendFor('database')!;
      expect(slower.latencyDeltaMs, closeTo(0.49, 1e-9));
      expect(slower.latencyTrend, LatencyTrend.unchanged);

      final faster = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10.49),
        sampleAt('healthy', latencyMs: 10),
      ]).trendFor('database')!;
      expect(faster.latencyDeltaMs, closeTo(-0.49, 1e-9));
      expect(faster.latencyTrend, LatencyTrend.unchanged);
    });

    test('treats exactly half a millisecond as faster or slower, not unchanged', () {
      final faster = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10.5),
        sampleAt('healthy', latencyMs: 10),
      ]).trendFor('database')!;
      expect(faster.latencyDeltaMs, closeTo(-0.5, 1e-9));
      expect(faster.latencyTrend, LatencyTrend.faster);

      final slower = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy', latencyMs: 10.5),
      ]).trendFor('database')!;
      expect(slower.latencyDeltaMs, closeTo(0.5, 1e-9));
      expect(slower.latencyTrend, LatencyTrend.slower);
    });

    test('omits the latency trend when either of the last two samples lacks latency', () {
      final latestMissing = _withSamples(<HealthSample>[
        sampleAt('healthy', latencyMs: 10),
        sampleAt('healthy'),
      ]).trendFor('database')!;
      expect(latestMissing.latencyDeltaMs, isNull);
      expect(latestMissing.latencyTrend, isNull);
      expect(latestMissing.checks, 2);
      expect(latestMissing.status, 'healthy');

      final previousMissing = _withSamples(<HealthSample>[
        sampleAt('healthy'),
        sampleAt('healthy', latencyMs: 10),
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
            healthOf(<String, HealthComponent>{
              'database': componentOf('database', 'healthy', 3.0),
            }),
            observedAt: testObservedAt,
          );
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      container.read(healthHistoryProvider.notifier).record(
            healthOf(<String, HealthComponent>{
              'database': componentOf('database', 'healthy', 5.0),
            }),
            observedAt: testObservedAt.add(const Duration(minutes: 1)),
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
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.2),
          'llm': componentOf('llm', 'healthy', 0.4),
          'mqtt': componentOf('mqtt', 'unknown'),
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
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.2),
        }),
      );
      final container = ProviderContainer.test(
        overrides: <Override>[cortexApiProvider.overrideWithValue(api)],
      );

      await container.read(healthProvider.future);
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      api.healthResponse = healthOf(<String, HealthComponent>{
        'database': componentOf('database', 'healthy', 4.2),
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
      final api = FlakyHealthApi(
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 3.2),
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
      final api = FlakyHealthApi()..failHealth = true;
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
      final api = FlakyHealthApi(
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'unhealthy', 10.0),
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
      api.healthResponse = healthOf(<String, HealthComponent>{
        'database': componentOf('database', 'healthy', 12.0),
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
            healthOf(<String, HealthComponent>{
              'database': componentOf('database', 'healthy', 3.0),
            }),
            observedAt: testObservedAt,
          );
      expect(container.read(healthHistoryProvider).samplesFor('database'), hasLength(1));

      await container.read(pairingProvider.notifier).save(testPairing);

      expect(container.read(healthHistoryProvider).samplesFor('database'), isEmpty);
      expect(container.read(healthHistoryProvider).trendFor('database'), isNull);
      expect(pairingStore.pairing?.baseUrl, testPairing.baseUrl);
      expect(pairingStore.pairing?.token, testPairing.token);
      expect(container.read(pairingProvider).value?.baseUrl, testPairing.baseUrl);
    });

    test('PairingController.unpair clears the component history and the pairing', () async {
      final pairingStore = MemoryPairingStore(testPairing);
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
            healthOf(<String, HealthComponent>{
              'database': componentOf('database', 'healthy', 3.0),
            }),
            observedAt: testObservedAt,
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
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 2.5),
        }),
      );

      await pumpStatusScreen(tester, api: api);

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
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'healthy', 2.5),
        }),
      );

      await pumpStatusScreen(tester, api: api);
      expect(find.text('stable healthy for 2 checks · unchanged'), findsNothing);

      await tester.tap(find.byTooltip('Refresh health'));
      await pumpFrames(tester, frames: 8);

      expect(find.text('stable healthy for 2 checks · unchanged'), findsOneWidget);
    });

    testWidgets('a failed refresh preserves history and recovery shows the trend', (tester) async {
      final api = FlakyHealthApi(
        healthResponse: healthOf(<String, HealthComponent>{
          'database': componentOf('database', 'unhealthy', 10.0),
        }),
      );

      await pumpStatusScreen(tester, api: api);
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
      api.healthResponse = healthOf(<String, HealthComponent>{
        'database': componentOf('database', 'healthy', 12.0),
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
          healthResponse: healthOf(<String, HealthComponent>{
            'host_access_sidecar_gateway': componentOf(
              'host_access_sidecar_gateway',
              'unhealthy',
              1320,
            ),
          }),
        );

        await pumpStatusScreen(
          tester,
          api: api,
          mode: mode,
          size: const Size(320, 3000),
          textScale: 2.0,
        );

        api.healthResponse = healthOf(<String, HealthComponent>{
          'host_access_sidecar_gateway': componentOf(
            'host_access_sidecar_gateway',
            'healthy',
            1320,
          ),
        });
        await tester.tap(find.byTooltip('Refresh health'));
        await pumpFrames(tester, frames: 8);

        api.healthResponse = healthOf(<String, HealthComponent>{
          'host_access_sidecar_gateway': componentOf(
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
