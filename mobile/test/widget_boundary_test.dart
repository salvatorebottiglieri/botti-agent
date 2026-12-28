/// The token and store boundaries of the home widget, enforced: no pairing
/// token reaches the widget path, `cortex_widget` is owned by the native
/// widget module, and Dart never touches the native preferences.
library;

import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/src/platform/widget_bridge.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/source_scan.dart';

const String _androidMain = 'android/app/src/main';
const String _kotlinDir = '$_androidMain/kotlin/com/cortex/cortex_mobile';
const String _widgetSnapshot = '$_kotlinDir/WidgetSnapshot.kt';
const String _widgetHealthClient = '$_kotlinDir/WidgetHealthClient.kt';
const String _widgetProvider = '$_kotlinDir/CortexWidgetProvider.kt';

String _read(String path) => File(path).readAsStringSync();

String _relative(File file) => file.path.replaceAll('\\', '/');

List<File> _dartLibFiles() => Directory('lib')
    .listSync(recursive: true)
    .whereType<File>()
    .where((file) => file.path.endsWith('.dart'))
    .toList(growable: false);

List<File> _kotlinFiles() => Directory(_kotlinDir)
    .listSync(recursive: true)
    .whereType<File>()
    .where((file) => file.path.endsWith('.kt'))
    .toList(growable: false);

List<File> _xmlResourceFiles() => Directory('$_androidMain/res')
    .listSync(recursive: true)
    .whereType<File>()
    .where((file) => file.path.endsWith('.xml'))
    .toList(growable: false);

Map<String, String> _sources(Iterable<File> files) => <String, String>{
      for (final file in files) _relative(file): file.readAsStringSync(),
    };

final RegExp _tokenWord = RegExp('token', caseSensitive: false);

/// Token-shaped strings in [sources]: credential storage, token keys, auth
/// headers, or the word itself (including in the widget sources/resources).
List<String> tokenOffenders(Map<String, String> sources) {
  final offenders = <String>[];
  for (final entry in sources.entries) {
    final source = entry.value;
    for (final needle in <String>[
      'FlutterSecureStorage',
      'FlutterSharedPreferences',
      'cortex.token',
      'Authorization',
    ]) {
      if (source.contains(needle)) offenders.add('${entry.key} references $needle');
    }
    if (_tokenWord.hasMatch(source)) offenders.add('${entry.key} mentions token');
  }
  return offenders;
}

/// Dart sources touching the native widget preferences or device storage
/// outside the declared store owners.
List<String> dartPrefsOffenders(Map<String, String> sources) {
  final offenders = <String>[];
  for (final entry in sources.entries) {
    final source = entry.value;
    if (source.contains('cortex_widget')) {
      offenders.add('${entry.key} names the native widget preferences');
    }
    if (source.contains('getSharedPreferences')) {
      offenders.add('${entry.key} calls getSharedPreferences');
    }
    final ownsDeviceStorage =
        entry.key == 'lib/src/storage/pairing_store.dart' ||
        entry.key == 'lib/src/storage/push_subscription_store.dart' ||
        entry.key == 'lib/src/storage/theme_store.dart' ||
        entry.key == 'lib/src/state/history_cache.dart' ||
        entry.key == 'lib/main.dart';
    if (!ownsDeviceStorage &&
        (source.contains('SharedPreferences') || source.contains('FlutterSecureStorage'))) {
      offenders.add('${entry.key} touches device storage directly');
    }
  }
  return offenders;
}

/// Kotlin files that open or name the `cortex_widget` preferences file.
List<String> kotlinPrefsOwners(Map<String, String> sources) {
  return <String>[
    for (final entry in sources.entries)
      if (entry.value.contains('getSharedPreferences') ||
          entry.value.contains('SharedPreferences') ||
          entry.value.contains('"cortex_widget"'))
        entry.key,
  ];
}

void main() {
  group('token boundary', () {
    test('no_token_in_widget_snapshot', () {
      const secret = 'ctx_secret_token_must_never_reach_the_widget';

      final pairing = WidgetWire.pairing('http://10.0.2.2:8000');
      expect(pairing.keys.toList(), orderedEquals(<String>['baseUrl']));
      expect(pairing, <String, Object?>{'baseUrl': 'http://10.0.2.2:8000'});
      expect(WidgetWire.pairing(null), <String, Object?>{'baseUrl': null});

      final mascot = WidgetWire.mascot(MascotState.thinking);
      expect(mascot.keys.toList(), orderedEquals(<String>['state']));
      expect(mascot, <String, Object?>{'state': 'thinking'});

      final at = DateTime.fromMillisecondsSinceEpoch(1790000000000, isUtc: true);
      final healthy = WidgetWire.health(
        WidgetHealth(status: WidgetHealthStatus.healthy, version: '1.2.3', at: at),
      );
      expect(healthy.keys.toList(), orderedEquals(<String>['status', 'version', 'at']));
      expect(healthy, <String, Object?>{
        'status': 'healthy',
        'version': '1.2.3',
        'at': at.millisecondsSinceEpoch,
      });
      final offline = WidgetWire.health(
        WidgetHealth(status: WidgetHealthStatus.offline, at: at),
      );
      expect(offline, <String, Object?>{
        'status': 'offline',
        'version': null,
        'at': at.millisecondsSinceEpoch,
      });

      for (final payload in <Map<String, Object?>>[pairing, mascot, healthy, offline]) {
        final encoded = jsonEncode(payload);
        expect(encoded, isNot(contains(secret)));
        expect(encoded.toLowerCase(), isNot(contains('token')));
        expect(encoded, isNot(contains('Authorization')));
        for (final key in payload.keys) {
          expect(key.toLowerCase(), isNot(contains('token')));
        }
      }

      // The Dart widget path carries only URL, mascot state and health.
      final dartWidgetPath = <String, String>{
        'lib/src/platform/widget_bridge.dart':
            _read('lib/src/platform/widget_bridge.dart'),
        'lib/src/state/widget_presence.dart':
            _read('lib/src/state/widget_presence.dart'),
        'lib/src/state/presence.dart': _read('lib/src/state/presence.dart'),
      };
      expect(tokenOffenders(dartWidgetPath), isEmpty,
          reason: tokenOffenders(dartWidgetPath).join('\n'));
      expect(
        RegExp(r'\bPairing\b').hasMatch(dartWidgetPath['lib/src/platform/widget_bridge.dart']!),
        isFalse,
        reason: 'the bridge carries the base URL, never a Pairing object',
      );
      expect(dartWidgetPath['lib/src/platform/widget_bridge.dart']!, isNot(contains('pairing_store')));
      expect(dartWidgetPath['lib/src/state/widget_presence.dart']!, isNot(contains('.token')));

      // Kotlin sources never read credential storage or auth headers.
      final kotlinSources = _sources(_kotlinFiles());
      expect(kotlinSources.keys.any((path) => path.endsWith('WidgetSnapshot.kt')), isTrue);
      final kotlinOffenders = tokenOffenders(kotlinSources);
      expect(kotlinOffenders, isEmpty, reason: kotlinOffenders.join('\n'));

      // Widget resources and the manifest carry no token either.
      final resourceSources = <String, String>{
        ..._sources(_xmlResourceFiles()),
        '$_androidMain/AndroidManifest.xml': _read('$_androidMain/AndroidManifest.xml'),
      };
      final resourceOffenders = tokenOffenders(resourceSources);
      expect(resourceOffenders, isEmpty, reason: resourceOffenders.join('\n'));

      // The scanners can fail.
      expect(tokenOffenders(<String, String>{'probe.kt': 'val token = "x"'}), isNotEmpty);
      expect(
        tokenOffenders(<String, String>{'probe.kt': 'header("Authorization")'}),
        isNotEmpty,
      );
    });
  });

  group('module ownership', () {
    test('cortex_widget_owned_by_native_widget', () {
      final dartSources = _sources(_dartLibFiles());
      final dartStoreOffenders = <String>[];
      for (final entry in dartSources.entries) {
        expect(
          entry.value.contains('cortex_widget'),
          isFalse,
          reason: '${entry.key} touches the native widget preferences file',
        );
        if (entry.key == 'lib/src/storage/pairing_store.dart') continue;
        for (final needle in <String>['FlutterSecureStorage', 'cortex.token']) {
          if (entry.value.contains(needle)) {
            dartStoreOffenders.add('${entry.key} references $needle');
          }
        }
      }
      expect(dartStoreOffenders, isEmpty, reason: dartStoreOffenders.join('\n'));

      final pairingStore = dartSources['lib/src/storage/pairing_store.dart'];
      expect(pairingStore, isNotNull);
      expect(pairingStore!, contains('cortex.token'));
      expect(pairingStore, contains('cortex.base_url'));
      expect(pairingStore, contains('FlutterSecureStorage'));

      // Only the native WidgetSnapshot owns cortex_widget preferences.
      final kotlinSources = _sources(_kotlinFiles());
      final owners = kotlinPrefsOwners(kotlinSources);
      expect(
        owners,
        unorderedEquals(<String>[_widgetSnapshot]),
        reason: 'cortex_widget preferences must be owned only by WidgetSnapshot',
      );

      // No native file reads or writes the Dart pairing stores.
      final nativeStoreOffenders = <String>[];
      for (final entry in kotlinSources.entries) {
        for (final needle in <String>[
          'FlutterSecureStorage',
          'FlutterSharedPreferences',
          'cortex.base_url',
          'cortex.token',
        ]) {
          if (entry.value.contains(needle)) {
            nativeStoreOffenders.add('${entry.key} reads Dart storage $needle');
          }
        }
      }
      expect(nativeStoreOffenders, isEmpty, reason: nativeStoreOffenders.join('\n'));
    });

    test('dart_never_touches_cortex_widget_prefs', () {
      final dartSources = _sources(_dartLibFiles());
      final offenders = dartPrefsOffenders(dartSources);
      expect(offenders, isEmpty, reason: offenders.join('\n'));

      // The widget seams are pure Dart over the bridge: no storage plugins and
      // no direct channel construction outside the platform seam.
      for (final path in <String>[
        'lib/src/platform/widget_bridge.dart',
        'lib/src/state/widget_presence.dart',
        'lib/src/state/presence.dart',
      ]) {
        final source = dartSources[path];
        expect(source, isNotNull, reason: '$path should exist');
        expect(source!, isNot(contains('shared_preferences')), reason: path);
        expect(source, isNot(contains('flutter_secure_storage')), reason: path);
        expect(source, isNot(contains('cortex_widget')), reason: path);
      }
      // The state layer never constructs a channel; only the platform seam does.
      for (final path in <String>[
        'lib/src/state/widget_presence.dart',
        'lib/src/state/presence.dart',
      ]) {
        expect(
          RegExp(r'MethodChannel\s*\(').hasMatch(dartSources[path]!),
          isFalse,
          reason: '$path bypasses the platform seam',
        );
      }

      // Native code never opens the Dart preferences file either.
      final kotlinSources = _sources(_kotlinFiles());
      for (final entry in kotlinSources.entries) {
        expect(
          entry.value.contains('FlutterSharedPreferences'),
          isFalse,
          reason: '${entry.key} touches the Flutter preferences file',
        );
      }

      // The scanner can fail.
      expect(
        dartPrefsOffenders(<String, String>{
          'lib/src/state/probe.dart': "prefs.getString('cortex_widget')",
        }),
        isNotEmpty,
      );
      expect(
        kotlinPrefsOwners(<String, String>{
          'Probe.kt': 'context.getSharedPreferences("cortex_widget", 0)',
        }),
        isNotEmpty,
      );
    });
  });

  group('snapshot schema', () {
    test('snapshot_app_health_keys_are_one_whole_record', () {
      final snapshot = _read(_widgetSnapshot);
      expect(snapshot, contains('const val PREFS_NAME = "cortex_widget"'));
      expect(snapshot, contains('const val KEY_BASE_URL = "base_url"'));
      expect(snapshot, contains('const val KEY_MASCOT_STATE = "mascot_state"'));
      expect(snapshot, contains('const val PREFIX_APP_HEALTH = "app_health_"'));
      expect(snapshot, contains('setOf("idle", "thinking", "acting", "error")'));

      final writeHealth = functionBody(snapshot, 'writeHealth');
      expect(countOccurrences(writeHealth, '.edit()'), 1);
      expect(countOccurrences(writeHealth, '.commit()'), 1);
      expect(writeHealth, contains('statusKey'));
      expect(writeHealth, contains('versionKey'));
      expect(writeHealth, contains('checkedAtKey'));
      expect(writeHealth, isNot(contains('KEY_APP_HEALTH')));
      expect(writeHealth, isNot(contains('KEY_WIDGET_HEALTH')));

      final setAppHealth = functionBody(snapshot, 'setAppHealth');
      expect(setAppHealth, contains('synchronized(LOCK)'));
      expect(setAppHealth, contains('writeHealth('));
      expect(setAppHealth, contains('KEY_APP_HEALTH_STATUS'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_VERSION'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_CHECKED_AT'));

      final setBaseUrl = functionBody(snapshot, 'setBaseUrl');
      expect(countOccurrences(setBaseUrl, '.edit()'), 1);
      expect(countOccurrences(setBaseUrl, '.commit()'), 1);
      expect(setBaseUrl, isNot(contains('baseUrl == null')));
      expect(setBaseUrl, isNot(contains('APP_HEALTH')));
      expect(setBaseUrl, isNot(contains('WIDGET_HEALTH')));
      expect(snapshot, contains('fun setBaseUrl(baseUrl: String)'));

      final setMascotState = functionBody(snapshot, 'setMascotState');
      expect(countOccurrences(setMascotState, '.edit()'), 1);
      expect(countOccurrences(setMascotState, '.commit()'), 1);
      expect(setMascotState, contains('MASCOT_STATES'));
      expect(setMascotState, contains('return false'));
      expect(setMascotState, isNot(contains('APP_HEALTH')));
      expect(setMascotState, isNot(contains('WIDGET_HEALTH')));

      final clearServerState = functionBody(snapshot, 'clearServerState');
      expect(countOccurrences(clearServerState, '.edit()'), 1);
      expect(countOccurrences(clearServerState, '.commit()'), 1);
      expect(clearServerState, contains('synchronized(LOCK)'));
      expect(clearServerState, contains('remove(KEY_BASE_URL)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_STATUS)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_VERSION)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_CHECKED_AT)'));
      expect(clearServerState, contains('remove(KEY_WIDGET_HEALTH_STATUS)'));
      expect(clearServerState, contains('remove(KEY_WIDGET_HEALTH_VERSION)'));
      expect(clearServerState, contains('remove(KEY_WIDGET_HEALTH_CHECKED_AT)'));
      expect(clearServerState, isNot(contains('KEY_MASCOT_STATE')));

      // One shared lock serializes every snapshot operation across instances.
      expect(snapshot, contains('private val LOCK = Any()'));
      expect(snapshot, isNot(contains('@Synchronized')));
      for (final name in <String>[
        'setBaseUrl',
        'setMascotState',
        'setAppHealth',
        'setWidgetHealth',
        'clearServerState',
        'read',
      ]) {
        expect(
          functionBody(snapshot, name),
          contains('synchronized(LOCK)'),
          reason: '$name must hold the shared store lock',
        );
      }

      // A widget health write refuses while unpaired, before touching a key.
      final setWidgetHealth = functionBody(snapshot, 'setWidgetHealth');
      expect(setWidgetHealth, contains('synchronized(LOCK)'));
      expect(setWidgetHealth, contains('prefs.getString(KEY_BASE_URL, null)'));
      expect(setWidgetHealth, contains('if (baseUrl == null) return'));
      expect(
        setWidgetHealth.indexOf('baseUrl == null'),
        lessThan(setWidgetHealth.indexOf('writeHealth(')),
        reason: 'the unpaired guard runs before the widget health write',
      );

      // Health statuses accept only wire values.
      expect(snapshot, contains('fun fromWire('));
      expect(snapshot, contains('"healthy"'));
      expect(snapshot, contains('"unhealthy"'));
      expect(snapshot, contains('"offline"'));
    });

    test('snapshot_keys_are_disjoint_by_writer', () {
      final snapshot = _read(_widgetSnapshot);
      expect(snapshot, contains('const val PREFIX_APP_HEALTH = "app_health_"'));
      expect(snapshot, contains('const val PREFIX_WIDGET_HEALTH = "widget_health_"'));
      expect(
        snapshot,
        contains('const val KEY_WIDGET_HEALTH_STATUS = PREFIX_WIDGET_HEALTH + "status"'),
      );
      expect(
        snapshot,
        contains('const val KEY_WIDGET_HEALTH_VERSION = PREFIX_WIDGET_HEALTH + "version"'),
      );
      expect(
        snapshot,
        contains('const val KEY_WIDGET_HEALTH_CHECKED_AT = PREFIX_WIDGET_HEALTH + "checked_at"'),
      );

      final setAppHealth = functionBody(snapshot, 'setAppHealth');
      expect(setAppHealth, contains('synchronized(LOCK)'));
      expect(setAppHealth, contains('writeHealth('));
      expect(setAppHealth, contains('KEY_APP_HEALTH_STATUS'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_VERSION'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_CHECKED_AT'));
      expect(setAppHealth, isNot(contains('WIDGET_HEALTH')));
      expect(setAppHealth, isNot(contains('widget_health')));

      final setWidgetHealth = functionBody(snapshot, 'setWidgetHealth');
      expect(setWidgetHealth, contains('synchronized(LOCK)'));
      expect(setWidgetHealth, contains('writeHealth('));
      expect(setWidgetHealth, contains('if (baseUrl == null) return'));
      expect(setWidgetHealth, contains('KEY_WIDGET_HEALTH_STATUS'));
      expect(setWidgetHealth, contains('KEY_WIDGET_HEALTH_VERSION'));
      expect(setWidgetHealth, contains('KEY_WIDGET_HEALTH_CHECKED_AT'));
      expect(setWidgetHealth, isNot(contains('APP_HEALTH')));
      expect(setWidgetHealth, isNot(contains('app_health')));

      final clearServerState = functionBody(snapshot, 'clearServerState');
      expect(countOccurrences(clearServerState, '.edit()'), 1);
      expect(countOccurrences(clearServerState, '.commit()'), 1);
      expect(clearServerState, contains('synchronized(LOCK)'));
      for (final key in <String>[
        'KEY_BASE_URL',
        'KEY_APP_HEALTH_STATUS',
        'KEY_APP_HEALTH_VERSION',
        'KEY_APP_HEALTH_CHECKED_AT',
        'KEY_WIDGET_HEALTH_STATUS',
        'KEY_WIDGET_HEALTH_VERSION',
        'KEY_WIDGET_HEALTH_CHECKED_AT',
      ]) {
        expect(clearServerState, contains('remove($key)'), reason: 'unpair removes $key');
      }
      expect(clearServerState, isNot(contains('KEY_MASCOT_STATE')));
      expect(clearServerState, isNot(contains('mascot_state')));

      // read() loads both whole records from their own namespaces.
      final read = functionBody(snapshot, 'read');
      expect(read, contains('appHealth'));
      expect(read, contains('widgetHealth'));
      expect(snapshot, contains('readHealth(PREFIX_APP_HEALTH)'));
      expect(snapshot, contains('readHealth(PREFIX_WIDGET_HEALTH)'));

      // The Dart push only carries app health; Dart never writes widget keys.
      for (final entry in _sources(_dartLibFiles()).entries) {
        expect(entry.value.contains('widget_health'), isFalse, reason: entry.key);
        expect(entry.value.contains('setWidgetHealth'), isFalse, reason: entry.key);
      }
      final bridge = _read('lib/src/platform/widget_bridge.dart');
      expect(bridge, contains("'setHealth'"));

      // The native refresh client produces a widget record and never writes app keys.
      final client = _read(_widgetHealthClient);
      expect(client, isNot(contains('app_health')));
      expect(client, isNot(contains('setAppHealth')));
      expect(client, isNot(contains('PREFIX_APP_HEALTH')));
      final provider = _read(_widgetProvider);
      final refresh = functionBody(provider, 'refreshIfPaired');
      expect(refresh, contains('setWidgetHealth('));
      expect(refresh, isNot(contains('setAppHealth')));
    });

    test('effective_health_is_latest_whole_record', () {
      final snapshot = _read(_widgetSnapshot);
      final effective = functionBody(snapshot, 'effectiveHealth');
      expect(effective, contains('checkedAt'));
      expect(effective, contains('widget.checkedAt >= app.checkedAt'));
      expect(effective, contains('return widget'));
      expect(effective, contains('return app'));
      expect(effective, isNot(contains('.copy(')));
      expect(effective, isNot(contains('status =')));
      expect(effective, isNot(contains('version =')));
      expect(effective, isNot(contains('checkedAt =')));
      expect(effective, isNot(contains('PREFIX_')));

      // The renderer/status mapping reads the whole latest record, not state.appHealth.
      final provider = _read(_widgetProvider);
      final status = functionBody(provider, 'statusText');
      expect(
        status,
        contains('effectiveHealth(state.appHealth, state.widgetHealth)'),
        reason: 'statusText renders the effective record',
      );
      expect(status, isNot(contains('state.appHealth ?:')));
      final secondary = functionBody(provider, 'secondaryText');
      expect(
        secondary,
        contains('effectiveHealth(state.appHealth, state.widgetHealth)'),
        reason: 'secondaryText renders the effective record',
      );
      final colour = functionBody(provider, 'statusColor');
      expect(
        colour,
        contains('effectiveHealth(state.appHealth, state.widgetHealth)'),
        reason: 'statusColor renders the effective record',
      );
    });
  });

  group('refresh contract', () {
    test('widget_refresh_is_bounded_single_flight_and_unauthenticated', () {
      final client = _read(_widgetHealthClient);
      final provider = _read(_widgetProvider);

      // Exactly one GET to <baseUrl>/health, preserving any base path prefix.
      expect(client, contains('"GET"'));
      for (final method in <String>['POST', 'PUT', 'PATCH', 'DELETE']) {
        expect(client, isNot(contains('"$method"')), reason: 'GET only, no $method');
      }
      expect(client, contains("trimEnd('/')"));
      expect(client, contains('"/health"'));
      final pathLiterals = RegExp(r'"([^"]*)"')
          .allMatches(client)
          .map((match) => match.group(1)!)
          .where((value) => value.startsWith('/') || value.contains('://'))
          .toList(growable: false);
      expect(
        pathLiterals,
        <String>['/health'],
        reason: 'the widget calls no path other than /health',
      );
      expect(client, isNot(contains('components')));
      expect(client, isNot(contains('timestamp')));

      // 10 s connect/read timeouts live in named constants.
      expect(client, contains('CONNECT_TIMEOUT_MS'));
      expect(client, contains('READ_TIMEOUT_MS'));
      expect(
        client,
        matches(RegExp(r'connectTimeoutMs\s*:\s*Int\s*=\s*\w*CONNECT_TIMEOUT_MS')),
      );
      expect(
        client,
        matches(RegExp(r'readTimeoutMs\s*:\s*Int\s*=\s*\w*READ_TIMEOUT_MS')),
      );
      expect(
        RegExp(r'const val \w*CONNECT_TIMEOUT_MS\w*\s*=\s*10_000')
            .hasMatch(client),
        isTrue,
      );
      expect(
        RegExp(r'const val \w*READ_TIMEOUT_MS\w*\s*=\s*10_000').hasMatch(client),
        isTrue,
      );
      expect(
        RegExp(r'\b10_000\b').allMatches(client).length,
        2,
        reason: 'the 10 s literal appears only in the named timeout constants',
      );
      expect(client, contains('connectTimeout = connectTimeoutMs'));
      expect(client, contains('readTimeout = readTimeoutMs'));
      expect(client, contains('disconnect()'));

      // No credential header anywhere in the widget refresh path.
      for (final source in <String>[client, provider]) {
        expect(source, isNot(contains('Authorization')));
        expect(source, isNot(contains('Bearer')));
        expect(source.toLowerCase(), isNot(contains('token')));
      }

      // One request per trigger: no retry, no backoff, no loop in the client.
      expect(client, isNot(contains('while (')));
      expect(client.toLowerCase(), isNot(contains('retry')));
      expect(client.toLowerCase(), isNot(contains('backoff')));
      expect(countOccurrences(client, 'openConnection()'), 1);

      // Single-flight guard and the single-thread background worker.
      expect(provider, contains('AtomicBoolean'));
      expect(provider, contains('compareAndSet(false, true)'));
      expect(provider, contains('singleFlight.set(false)'));
      expect(provider, contains('goAsync()'));
      expect(provider, contains('executor.execute'));
      expect(provider, contains('pending.finish()'));
      expect(provider, contains('newSingleThreadExecutor'));
      expect(provider, contains('isDaemon = true'));
      expect(provider, contains('"cortex-widget-refresh"'));
      expect(provider, contains('@Volatile'));
      expect(provider, contains('refreshing = true'));

      // The refresh control sends an explicit, package-scoped immutable broadcast.
      expect(provider, contains('const val ACTION_REFRESH = "com.cortex.cortex_mobile.action.REFRESH_WIDGET"'));
      final refreshIntent = functionBody(provider, 'refreshIntent');
      expect(refreshIntent, contains('setClass('));
      expect(refreshIntent, contains('CortexWidgetProvider::class.java'));
      expect(refreshIntent, contains('setAction(ACTION_REFRESH)'));
      expect(refreshIntent, contains('PendingIntent.getBroadcast'));
      expect(refreshIntent, contains('FLAG_UPDATE_CURRENT'));
      expect(refreshIntent, contains('FLAG_IMMUTABLE'));

      // The body tap stays the plain launcher intent.
      final bodyIntent = functionBody(provider, 'bodyIntent');
      expect(bodyIntent, contains('Intent.ACTION_MAIN'));
      expect(bodyIntent, contains('CATEGORY_LAUNCHER'));
      expect(bodyIntent, isNot(contains('ACTION_REFRESH')));
      expect(bodyIntent, contains('PendingIntent.getActivity'));

      // No periodic polling: updatePeriodMillis=0 and no background scheduler.
      final info = _read('$_androidMain/res/xml/cortex_widget_info.xml');
      expect(info, contains('android:updatePeriodMillis="0"'));
      for (final banned in <String>[
        'AlarmManager',
        'JobScheduler',
        'WorkManager',
        'postDelayed',
        'scheduleAtFixedRate',
      ]) {
        expect(provider, isNot(contains(banned)), reason: 'no polling via $banned');
      }

      // onUpdate renders synchronously from the snapshot and never fetches.
      final onUpdate = functionBody(provider, 'onUpdate');
      expect(onUpdate, contains('renderWidgets('));
      expect(onUpdate, isNot(contains('fetch(')));
      expect(onUpdate, isNot(contains('executor')));

      // An unpaired snapshot makes no request and renders Not paired.
      final refreshIfPaired = functionBody(provider, 'refreshIfPaired');
      expect(refreshIfPaired, contains('baseUrl == null'));
      expect(refreshIfPaired, contains('renderWidgets('));
      expect(
        refreshIfPaired.indexOf('baseUrl == null'),
        lessThan(refreshIfPaired.indexOf('fetch(')),
        reason: 'the unpaired check runs before any fetch',
      );
    });

    test('health_route_is_unauthenticated', () {
      final healthRoute = File('../src/cortex/api/routes/health.py').readAsStringSync();
      final mainSource = File('../src/cortex/api/main.py').readAsStringSync();
      final schemas = File('../src/cortex/api/schemas.py').readAsStringSync();

      // The route has no API key dependency and reads no auth header.
      expect(healthRoute, contains('@router.get('));
      expect(healthRoute, contains('APIRouter(prefix="/health"'));
      expect(healthRoute, isNot(contains('get_api_key')));
      expect(healthRoute, isNot(contains('Authorization')));
      expect(healthRoute, isNot(contains('HTTPBearer')));

      // health_router is mounted before the protected routes.
      final healthMount = mainSource.indexOf('include_router(health_router)');
      final protected = mainSource.indexOf('# Protected routes');
      expect(healthMount, greaterThanOrEqualTo(0), reason: 'health_router is mounted');
      expect(protected, greaterThan(healthMount), reason: 'health is mounted before protected routes');

      // HealthResponse carries status and version; the widget ignores the rest.
      final start = schemas.indexOf('class HealthResponse');
      expect(start, greaterThanOrEqualTo(0));
      final responseBlock = schemas.substring(start, start + 400);
      expect(responseBlock, contains('status:'));
      expect(responseBlock, contains('version:'));
      expect(responseBlock, contains('components:'));
      expect(responseBlock, contains('timestamp:'));

      // The widget parses only status and version from the existing response.
      final client = _read(_widgetHealthClient);
      expect(client, contains('"status"'));
      expect(client, contains('"version"'));
      expect(client, isNot(contains('"components"')));
      expect(client, isNot(contains('"timestamp"')));
    });
  });
}
