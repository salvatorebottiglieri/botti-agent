/// The two themes, both composed from [CortexColors], [CortexType] and the
/// other tokens. Nothing here invents a colour or a size.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'tokens.dart';

/// Accessors for the design system inside a widget's `build`.
extension CortexThemeAccess on BuildContext {
  CortexColors get cortex => Theme.of(this).extension<CortexColors>() ?? CortexColors.dark;

  TextTheme get cortexText => Theme.of(this).textTheme;
}

/// The application themes.
abstract final class CortexTheme {
  /// Transparent system bars with icons that stay legible on [brightness]:
  /// dark icons on the light theme, light icons on the dark theme.
  static SystemUiOverlayStyle overlayStyle(Brightness brightness) {
    final iconBrightness = brightness == Brightness.light ? Brightness.dark : Brightness.light;
    return SystemUiOverlayStyle(
      statusBarColor: Colors.transparent,
      systemNavigationBarColor: Colors.transparent,
      statusBarIconBrightness: iconBrightness,
      systemNavigationBarIconBrightness: iconBrightness,
    );
  }

  /// Dark is the default: the mascot and the stream are what is watched, and a
  /// dark canvas keeps the salmon the only warm thing on screen.
  static ThemeData dark() => _build(CortexColors.dark, Brightness.dark);

  /// The light theme is composed from the same roles, not hand-picked again.
  static ThemeData light() => _build(CortexColors.light, Brightness.light);

  static ThemeData _build(CortexColors colors, Brightness brightness) {
    final colorScheme = ColorScheme(
      brightness: brightness,
      primary: colors.accent,
      onPrimary: colors.onAccent,
      primaryContainer: colors.accentSoft,
      onPrimaryContainer: colors.textPrimary,
      secondary: colors.accentStrong,
      onSecondary: colors.onAccent,
      secondaryContainer: colors.surfaceRaised,
      onSecondaryContainer: colors.textPrimary,
      tertiary: colors.success,
      onTertiary: colors.canvas,
      error: colors.danger,
      onError: colors.canvas,
      surface: colors.surface,
      onSurface: colors.textPrimary,
      onSurfaceVariant: colors.textSecondary,
      surfaceContainerHighest: colors.surfaceRaised,
      outline: colors.outline,
      outlineVariant: colors.outline,
      shadow: colors.canvas,
      scrim: colors.canvas,
      inverseSurface: colors.textPrimary,
      onInverseSurface: colors.canvas,
    );

    final textTheme = _textTheme(colors);

    return ThemeData(
      useMaterial3: true,
      brightness: brightness,
      colorScheme: colorScheme,
      scaffoldBackgroundColor: colors.canvas,
      canvasColor: colors.canvas,
      textTheme: textTheme,
      extensions: <ThemeExtension<dynamic>>[colors],
      splashFactory: InkSparkle.splashFactory,
      visualDensity: VisualDensity.standard,
      appBarTheme: AppBarTheme(
        backgroundColor: colors.canvas,
        foregroundColor: colors.textPrimary,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        scrolledUnderElevation: 0,
        centerTitle: false,
        titleTextStyle: textTheme.titleMedium,
        systemOverlayStyle: overlayStyle(brightness),
      ),
      dividerTheme: DividerThemeData(color: colors.outline, thickness: CortexSize.hairline),
      iconTheme: IconThemeData(color: colors.textSecondary, size: CortexSpace.xl),
      listTileTheme: ListTileThemeData(
        minTileHeight: CortexSize.touchTarget,
        textColor: colors.textPrimary,
        iconColor: colors.textSecondary,
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          minimumSize: const Size(CortexSize.touchTarget, CortexSize.touchTarget),
          backgroundColor: colors.accent,
          foregroundColor: colors.onAccent,
          textStyle: textTheme.labelLarge,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(CortexRadius.md),
          ),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          minimumSize: const Size(CortexSize.touchTarget, CortexSize.touchTarget),
          foregroundColor: colors.textPrimary,
          side: BorderSide(color: colors.outline, width: CortexSize.hairline),
          textStyle: textTheme.labelLarge,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(CortexRadius.md),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(
          minimumSize: const Size(CortexSize.touchTarget, CortexSize.touchTarget),
          foregroundColor: colors.accent,
          textStyle: textTheme.labelLarge,
        ),
      ),
      chipTheme: ChipThemeData(
        backgroundColor: colors.surfaceRaised,
        selectedColor: colors.accentSoft,
        side: BorderSide(color: colors.outline, width: CortexSize.hairline),
        labelStyle: textTheme.labelLarge,
        padding: const EdgeInsets.symmetric(
          horizontal: CortexSpace.md,
          vertical: CortexSpace.sm,
        ),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(CortexRadius.pill),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: colors.surface,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: CortexSpace.lg,
          vertical: CortexSpace.md,
        ),
        hintStyle: textTheme.bodyMedium?.copyWith(color: colors.textMuted),
        labelStyle: textTheme.bodyMedium?.copyWith(color: colors.textSecondary),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(CortexRadius.md),
          borderSide: BorderSide(color: colors.outline, width: CortexSize.hairline),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(CortexRadius.md),
          borderSide: BorderSide(color: colors.outline, width: CortexSize.hairline),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(CortexRadius.md),
          borderSide: BorderSide(color: colors.accent, width: CortexSize.hairline),
        ),
        errorStyle: textTheme.bodySmall?.copyWith(color: colors.danger),
      ),
      navigationBarTheme: NavigationBarThemeData(
        backgroundColor: colors.surface,
        surfaceTintColor: Colors.transparent,
        indicatorColor: colors.accentSoft,
        height: CortexSize.touchTarget + CortexSpace.lg,
        labelTextStyle: WidgetStatePropertyAll(textTheme.labelMedium),
        iconTheme: WidgetStateProperty.resolveWith(
          (states) => IconThemeData(
            size: CortexSpace.xl,
            color: states.contains(WidgetState.selected)
                ? colors.accent
                : colors.textMuted,
          ),
        ),
      ),
      snackBarTheme: SnackBarThemeData(
        backgroundColor: colors.surfaceRaised,
        contentTextStyle: textTheme.bodyMedium,
        behavior: SnackBarBehavior.floating,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(CortexRadius.md),
        ),
      ),
      progressIndicatorTheme: ProgressIndicatorThemeData(color: colors.accent),
      switchTheme: SwitchThemeData(
        thumbColor: WidgetStateProperty.resolveWith(
          (states) => states.contains(WidgetState.selected) ? colors.onAccent : colors.neutral,
        ),
        trackColor: WidgetStateProperty.resolveWith(
          (states) => states.contains(WidgetState.selected) ? colors.accent : colors.surfaceRaised,
        ),
      ),
    );
  }

  static TextTheme _textTheme(CortexColors colors) {
    return TextTheme(
      displaySmall: CortexType.display.copyWith(color: colors.textPrimary),
      titleLarge: CortexType.title.copyWith(color: colors.textPrimary),
      titleMedium: CortexType.headline.copyWith(color: colors.textPrimary),
      bodyLarge: CortexType.body.copyWith(color: colors.textPrimary),
      bodyMedium: CortexType.body.copyWith(color: colors.textSecondary),
      bodySmall: CortexType.caption.copyWith(color: colors.textMuted),
      labelLarge: CortexType.label.copyWith(color: colors.textPrimary),
      labelMedium: CortexType.caption.copyWith(color: colors.textSecondary),
      labelSmall: CortexType.caption.copyWith(color: colors.textMuted),
    );
  }
}
