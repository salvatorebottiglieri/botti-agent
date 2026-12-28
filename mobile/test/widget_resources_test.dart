/// The Android resources that back the launcher shortcuts and, later, the
/// home widget: declarations that must match the contract.
library;

import 'dart:io';
import 'dart:typed_data';

import 'package:cortex_mobile/design/mascot.dart';
import 'package:cortex_mobile/design/tokens.dart';
import 'package:flutter/material.dart';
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

/// All `<color name="...">#RRGGBB</color>` entries in a values file.
Map<String, String> colorResources(String xml) {
  return <String, String>{
    for (final match in RegExp(r'<color\s+name="([^"]+)"\s*>([^<]*)</color>').allMatches(xml))
      match.group(1)!: match.group(2)!.trim().toUpperCase(),
  };
}

/// All `<dimen name="...">value</dimen>` entries in a values file.
Map<String, String> dimenResources(String xml) {
  return <String, String>{
    for (final match in RegExp(r'<dimen\s+name="([^"]+)"\s*>([^<]*)</dimen>').allMatches(xml))
      match.group(1)!: match.group(2)!.trim(),
  };
}

/// `#RRGGBB` of a Dart colour token.
String hexOf(Color color) {
  final argb = color.toARGB32();
  return '#${(argb & 0xFFFFFF).toRadixString(16).padLeft(6, '0').toUpperCase()}';
}

/// The single `<name ...>` tag in [xml].
String singleTag(String xml, String name) {
  final tags = tagsNamed(xml, name);
  expect(tags, hasLength(1), reason: 'expected one <$name> tag');
  return tags.single;
}

/// The `<receiver ...>...</receiver>` block for [receiverName].
String receiverBlock(String manifest, String receiverName) {
  final blocks = RegExp(r'<receiver\b[\s\S]*?</receiver>')
      .allMatches(manifest)
      .map((match) => match.group(0)!)
      .toList(growable: false);
  return blocks.singleWhere((block) {
    final start = RegExp(r'<receiver\b[^>]*>').firstMatch(block)!.group(0)!;
    return attributesOf(start)['android:name'] == receiverName;
  });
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

/// How often [needle] occurs in [source].
int countOccurrencesForTest(String source, String needle) {
  var count = 0;
  var start = 0;
  while (true) {
    final index = source.indexOf(needle, start);
    if (index < 0) return count;
    count++;
    start = index + needle.length;
  }
}

/// The drawable a `when` mapping function resolves for [state].
String whenDrawable(String kotlin, String functionName, String state) {
  final body = functionBody(kotlin, functionName);
  final branch = RegExp(
    r'((?:"[^"]+"\s*(?:,\s*"[^"]+")*)|else)\s*->\s*R\.drawable\.([A-Za-z0-9_]+)',
  );
  String? fallback;
  for (final match in branch.allMatches(body)) {
    final condition = match.group(1)!;
    final drawable = match.group(2)!;
    if (condition == 'else') {
      fallback = drawable;
      continue;
    }
    final states = RegExp(r'"([^"]+)"')
        .allMatches(condition)
        .map((stateMatch) => stateMatch.group(1)!)
        .toList(growable: false);
    if (states.contains(state)) return drawable;
  }
  expect(fallback, isNotNull, reason: 'no else branch in $functionName');
  return fallback!;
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

  group('home widget', () {
    test('widget_receiver_and_provider_info_match_contract', () {
      final info = readResource('res/xml/cortex_widget_info.xml');
      final tag = singleTag(info, 'appwidget-provider');
      final attrs = attributesOf(tag);
      expect(attrs['android:minWidth'], '110dp');
      expect(attrs['android:minHeight'], '110dp');
      expect(attrs['android:updatePeriodMillis'], '0');
      expect(attrs['android:initialLayout'], '@layout/cortex_widget');
      expect(attrs['android:description'], '@string/widget_description');
      expect(attrs['android:resizeMode'], contains('horizontal'));
      expect(attrs['android:resizeMode'], contains('vertical'));
      if (attrs.containsKey('android:targetCellWidth')) {
        expect(attrs['android:targetCellWidth'], '2');
      }
      if (attrs.containsKey('android:targetCellHeight')) {
        expect(attrs['android:targetCellHeight'], '2');
      }

      final manifest = readResource('AndroidManifest.xml');
      final receiver = receiverBlock(manifest, '.CortexWidgetProvider');
      final start = RegExp(r'<receiver\b[^>]*>').firstMatch(receiver)!.group(0)!;
      final receiverAttrs = attributesOf(start);
      expect(receiverAttrs['android:exported'], 'false');

      final actions = RegExp(r'<action\s+android:name="([^"]+)"\s*/>')
          .allMatches(receiver)
          .map((match) => match.group(1)!)
          .toList(growable: false);
      expect(actions, contains('android.appwidget.action.APPWIDGET_UPDATE'));

      final metaData = tagsNamed(receiver, 'meta-data').map(attributesOf).toList();
      expect(
        metaData.any(
          (attributes) =>
              attributes['android:name'] == 'android.appwidget.provider' &&
              attributes['android:resource'] == '@xml/cortex_widget_info',
        ),
        isTrue,
        reason: 'the widget receiver must point at its provider info',
      );
    });

    test('widget_tokens_match_dart_tokens', () {
      final tokens = readResource('res/values/cortex_widget_tokens.xml');
      final colors = colorResources(tokens);
      final dark = CortexColors.dark;
      final expectedColors = <String, Color>{
        'cortex_widget_canvas': dark.canvas,
        'cortex_widget_surface': dark.surface,
        'cortex_widget_surface_raised': dark.surfaceRaised,
        'cortex_widget_outline': dark.outline,
        'cortex_widget_text_primary': dark.textPrimary,
        'cortex_widget_text_secondary': dark.textSecondary,
        'cortex_widget_text_muted': dark.textMuted,
        'cortex_widget_accent': dark.accent,
        'cortex_widget_success': dark.success,
        'cortex_widget_danger': dark.danger,
      };
      for (final entry in expectedColors.entries) {
        expect(
          colors[entry.key],
          hexOf(entry.value),
          reason: '${entry.key} mirrors CortexColors.dark',
        );
      }

      final dimens = dimenResources(tokens);
      expect(dimens['cortex_widget_space_xs'], '${CortexSpace.xs.toInt()}dp');
      expect(dimens['cortex_widget_space_sm'], '${CortexSpace.sm.toInt()}dp');
      expect(dimens['cortex_widget_space_md'], '${CortexSpace.md.toInt()}dp');
      expect(dimens['cortex_widget_space_lg'], '${CortexSpace.lg.toInt()}dp');
      expect(dimens['cortex_widget_radius_lg'], '${CortexRadius.lg.toInt()}dp');
      expect(dimens['cortex_widget_hairline'], '${CortexSize.hairline.toInt()}dp');
      expect(dimens['cortex_widget_mascot_size'], '${CortexSize.mascotInline.toInt()}dp');
      expect(dimens['cortex_widget_touch_target'], '${CortexSize.touchTarget.toInt()}dp');
      expect(dimens['cortex_widget_touch_target'], '48dp');
      expect(dimens['cortex_widget_type_label'], '${CortexType.labelSize.toInt()}sp');
      expect(dimens['cortex_widget_type_caption'], '${CortexType.captionSize.toInt()}sp');

      // The layout and drawables read token resources, never raw values.
      final layout = readResource('res/layout/cortex_widget.xml');
      for (final reference in <String>[
        '@drawable/cortex_widget_background',
        '@dimen/cortex_widget_space_md',
        '@dimen/cortex_widget_mascot_size',
        '@dimen/cortex_widget_type_label',
        '@color/cortex_widget_text_muted',
        '@dimen/cortex_widget_type_caption',
        '@color/cortex_widget_text_secondary',
        '@dimen/cortex_widget_touch_target',
      ]) {
        expect(layout, contains(reference), reason: 'layout uses $reference');
      }
      expect(
        RegExp(r'#[0-9A-Fa-f]{6,8}').hasMatch(layout),
        isFalse,
        reason: 'layout must not carry raw colours',
      );

      final background = readResource('res/drawable/cortex_widget_background.xml');
      expect(background, contains('@color/cortex_widget_surface'));
      expect(background, contains('@color/cortex_widget_outline'));
      expect(background, contains('@dimen/cortex_widget_radius_lg'));

      for (final state in MascotState.values) {
        final ring = readResource('res/drawable/cortex_widget_ring_${state.name}.xml');
        expect(ring, contains('android:shape="oval"'));
        expect(ring, contains('@dimen/cortex_widget_hairline'));
        expect(
          RegExp(r'#[0-9A-Fa-f]{6,8}').hasMatch(ring),
          isFalse,
          reason: 'ring ${state.name} must use a token colour',
        );
      }
    });

    test('widget_mascot_pose_and_ring_follow_mascot_state', () {
      final kotlin = File(
        '$_main/kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt',
      ).readAsStringSync();
      final colors = colorResources(readResource('res/values/cortex_widget_tokens.xml'));

      for (final state in MascotState.values) {
        final expectedMascot = state.asset.contains('thinking')
            ? 'cortex_widget_mascot_thinking'
            : 'cortex_widget_mascot';
        expect(
          whenDrawable(kotlin, 'mascotFor', state.name),
          expectedMascot,
          reason: 'mascot pose for ${state.name}',
        );

        final expectedRing = switch (state) {
          MascotState.idle => 'cortex_widget_ring_idle',
          MascotState.thinking => 'cortex_widget_ring_thinking',
          MascotState.acting => 'cortex_widget_ring_acting',
          MascotState.error => 'cortex_widget_ring_error',
        };
        expect(
          whenDrawable(kotlin, 'ringFor', state.name),
          expectedRing,
          reason: 'ring drawable for ${state.name}',
        );

        final ringXml = readResource('res/drawable/$expectedRing.xml');
        final colorName = RegExp(r'@color/([A-Za-z0-9_]+)').firstMatch(ringXml)!.group(1)!;
        expect(
          colors[colorName],
          hexOf(state.ringColor(CortexColors.dark)),
          reason: 'ring colour for ${state.name}',
        );
      }

      // The content description carries the mascot semantics label and status.
      expect(kotlin, contains('setContentDescription'));
      final strings = stringResources(readResource('res/values/strings.xml'));
      for (final state in MascotState.values) {
        expect(strings['widget_semantics_${state.name}'], state.semanticsLabel);
      }
    });

    test('widget_strings_and_layout_cover_the_presence_states', () {
      final strings = stringResources(readResource('res/values/strings.xml'));
      expect(strings['widget_description'], isNotEmpty);
      expect(strings['widget_status_not_paired'], 'Not paired');
      expect(strings['widget_status_not_checked'], 'Not checked');
      expect(strings['widget_status_not_checked_hint'], 'tap ↻ to check');
      expect(strings['widget_status_checking'], 'Checking…');
      expect(strings['widget_status_healthy'], 'healthy');
      expect(strings['widget_status_unhealthy'], 'unhealthy');
      expect(strings['widget_status_offline'], 'offline');
      expect(strings['widget_refresh_description'], 'Refresh health');
      expect(strings['widget_secondary_format'], 'v%1\$s · %2\$s');
      expect(strings['widget_time_format'], 'HH:mm');

      // The shortcut labels are unchanged beside the widget strings.
      for (final expected in expectedShortcuts.values) {
        expect(strings[expected.labelKey], expected.label);
      }

      final layout = readResource('res/layout/cortex_widget.xml');
      for (final id in <String>[
        'cortex_widget_root',
        'cortex_widget_mascot',
        'cortex_widget_ring',
        'cortex_widget_status',
        'cortex_widget_secondary',
      ]) {
        expect(layout, contains('@+id/$id'), reason: 'layout declares $id');
      }
      expect(layout, contains('@+id/cortex_widget_refresh'));
      expect(layout, contains('@string/widget_refresh_description'));
    });

    test('every_widget_state_has_label_and_colour', () {
      final strings = stringResources(readResource('res/values/strings.xml'));
      final expectedLabels = <String, String>{
        'widget_status_not_paired': 'Not paired',
        'widget_status_not_checked': 'Not checked',
        'widget_status_checking': 'Checking…',
        'widget_status_healthy': 'healthy',
        'widget_status_unhealthy': 'unhealthy',
        'widget_status_offline': 'offline',
        'widget_status_not_checked_hint': 'tap ↻ to check',
        'widget_refresh_description': 'Refresh health',
      };
      for (final entry in expectedLabels.entries) {
        expect(strings[entry.key], entry.value, reason: 'label ${entry.key}');
      }

      final colors = colorResources(readResource('res/values/cortex_widget_tokens.xml'));
      for (final token in <String>[
        'cortex_widget_success',
        'cortex_widget_danger',
        'cortex_widget_text_muted',
      ]) {
        expect(colors[token], isNotNull, reason: '$token colour token must exist');
      }

      final kotlin = readResource(
        'kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt',
      );
      final statusText = functionBody(kotlin, 'statusText');
      for (final label in <String>[
        'widget_status_not_paired',
        'widget_status_checking',
        'widget_status_not_checked',
        'widget_status_healthy',
        'widget_status_unhealthy',
        'widget_status_offline',
      ]) {
        expect(statusText, contains(label), reason: 'statusText renders $label');
      }
      expect(
        statusText.indexOf('widget_status_not_paired'),
        lessThan(statusText.indexOf('widget_status_checking')),
        reason: 'Not paired wins over Checking…',
      );

      final statusColor = functionBody(kotlin, 'statusColor');
      expect(statusColor, contains('refreshing'));
      expect(statusColor, contains('baseUrl == null'));
      expect(
        RegExp(r'HEALTHY\s*->\s*R\.color\.cortex_widget_success')
            .hasMatch(statusColor),
        isTrue,
        reason: 'healthy maps to the success token',
      );
      expect(
        RegExp(r'UNHEALTHY[\s\S]*?OFFLINE[\s\S]*?->\s*R\.color\.cortex_widget_danger')
                .hasMatch(statusColor) ||
            RegExp(r'OFFLINE\s*->\s*R\.color\.cortex_widget_danger')
                .hasMatch(statusColor),
        isTrue,
        reason: 'unhealthy/offline map to the danger token',
      );
      expect(
        countOccurrencesForTest(statusColor, 'cortex_widget_text_muted'),
        greaterThanOrEqualTo(2),
        reason: 'Not paired/Not checked/Checking… map to muted',
      );

      final buildViews = functionBody(kotlin, 'buildViews');
      expect(buildViews, contains('cortex_widget_refresh'));
      expect(buildViews, contains('refreshIntent(context)'));
      expect(buildViews, contains('View.VISIBLE'));
      expect(buildViews, contains('View.GONE'));
      expect(buildViews, contains('refreshing'));
      expect(kotlin, contains('effectiveHealth(state.appHealth, state.widgetHealth)'));
    });

    test('widget_declares_no_periodic_update', () {
      final info = readResource('res/xml/cortex_widget_info.xml');
      final attrs = attributesOf(singleTag(info, 'appwidget-provider'));
      expect(attrs['android:updatePeriodMillis'], '0');

      final kotlin = readResource(
        'kotlin/com/cortex/cortex_mobile/CortexWidgetProvider.kt',
      );
      for (final banned in <String>[
        'AlarmManager',
        'JobScheduler',
        'WorkManager',
        'postDelayed',
        'scheduleAtFixedRate',
      ]) {
        expect(kotlin, isNot(contains(banned)), reason: 'no periodic wakeup via $banned');
      }
    });

    test('widget_assets_and_touch_target', () {
      for (final name in <String>[
        'cortex_widget_mascot.png',
        'cortex_widget_mascot_thinking.png',
      ]) {
        final file = File('$_main/res/drawable-nodpi/$name');
        expect(file.existsSync(), isTrue, reason: '$name must ship');
        final bytes = file.readAsBytesSync();
        expect(bytes.sublist(0, 8), <int>[137, 80, 78, 71, 13, 10, 26, 10]);
        final header = ByteData.sublistView(Uint8List.fromList(bytes.sublist(16, 24)));
        final width = header.getUint32(0);
        final height = header.getUint32(4);
        expect(
          width > height ? width : height,
          lessThanOrEqualTo(256),
          reason: '$name long edge must not exceed 256 px',
        );
      }

      final dimens = dimenResources(readResource('res/values/cortex_widget_tokens.xml'));
      final layout = readResource('res/layout/cortex_widget.xml');
      final refreshTags = tagsNamed(layout, 'TextView')
          .where((tag) => tag.contains('@+id/cortex_widget_refresh'))
          .toList(growable: false);
      expect(refreshTags, hasLength(1), reason: 'one refresh control in the layout');
      final attrs = attributesOf(refreshTags.single);
      expect(attrs['android:contentDescription'], '@string/widget_refresh_description');
      expect(attrs['android:clickable'], 'true');

      int resolveDp(String value) {
        if (value.endsWith('dp')) {
          return int.parse(value.substring(0, value.length - 2));
        }
        expect(value.startsWith('@dimen/'), isTrue, reason: 'unexpected size $value');
        final dimen = dimens[value.substring('@dimen/'.length)];
        expect(dimen, isNotNull, reason: 'unknown dimen $value');
        expect(dimen!.endsWith('dp'), isTrue, reason: '$value must be dp');
        return int.parse(dimen.substring(0, dimen.length - 2));
      }

      final widthAttr = attrs['android:layout_width'];
      final heightAttr = attrs['android:layout_height'];
      final hasLayoutSize = widthAttr != null && heightAttr != null;
      final hasMinSize = attrs['android:minWidth'] != null && attrs['android:minHeight'] != null;
      expect(
        hasLayoutSize || hasMinSize,
        isTrue,
        reason: '48 dp target must come from layout width/height or minWidth/minHeight',
      );
      if (hasLayoutSize) {
        expect(resolveDp(widthAttr), greaterThanOrEqualTo(48));
        expect(resolveDp(heightAttr), greaterThanOrEqualTo(48));
      }
      if (attrs['android:minWidth'] != null) {
        expect(resolveDp(attrs['android:minWidth']!), greaterThanOrEqualTo(48));
      }
      if (attrs['android:minHeight'] != null) {
        expect(resolveDp(attrs['android:minHeight']!), greaterThanOrEqualTo(48));
      }

      // Exactly the three shortcuts, with manifest meta-data and widget receiver.
      final shortcuts = shortcutBlocks(readResource('res/xml/shortcuts.xml'));
      expect(shortcuts, hasLength(3));
      expect(
        shortcuts
            .map((block) => attributesOf(
                  RegExp(r'<shortcut\b[^>]*>').firstMatch(block)!.group(0)!,
                )['android:shortcutId'])
            .toList(growable: false),
        <String>['new_chat', 'goals', 'status'],
      );

      final manifest = readResource('AndroidManifest.xml');
      final activity = activityBlock(manifest, '.MainActivity');
      final activityMeta = tagsNamed(activity, 'meta-data').map(attributesOf).toList();
      expect(
        activityMeta.any(
          (attributes) =>
              attributes['android:name'] == 'android.app.shortcuts' &&
              attributes['android:resource'] == '@xml/shortcuts',
        ),
        isTrue,
        reason: 'MainActivity declares the shortcuts meta-data',
      );

      final receiver = receiverBlock(manifest, '.CortexWidgetProvider');
      final receiverStart = RegExp(r'<receiver\b[^>]*>').firstMatch(receiver)!.group(0)!;
      expect(attributesOf(receiverStart)['android:exported'], 'false');
      final receiverMeta = tagsNamed(receiver, 'meta-data').map(attributesOf).toList();
      expect(
        receiverMeta.any(
          (attributes) =>
              attributes['android:name'] == 'android.appwidget.provider' &&
              attributes['android:resource'] == '@xml/cortex_widget_info',
        ),
        isTrue,
        reason: 'the widget receiver points at its provider info',
      );
    });

    test('widget_assets_are_256px_png_copies', () {
      const copies = <String, String>{
        'cortex_widget_mascot.png': 'assets/cortex-mascot.png',
        'cortex_widget_mascot_thinking.png': 'assets/cortex-mascot-thinking.png',
      };
      for (final entry in copies.entries) {
        final copy = File('$_main/res/drawable-nodpi/${entry.key}');
        expect(copy.existsSync(), isTrue, reason: '${entry.key} must ship');
        final bytes = copy.readAsBytesSync();
        expect(bytes.sublist(0, 8), <int>[137, 80, 78, 71, 13, 10, 26, 10]);
        final header = ByteData.sublistView(Uint8List.fromList(bytes.sublist(16, 24)));
        final width = header.getUint32(0);
        final height = header.getUint32(4);
        expect(
          width > height ? width : height,
          256,
          reason: '${entry.key} long edge',
        );

        final source = File(entry.value);
        expect(source.existsSync(), isTrue, reason: '${entry.value} exists');
        final sourceBytes = source.readAsBytesSync();
        final sourceHeader =
            ByteData.sublistView(Uint8List.fromList(sourceBytes.sublist(16, 24)));
        final sourceWidth = sourceHeader.getUint32(0);
        final sourceHeight = sourceHeader.getUint32(4);
        expect(
          (width / height - sourceWidth / sourceHeight).abs(),
          lessThan(0.02),
          reason: '${entry.key} preserves its aspect ratio',
        );
      }
    });
  });
}
