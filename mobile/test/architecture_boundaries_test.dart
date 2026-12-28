/// The mobile module boundaries, enforced: the declared area map, allowed
/// edges, acyclicity, the thin design kernel, platform-only channels and
/// feature tests that inject their seams.
library;

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

/// The declared areas and the module edges each may import.
const Map<String, Set<String>> allowedAreaEdges = <String, Set<String>>{
  'main': <String>{'app', 'design', 'state', 'storage'},
  'app': <String>{'design', 'state', 'ui'},
  'ui': <String>{'design', 'api', 'platform', 'state', 'storage'},
  'state': <String>{'api', 'platform', 'storage', 'design'},
  'platform': <String>{'design'},
  'api': <String>{},
  'storage': <String>{},
  'design': <String>{},
};

/// Where each declared area lives under `mobile/lib`.
const Map<String, String> areaRoots = <String, String>{
  'main': 'lib/main.dart',
  'app': 'lib/app.dart',
  'design': 'lib/design',
  'api': 'lib/src/api',
  'platform': 'lib/src/platform',
  'state': 'lib/src/state',
  'storage': 'lib/src/storage',
  'ui': 'lib/src/ui',
};

/// Feature tests that exercise the widget/launch seams; they must use fakes.
const List<String> featureTestFiles = <String>[
  'test/widget_controller_test.dart',
  'test/widget_boundary_test.dart',
  'test/widget_resources_test.dart',
];

/// Real platform constructs a feature test must never build.
const List<String> forbiddenFeatureTestTokens = <String>[
  'MethodChannel(',
  'SystemLaunchSource(',
  'SystemWidgetBridge(',
];

final RegExp _directive = RegExp(
  r'''^\s*(?:import|export)\s+['"]([^'"]+)['"]''',
  multiLine: true,
);

/// Collapse `.` and `..` segments in a `lib/`-relative POSIX path.
String normalizePath(String path) {
  final parts = <String>[];
  for (final segment in path.split('/')) {
    if (segment.isEmpty || segment == '.') continue;
    if (segment == '..') {
      if (parts.isNotEmpty) parts.removeLast();
      continue;
    }
    parts.add(segment);
  }
  return parts.join('/');
}

/// The declared area of a `lib/`-relative path, or null if none owns it.
String? areaOf(String libPath) {
  final path = normalizePath(libPath);
  for (final entry in areaRoots.entries) {
    final root = entry.value;
    if (root.endsWith('.dart')) {
      if (path == root) return entry.key;
    } else if (path.startsWith('$root/')) {
      return entry.key;
    }
  }
  return null;
}

/// Every `import`/`export` specifier in [source], in file order.
List<String> importsOf(String source) {
  return _directive
      .allMatches(source)
      .map((match) => match.group(1)!)
      .toList(growable: false);
}

/// The `lib/` path an import in [fromPath] points at, or null when it is
/// external (SDK or third-party package).
String? resolveLibImport(String fromPath, String spec) {
  final path = normalizePath(fromPath);
  if (spec.startsWith('dart:')) return null;
  if (spec.startsWith('package:cortex_mobile/')) {
    return normalizePath('lib/${spec.substring('package:cortex_mobile/'.length)}');
  }
  if (spec.startsWith('package:')) return null;
  final slash = path.lastIndexOf('/');
  final directory = slash < 0 ? '' : path.substring(0, slash);
  return normalizePath('$directory/$spec');
}

/// Every import in [sources] that crosses into an undeclared or disallowed area.
List<String> disallowedEdges(Map<String, String> sources) {
  final offenders = <String>[];
  for (final entry in sources.entries) {
    final fromArea = areaOf(entry.key);
    if (fromArea == null) {
      offenders.add('${entry.key} is not in a declared area');
      continue;
    }
    for (final spec in importsOf(entry.value)) {
      final target = resolveLibImport(entry.key, spec);
      if (target == null) continue;
      final toArea = areaOf(target);
      if (toArea == null) {
        offenders.add('${entry.key} imports undeclared module $target');
        continue;
      }
      if (toArea == fromArea) continue;
      final allowed = allowedAreaEdges[fromArea] ?? const <String>{};
      if (!allowed.contains(toArea)) {
        offenders.add('${entry.key} -> $target ($fromArea -> $toArea)');
      }
    }
  }
  return offenders;
}

/// The actual area dependency graph built from the sources' imports.
Map<String, Set<String>> areaGraph(Map<String, String> sources) {
  final graph = <String, Set<String>>{
    for (final area in allowedAreaEdges.keys) area: <String>{},
  };
  for (final entry in sources.entries) {
    final fromArea = areaOf(entry.key);
    if (fromArea == null) continue;
    for (final spec in importsOf(entry.value)) {
      final target = resolveLibImport(entry.key, spec);
      if (target == null) continue;
      final toArea = areaOf(target);
      if (toArea == null || toArea == fromArea) continue;
      graph[fromArea]!.add(toArea);
    }
  }
  return graph;
}

/// One cycle in [graph] as `a -> b -> a`, or null when it is acyclic.
List<String>? findCycle(Map<String, Set<String>> graph) {
  final state = <String, int>{};
  final stack = <String>[];

  List<String>? visit(String node) {
    state[node] = 1;
    stack.add(node);
    for (final next in graph[node] ?? const <String>{}) {
      final status = state[next] ?? 0;
      if (status == 1) {
        final start = stack.indexOf(next);
        return <String>[...stack.sublist(start), next];
      }
      if (status == 0) {
        final cycle = visit(next);
        if (cycle != null) return cycle;
      }
    }
    stack.removeLast();
    state[node] = 2;
    return null;
  }

  for (final node in graph.keys) {
    if ((state[node] ?? 0) == 0) {
      final cycle = visit(node);
      if (cycle != null) return cycle;
    }
  }
  return null;
}

/// Imports in [area] that resolve to another module area (or an undeclared one).
List<String> importsOutsideArea(Map<String, String> sources, String area) {
  final offenders = <String>[];
  for (final entry in sources.entries) {
    if (areaOf(entry.key) != area) continue;
    for (final spec in importsOf(entry.value)) {
      final target = resolveLibImport(entry.key, spec);
      if (target == null) continue;
      final toArea = areaOf(target);
      if (toArea != area) {
        offenders.add('${entry.key} -> $target ($toArea)');
      }
    }
  }
  return offenders;
}

/// Files outside `lib/src/platform/` that construct a `MethodChannel`.
List<String> channelOffenders(Map<String, String> sources) {
  final offenders = <String>[];
  for (final entry in sources.entries) {
    if (entry.key.startsWith('lib/src/platform/')) continue;
    if (entry.value.contains('MethodChannel(')) {
      offenders.add(entry.key);
    }
  }
  return offenders;
}

/// The forbidden real-platform constructs present in one feature test source.
List<String> forbiddenTokensIn(String source) {
  return <String>[
    for (final token in forbiddenFeatureTestTokens)
      if (source.contains(token)) token,
  ];
}

/// Real platform constructs found in the widget/launch feature tests.
List<String> featureTestOffenders() {
  final offenders = <String>[];
  for (final path in featureTestFiles) {
    final file = File(path);
    if (!file.existsSync()) continue;
    for (final token in forbiddenTokensIn(file.readAsStringSync())) {
      offenders.add('$path contains $token');
    }
  }
  return offenders;
}

/// Every Dart source under `lib/`, keyed by its normalized path.
Map<String, String> libSources() {
  final files = Directory('lib')
      .listSync(recursive: true)
      .whereType<File>()
      .where((file) => file.path.endsWith('.dart'))
      .toList(growable: false);
  return <String, String>{
    for (final file in files)
      normalizePath(file.path.replaceAll(r'\', '/')): file.readAsStringSync(),
  };
}

void main() {
  group('module boundaries', () {
    test('module_map_matches_lib_layout', () {
      final sources = libSources();
      final undeclared = sources.keys.where((path) => areaOf(path) == null).toList();
      expect(
        undeclared,
        isEmpty,
        reason: 'undeclared areas under lib/: ${undeclared.join(', ')}',
      );

      for (final entry in areaRoots.entries) {
        final root = entry.value;
        final exists = root.endsWith('.dart')
            ? File(root).existsSync()
            : Directory(root).existsSync();
        expect(exists, isTrue, reason: 'declared area ${entry.key} has no $root');
        final inArea = sources.keys.where((path) => areaOf(path) == entry.key).toList();
        expect(inArea, isNotEmpty, reason: 'declared area ${entry.key} owns no source');
      }
    });

    test('only_allowed_area_edges', () {
      final sources = libSources();
      final edges = disallowedEdges(sources);
      expect(edges, isEmpty, reason: edges.join('\n'));

      final channels = channelOffenders(sources);
      expect(
        channels,
        isEmpty,
        reason: 'MethodChannel outside lib/src/platform/: ${channels.join(', ')}',
      );
    });

    test('no_cyclic_area_imports', () {
      final cycle = findCycle(areaGraph(libSources()));
      expect(cycle, isNull, reason: 'import cycle: ${cycle?.join(' -> ')}');
    });

    test('design_imports_no_module', () {
      final offenders = importsOutsideArea(libSources(), 'design');
      expect(
        offenders,
        isEmpty,
        reason: 'lib/design must only import Flutter and itself:\n${offenders.join('\n')}',
      );
    });

    test('feature_tests_inject_platform_seams', () {
      final offenders = featureTestOffenders();
      expect(
        offenders,
        isEmpty,
        reason: 'feature tests must inject fakes:\n${offenders.join('\n')}',
      );
    });

    test('the scanner can fail', () {
      // A cross-area import outside the declared edges is caught.
      final stateToUi = <String, String>{
        'lib/src/state/offender.dart': "import '../ui/home_shell.dart';\n",
      };
      expect(disallowedEdges(stateToUi), isNotEmpty);
      expect(disallowedEdges(stateToUi).single, contains('state -> ui'));

      // The same edge on the declared map stays quiet.
      final stateToPlatform = <String, String>{
        'lib/src/state/good.dart': "import '../platform/launch_source.dart';\n",
      };
      expect(disallowedEdges(stateToPlatform), isEmpty);

      // A package import is resolved too.
      final packageToUi = <String, String>{
        'lib/src/state/offender.dart':
            "import 'package:cortex_mobile/src/ui/home_shell.dart';\n",
      };
      expect(disallowedEdges(packageToUi), isNotEmpty);

      // A cycle between areas is caught.
      expect(
        findCycle(<String, Set<String>>{
          'state': <String>{'ui'},
          'ui': <String>{'state'},
        }),
        isNotNull,
      );

      // The design kernel importing a module is caught.
      final designToState = <String, String>{
        'lib/design/bad.dart': "import '../src/state/tabs.dart';\n",
      };
      expect(importsOutsideArea(designToState, 'design'), isNotEmpty);

      // An undeclared area is caught.
      expect(areaOf('lib/extra/thing.dart'), isNull);

      // A MethodChannel outside lib/src/platform/ is caught.
      final channelOutside = <String, String>{
        'lib/src/ui/bad.dart': "const channel = MethodChannel('x');\n",
      };
      expect(channelOffenders(channelOutside), isNotEmpty);

      // A feature test constructing a real seam is caught.
      expect(
        forbiddenTokensIn('const source = SystemLaunchSource();'),
        contains('SystemLaunchSource('),
      );
    });
  });
}
