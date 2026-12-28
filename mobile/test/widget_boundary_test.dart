/// The token and store boundaries of the home widget, enforced: no pairing
/// token reaches the widget path, `cortex_widget` is owned by the native
/// widget module, and Dart never touches the native preferences.
library;

import 'dart:convert';
import 'dart:io';

import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/src/platform/widget_bridge.dart';
import 'package:flutter_test/flutter_test.dart';

const String _androidMain = 'android/app/src/main';
const String _kotlinDir = '$_androidMain/kotlin/com/cortex/cortex_mobile';
const String _widgetSnapshot = '$_kotlinDir/WidgetSnapshot.kt';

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
/// outside the one pairing-store owner.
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
    final ownsPairingStorage =
        entry.key == 'lib/src/storage/pairing_store.dart' || entry.key == 'lib/main.dart';
    if (!ownsPairingStorage &&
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

/// The body of a Kotlin function (between its first `{` and matching `}`).
String functionBody(String source, String name) {
  final match = RegExp('fun\\s+$name\\s*\\(').firstMatch(source);
  expect(match, isNotNull, reason: 'Kotlin function $name not found');
  final open = source.indexOf('{', match!.end);
  expect(open, greaterThanOrEqualTo(0), reason: 'Kotlin function $name has no body');
  var depth = 0;
  for (var i = open; i < source.length; i++) {
    final char = source[i];
    if (char == '{') depth++;
    if (char == '}') {
      depth--;
      if (depth == 0) return source.substring(open + 1, i);
    }
  }
  fail('Unbalanced Kotlin body for $name');
}

int countOccurrences(String source, String needle) {
  var count = 0;
  var start = 0;
  while (true) {
    final index = source.indexOf(needle, start);
    if (index < 0) return count;
    count++;
    start = index + needle.length;
  }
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

      // This slice writes app health only; the widget-owned health record and
      // effective-health selection arrive with the refresh ticket.
      expect(snapshot.contains('widget_health'), isFalse);
      for (final entry in _sources(_dartLibFiles()).entries) {
        expect(entry.value.contains('widget_health'), isFalse, reason: entry.key);
      }
      for (final entry in _sources(_kotlinFiles()).entries) {
        expect(entry.value.contains('widget_health'), isFalse, reason: entry.key);
      }

      final setAppHealth = functionBody(snapshot, 'setAppHealth');
      expect(countOccurrences(setAppHealth, '.edit()'), 1);
      expect(countOccurrences(setAppHealth, '.commit()'), 1);
      expect(setAppHealth, contains('KEY_APP_HEALTH_STATUS'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_VERSION'));
      expect(setAppHealth, contains('KEY_APP_HEALTH_CHECKED_AT'));

      final setBaseUrl = functionBody(snapshot, 'setBaseUrl');
      expect(countOccurrences(setBaseUrl, '.edit()'), 1);
      expect(countOccurrences(setBaseUrl, '.commit()'), 1);
      expect(setBaseUrl, isNot(contains('APP_HEALTH')));

      final setMascotState = functionBody(snapshot, 'setMascotState');
      expect(countOccurrences(setMascotState, '.edit()'), 1);
      expect(countOccurrences(setMascotState, '.commit()'), 1);
      expect(setMascotState, contains('MASCOT_STATES'));
      expect(setMascotState, contains('return false'));
      expect(setMascotState, isNot(contains('APP_HEALTH')));

      final clearServerState = functionBody(snapshot, 'clearServerState');
      expect(countOccurrences(clearServerState, '.edit()'), 1);
      expect(countOccurrences(clearServerState, '.commit()'), 1);
      expect(clearServerState, contains('remove(KEY_BASE_URL)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_STATUS)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_VERSION)'));
      expect(clearServerState, contains('remove(KEY_APP_HEALTH_CHECKED_AT)'));

      // Writes are serialized and health statuses accept only wire values.
      expect(countOccurrences(snapshot, '@Synchronized'), greaterThanOrEqualTo(4));
      expect(snapshot, contains('fun fromWire('));
      expect(snapshot, contains('"healthy"'));
      expect(snapshot, contains('"unhealthy"'));
      expect(snapshot, contains('"offline"'));
    });
  });
}
