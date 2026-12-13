/// The design system's invariants, enforced: contrast, one place for numbers,
/// and mascot assets that ship small.
library;

import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/design/tokens.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// WCAG relative luminance.
double _luminance(Color color) {
  double channel(double c) =>
      c <= 0.03928 ? c / 12.92 : math.pow((c + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b);
}

/// WCAG contrast ratio.
double contrast(Color a, Color b) {
  final la = _luminance(a);
  final lb = _luminance(b);
  final lighter = la > lb ? la : lb;
  final darker = la > lb ? lb : la;
  return (lighter + 0.05) / (darker + 0.05);
}

/// Every source file under `lib/`, minus the design system itself.
List<File> nonDesignSources() {
  final root = Directory('lib');
  return root
      .listSync(recursive: true)
      .whereType<File>()
      .where((file) => file.path.endsWith('.dart'))
      .where((file) => !file.path.startsWith('lib/design/'))
      .toList(growable: false);
}

/// Widget-construction numbers that must come from a token instead.
final List<RegExp> magicNumberPatterns = <RegExp>[
  RegExp(r'EdgeInsets\.(?:all|only|symmetric|fromLTRB)\([^;]*?\b\d+(?:\.\d+)?\b'),
  RegExp(r'SizedBox\((?:(?:width|height):\s*)?\d'),
  RegExp(r'Container\([^;]*?(?:width|height):\s*\d'),
  RegExp(r'Duration\((?:milliseconds|seconds|minutes):\s*\d'),
  RegExp(r'fontSize:\s*\d'),
  RegExp(r'BorderRadius\.circular\(\s*\d'),
  RegExp(r'Border\.(?:all|symmetric)\([^;]*?width:\s*\d'),
  RegExp(r'Icon\([^;]*?size:\s*\d'),
  RegExp(r'strokeWidth:\s*\d'),
  RegExp(r'(?:minHeight|minWidth|maxWidth|maxHeight):\s*\d'),
  RegExp(r'(?:spacing|runSpacing):\s*\d'),
  RegExp(r'Transform\.scale\([^;]*?scale:\s*(?!1\b)\d'),
];

void main() {
  group('colour', () {
    for (final entry in <String, CortexColors>{
      'dark': CortexColors.dark,
      'light': CortexColors.light,
    }.entries) {
      final theme = entry.value;
      test('${entry.key}: body text clears 4.5:1 on canvas and surface', () {
        for (final background in <Color>[theme.canvas, theme.surface, theme.surfaceRaised]) {
          for (final pair in <String, Color>{
            'textPrimary': theme.textPrimary,
            'textSecondary': theme.textSecondary,
            'textMuted': theme.textMuted,
          }.entries) {
            expect(
              contrast(pair.value, background),
              greaterThanOrEqualTo(4.5),
              reason: '${entry.key} ${pair.key} on $background',
            );
          }
        }
      });

      test('${entry.key}: the accent reads on its own tint', () {
        expect(contrast(theme.textPrimary, theme.accentSoft), greaterThanOrEqualTo(4.5));
      });
    }
  });

  group('scale', () {
    test('spacing steps ascend', () {
      final steps = <double>[
        CortexSpace.none,
        CortexSpace.xxs,
        CortexSpace.xs,
        CortexSpace.sm,
        CortexSpace.md,
        CortexSpace.lg,
        CortexSpace.xl,
        CortexSpace.xxl,
        CortexSpace.xxxl,
      ];
      for (var i = 1; i < steps.length; i++) {
        expect(steps[i], greaterThan(steps[i - 1]));
      }
    });

    test('radii ascend and the pill is round', () {
      expect(CortexRadius.sm < CortexRadius.md, isTrue);
      expect(CortexRadius.md < CortexRadius.lg, isTrue);
      expect(CortexRadius.lg < CortexRadius.xl, isTrue);
      expect(CortexRadius.xl < CortexRadius.pill, isTrue);
    });

    test('type sizes descend', () {
      expect(CortexType.displaySize > CortexType.titleSize, isTrue);
      expect(CortexType.titleSize > CortexType.headlineSize, isTrue);
      expect(CortexType.headlineSize > CortexType.bodySize, isTrue);
      expect(CortexType.bodySize > CortexType.labelSize, isTrue);
      expect(CortexType.labelSize > CortexType.captionSize, isTrue);
    });

    test('motion durations ascend, and breathing is the slowest', () {
      expect(CortexMotion.instant < CortexMotion.fast, isTrue);
      expect(CortexMotion.fast < CortexMotion.normal, isTrue);
      expect(CortexMotion.normal < CortexMotion.slow, isTrue);
      expect(CortexMotion.slow < CortexMotion.breath, isTrue);
    });

    test('the touch target is Material\'s minimum', () {
      expect(CortexSize.touchTarget, greaterThanOrEqualTo(48));
      for (final size in MascotSize.values) {
        expect(size.diameter, greaterThanOrEqualTo(CortexSpace.xxl));
      }
    });
  });

  group('no magic numbers outside lib/design', () {
    test('no widget file carries a raw construction number', () {
      final offenders = <String>[];
      for (final file in nonDesignSources()) {
        final lines = file.readAsLinesSync();
        for (var i = 0; i < lines.length; i++) {
          final code = lines[i].split('//').first;
          // A named constant is the opposite of a magic number: a timeout or a
          // poll interval is allowed to live beside the behaviour it times.
          if (RegExp(r'^\s*(?:static\s+)?const\s+[^=]*=').hasMatch(code)) {
            continue;
          }
          for (final pattern in magicNumberPatterns) {
            if (pattern.hasMatch(code)) {
              offenders.add('${file.path}:${i + 1}: ${lines[i].trim()}');
              break;
            }
          }
        }
      }
      expect(offenders, isEmpty, reason: offenders.join('\n'));
    });

    test('the scanner is able to fail', () {
      final probe = 'Container(padding: const EdgeInsets.all(13));';
      expect(magicNumberPatterns.any((pattern) => pattern.hasMatch(probe)), isTrue);
    });
  });

  group('mascot assets', () {
    for (final asset in <String>[
      'assets/cortex-mascot.png',
      'assets/cortex-mascot-thinking.png',
    ]) {
      test('$asset exists, is a PNG and is at most 1024 px on its long edge', () {
        final file = File(asset);
        expect(file.existsSync(), isTrue);
        final bytes = file.readAsBytesSync();
        // PNG signature.
        expect(bytes.sublist(0, 8), <int>[137, 80, 78, 71, 13, 10, 26, 10]);
        final header = ByteData.sublistView(Uint8List.fromList(bytes.sublist(16, 24)));
        final width = header.getUint32(0);
        final height = header.getUint32(4);
        expect(width <= 1024 && height <= 1024, isTrue, reason: '$width x $height');
        expect(bytes.length, lessThan(1500000), reason: 'the file still ships 1.5 MB');
      });
    }
  });
}
