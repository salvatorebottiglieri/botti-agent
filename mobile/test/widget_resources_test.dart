/// The Android resources that back the launcher shortcuts and, later, the
/// home widget: declarations that must match the contract.
library;

import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

const String _main = 'android/app/src/main';

/// The three shortcuts, in the order the launcher offers them.
const Map<String, ({String labelKey, String label, String tab})> expectedShortcuts =
    <String, ({String labelKey, String label, String tab})>{
  'new_chat': (labelKey: 'shortcut_new_chat', label: 'New chat', tab: 'chat'),
  'goals': (labelKey: 'shortcut_goals', label: 'Goals', tab: 'goals'),
  'status': (labelKey: 'shortcut_status', label: 'Status', tab: 'status'),
};

String readResource(String relative) => File('$_main/$relative').readAsStringSync();

/// All XML attributes on one tag, keyed by their qualified name.
Map<String, String> attributesOf(String tag) {
  final attributes = <String, String>{};
  for (final match in RegExp(r'''([\w:]+)\s*=\s*"([^"]*)"''').allMatches(tag)) {
    attributes[match.group(1)!] = match.group(2)!;
  }
  return attributes;
}

/// Every `<tag ...>` (including self-closing) in [xml].
List<String> tagsNamed(String xml, String name) {
  return RegExp('<$name\\b[^>]*>')
      .allMatches(xml)
      .map((match) => match.group(0)!)
      .toList(growable: false);
}

/// Every `<shortcut ...>...</shortcut>` block in `shortcuts.xml`.
List<String> shortcutBlocks(String xml) {
  return RegExp(r'<shortcut\b[\s\S]*?</shortcut>')
      .allMatches(xml)
      .map((match) => match.group(0)!)
      .toList(growable: false);
}

/// The `<activity ...>...</activity>` block for [activityName].
String activityBlock(String manifest, String activityName) {
  final blocks = RegExp(r'<activity\b[\s\S]*?</activity>')
      .allMatches(manifest)
      .map((match) => match.group(0)!)
      .toList(growable: false);
  return blocks.singleWhere((block) {
    final start = RegExp(r'<activity\b[^>]*>').firstMatch(block)!.group(0)!;
    return attributesOf(start)['android:name'] == activityName;
  });
}

/// All `<string name="...">value</string>` entries in a values file.
Map<String, String> stringResources(String xml) {
  return <String, String>{
    for (final match in RegExp(r'<string\s+name="([^"]+)"\s*>([^<]*)</string>').allMatches(xml))
      match.group(1)!: match.group(2)!,
  };
}

void main() {
  group('launcher shortcuts', () {
    test('shortcuts.xml declares exactly the three shortcut ids', () {
      final blocks = shortcutBlocks(readResource('res/xml/shortcuts.xml'));
      expect(blocks, hasLength(3));

      final ids = <String>[];
      for (final block in blocks) {
        final start = RegExp(r'<shortcut\b[^>]*>').firstMatch(block)!.group(0)!;
        final attributes = attributesOf(start);
        expect(attributes['android:enabled'], 'true');
        expect(attributes['android:icon'], '@mipmap/ic_launcher');
        ids.add(attributes['android:shortcutId']!);
      }
      expect(ids, orderedEquals(expectedShortcuts.keys.toList()));
    });

    test('each shortcut label is a string resource with the launcher copy', () {
      final strings = stringResources(readResource('res/values/strings.xml'));
      for (final block in shortcutBlocks(readResource('res/xml/shortcuts.xml'))) {
        final start = RegExp(r'<shortcut\b[^>]*>').firstMatch(block)!.group(0)!;
        final attributes = attributesOf(start);
        final id = attributes['android:shortcutId']!;
        final expected = expectedShortcuts[id]!;
        final shortLabel = attributes['android:shortcutShortLabel']!;
        final longLabel = attributes['android:shortcutLongLabel']!;
        expect(shortLabel, '@string/${expected.labelKey}');
        expect(longLabel, '@string/${expected.labelKey}');
        expect(strings[expected.labelKey], expected.label);
      }
      for (final expected in expectedShortcuts.values) {
        expect(strings[expected.labelKey], expected.label);
      }
    });

    test('each shortcut is an explicit VIEW intent to MainActivity for its tab', () {
      for (final block in shortcutBlocks(readResource('res/xml/shortcuts.xml'))) {
        final start = RegExp(r'<shortcut\b[^>]*>').firstMatch(block)!.group(0)!;
        final id = attributesOf(start)['android:shortcutId']!;
        final expected = expectedShortcuts[id]!;
        final intentTags = tagsNamed(block, 'intent');
        expect(intentTags, hasLength(1), reason: '$id has exactly one intent');
        final intent = attributesOf(intentTags.single);
        expect(intent['android:action'], 'android.intent.action.VIEW');
        expect(intent['android:data'], 'cortex://tab/${expected.tab}');
        expect(intent['android:targetPackage'], 'com.cortex.cortex_mobile');
        expect(intent['android:targetClass'], 'com.cortex.cortex_mobile.MainActivity');
      }
    });

    test('the manifest attaches the shortcuts meta-data to MainActivity', () {
      final manifest = readResource('AndroidManifest.xml');
      final activity = activityBlock(manifest, '.MainActivity');
      final metaData = tagsNamed(activity, 'meta-data').map(attributesOf).toList();
      expect(
        metaData.any(
          (attributes) =>
              attributes['android:name'] == 'android.app.shortcuts' &&
              attributes['android:resource'] == '@xml/shortcuts',
        ),
        isTrue,
        reason: 'MainActivity must declare the android.app.shortcuts meta-data',
      );
    });
  });
}
