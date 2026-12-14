/// The design system's constants: colour ramp, type scale, spacing, radii,
/// elevation and motion.
///
/// Every widget reads its numbers from here; a literal in a widget file is a
/// defect (pinned by `test/no_magic_numbers_test.dart`). The tokens are plain
/// Dart so they can be unit-tested and inspected without a widget tree.
library;

import 'package:flutter/material.dart';

/// The dark ramp is the app's default; the light ramp is composed from the
/// same roles so a token rename cannot leave one theme behind.
@immutable
class CortexColors extends ThemeExtension<CortexColors> {
  const CortexColors({
    required this.canvas,
    required this.surface,
    required this.surfaceRaised,
    required this.outline,
    required this.textPrimary,
    required this.textSecondary,
    required this.textMuted,
    required this.accent,
    required this.accentStrong,
    required this.accentSoft,
    required this.onAccent,
    required this.success,
    required this.warning,
    required this.danger,
    required this.neutral,
  });

  /// The page behind everything.
  final Color canvas;

  /// A card resting on the canvas.
  final Color surface;

  /// A card that must read above its neighbours (a frozen consent card).
  final Color surfaceRaised;

  /// Hairlines and card borders.
  final Color outline;

  final Color textPrimary;
  final Color textSecondary;
  final Color textMuted;

  /// The mascot's salmon: the one accent that means "Cortex".
  final Color accent;
  final Color accentStrong;
  final Color accentSoft;
  final Color onAccent;

  /// Component and tool outcomes.
  final Color success;
  final Color warning;
  final Color danger;
  final Color neutral;

  static const dark = CortexColors(
    canvas: Color(0xFF12100F),
    surface: Color(0xFF1B1817),
    surfaceRaised: Color(0xFF241F1E),
    outline: Color(0xFF3A3230),
    textPrimary: Color(0xFFF5EFEA),
    textSecondary: Color(0xFFC4B7B0),
    textMuted: Color(0xFF9A8E86),
    accent: Color(0xFFE0867B),
    accentStrong: Color(0xFFF0A197),
    accentSoft: Color(0xFF38221F),
    onAccent: Color(0xFF1A1010),
    success: Color(0xFF6DC79A),
    warning: Color(0xFFE7B75B),
    danger: Color(0xFFEC7A72),
    neutral: Color(0xFF9A8E86),
  );

  static const light = CortexColors(
    canvas: Color(0xFFFBF6F2),
    surface: Color(0xFFFFFFFF),
    surfaceRaised: Color(0xFFF3E9E3),
    outline: Color(0xFFE0D2C9),
    textPrimary: Color(0xFF221B18),
    textSecondary: Color(0xFF5B4C45),
    textMuted: Color(0xFF726259),
    accent: Color(0xFFB0524C),
    accentStrong: Color(0xFF8F3E39),
    accentSoft: Color(0xFFF6E1DC),
    onAccent: Color(0xFFFFFFFF),
    success: Color(0xFF2E7D5B),
    warning: Color(0xFF8A6114),
    danger: Color(0xFFB3342C),
    neutral: Color(0xFF6B5B53),
  );

  @override
  CortexColors copyWith({
    Color? canvas,
    Color? surface,
    Color? surfaceRaised,
    Color? outline,
    Color? textPrimary,
    Color? textSecondary,
    Color? textMuted,
    Color? accent,
    Color? accentStrong,
    Color? accentSoft,
    Color? onAccent,
    Color? success,
    Color? warning,
    Color? danger,
    Color? neutral,
  }) {
    return CortexColors(
      canvas: canvas ?? this.canvas,
      surface: surface ?? this.surface,
      surfaceRaised: surfaceRaised ?? this.surfaceRaised,
      outline: outline ?? this.outline,
      textPrimary: textPrimary ?? this.textPrimary,
      textSecondary: textSecondary ?? this.textSecondary,
      textMuted: textMuted ?? this.textMuted,
      accent: accent ?? this.accent,
      accentStrong: accentStrong ?? this.accentStrong,
      accentSoft: accentSoft ?? this.accentSoft,
      onAccent: onAccent ?? this.onAccent,
      success: success ?? this.success,
      warning: warning ?? this.warning,
      danger: danger ?? this.danger,
      neutral: neutral ?? this.neutral,
    );
  }

  @override
  CortexColors lerp(ThemeExtension<CortexColors>? other, double t) {
    if (other is! CortexColors) return this;
    return CortexColors(
      canvas: Color.lerp(canvas, other.canvas, t)!,
      surface: Color.lerp(surface, other.surface, t)!,
      surfaceRaised: Color.lerp(surfaceRaised, other.surfaceRaised, t)!,
      outline: Color.lerp(outline, other.outline, t)!,
      textPrimary: Color.lerp(textPrimary, other.textPrimary, t)!,
      textSecondary: Color.lerp(textSecondary, other.textSecondary, t)!,
      textMuted: Color.lerp(textMuted, other.textMuted, t)!,
      accent: Color.lerp(accent, other.accent, t)!,
      accentStrong: Color.lerp(accentStrong, other.accentStrong, t)!,
      accentSoft: Color.lerp(accentSoft, other.accentSoft, t)!,
      onAccent: Color.lerp(onAccent, other.onAccent, t)!,
      success: Color.lerp(success, other.success, t)!,
      warning: Color.lerp(warning, other.warning, t)!,
      danger: Color.lerp(danger, other.danger, t)!,
      neutral: Color.lerp(neutral, other.neutral, t)!,
    );
  }
}

/// Spacing steps, in logical pixels.
abstract final class CortexSpace {
  static const double none = 0;
  static const double xxs = 2;
  static const double xs = 4;
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
  static const double xxl = 32;
  static const double xxxl = 48;

  /// The gutter the page content keeps from the screen edge.
  static const double pageGutter = lg;

  /// The gap between two stacked conversation parts.
  static const double partGap = md;
}

/// Corner radii.
abstract final class CortexRadius {
  static const double sm = 8;
  static const double md = 12;
  static const double lg = 16;
  static const double xl = 24;
  static const double pill = 999;
}

/// Sizes the layout depends on: touch targets and the mascot.
abstract final class CortexSize {
  /// Material's minimum interactive target, and the app's floor for one.
  static const double touchTarget = 48;

  /// A status dot.
  static const double dot = 10;

  /// The mascot in a header, a card or a full empty state.
  static const double mascotInline = 40;
  static const double mascotCard = 96;
  static const double mascotHero = 160;

  /// The rule that marks a quote block.
  static const double quoteBar = 3;

  /// The column a list's bullet or number sits in.
  static const double listMarkerWidth = 24;

  /// A border hairline.
  static const double hairline = 1;

  /// The reading column's cap on a tablet.
  static const double maxContentWidth = 640;

  /// The streaming caret.
  static const double caretWidth = 2;
  static const double caretHeight = 18;

  /// The tallest a bottom sheet may grow, as a fraction of the screen.
  static const double sheetMaxHeightFraction = 0.9;

  /// How close to the bottom the list must be for new text to follow it;
  /// further up, the user is reading and the list leaves them there.
  static const double scrollFollowSlop = 80;
}

/// Elevation, as shadow specifications. Dark mode leans on surface contrast,
/// not shadow; the light theme can afford more.
abstract final class CortexElevation {
  static const List<BoxShadow> none = <BoxShadow>[];

  static const List<BoxShadow> low = <BoxShadow>[
    BoxShadow(color: Color(0x14000000), blurRadius: 4, offset: Offset(0, 1)),
  ];

  static const List<BoxShadow> mid = <BoxShadow>[
    BoxShadow(color: Color(0x1F000000), blurRadius: 12, offset: Offset(0, 4)),
  ];
}

/// Motion durations and curves. One place decides how the app moves.
abstract final class CortexMotion {
  /// A state change with nothing to animate.
  static const Duration instant = Duration(milliseconds: 90);

  /// A hover, a chip press.
  static const Duration fast = Duration(milliseconds: 150);

  /// A card resolving, a part entering.
  static const Duration normal = Duration(milliseconds: 240);

  /// A screen or a banner.
  static const Duration slow = Duration(milliseconds: 420);

  /// One breath of the mascot — slow on purpose.
  static const Duration breath = Duration(milliseconds: 3800);

  /// The caret's blink half-cycle.
  static const Duration caretBlink = Duration(milliseconds: 700);

  /// How far a live marker fades between breaths (the reasoning row's dot).
  static const double breathMinOpacity = 0.35;

  /// Goal polling while a goal is open.
  static const Duration goalPoll = Duration(seconds: 2);

  static const Curve standard = Curves.easeOutCubic;
  static const Curve entrance = Curves.easeOutBack;
  static const Curve exit = Curves.easeInCubic;
  static const Curve breathCurve = Curves.easeInOutSine;
}

/// The type scale. Sizes are logical pixels at text scale 1.0; every style
/// scales through `MediaQuery.textScaler` like the rest of the app.
abstract final class CortexType {
  static const double displaySize = 28;
  static const double titleSize = 22;
  static const double headlineSize = 18;
  static const double bodySize = 15;
  static const double labelSize = 13;
  static const double captionSize = 12;
  static const double monoSize = 13;

  static const double displayHeight = 1.2;
  static const double titleHeight = 1.25;
  static const double headlineHeight = 1.3;
  static const double bodyHeight = 1.45;
  static const double labelHeight = 1.3;
  static const double monoHeight = 1.4;

  static const FontWeight regular = FontWeight.w400;
  static const FontWeight medium = FontWeight.w500;
  static const FontWeight semibold = FontWeight.w600;

  static const TextStyle display = TextStyle(
    fontSize: displaySize,
    height: displayHeight,
    fontWeight: semibold,
    letterSpacing: -0.4,
  );

  static const TextStyle title = TextStyle(
    fontSize: titleSize,
    height: titleHeight,
    fontWeight: semibold,
    letterSpacing: -0.2,
  );

  static const TextStyle headline = TextStyle(
    fontSize: headlineSize,
    height: headlineHeight,
    fontWeight: medium,
  );

  static const TextStyle body = TextStyle(
    fontSize: bodySize,
    height: bodyHeight,
    fontWeight: regular,
  );

  static const TextStyle label = TextStyle(
    fontSize: labelSize,
    height: labelHeight,
    fontWeight: medium,
    letterSpacing: 0.1,
  );

  static const TextStyle caption = TextStyle(
    fontSize: captionSize,
    height: labelHeight,
    fontWeight: regular,
    letterSpacing: 0.2,
  );

  static const TextStyle mono = TextStyle(
    fontSize: monoSize,
    height: monoHeight,
    fontFamily: 'monospace',
    fontWeight: regular,
  );
}
