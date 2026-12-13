/// Haptic accents, gated on the system's own haptics setting.
///
/// Android exposes "touch feedback" as `View.isHapticFeedbackEnabled()`; the
/// Flutter engine does not surface it, so `MainActivity` answers it over a
/// method channel. The check fails open (haptics on) for a build without the
/// channel, and the app-level switch still wins.
library;

import 'dart:async';

import 'package:flutter/services.dart';

/// One accent strength.
enum HapticPulse {
  /// A chip press, an option tapped.
  selection,

  /// The mascot changed state.
  light,

  /// A turn failed.
  medium,
}

/// Reads the platform setting.
abstract interface class HapticsPlatform {
  /// Whether the user has touch feedback enabled.
  Future<bool> isEnabled();
}

/// Asks Android; falls back to enabled when the channel is missing (tests,
/// desktop builds, an older MainActivity).
class SystemHapticsPlatform implements HapticsPlatform {
  const SystemHapticsPlatform();

  static const MethodChannel channel = MethodChannel('cortex/haptics');

  @override
  Future<bool> isEnabled() async {
    try {
      return await channel.invokeMethod<bool>('isHapticsEnabled') ?? true;
    } on MissingPluginException {
      return true;
    } on PlatformException {
      return true;
    }
  }
}

/// The thing that actually vibrates; injectable so a test can count pulses.
abstract interface class HapticSink {
  Future<void> selectionClick();

  Future<void> lightImpact();

  Future<void> mediumImpact();
}

/// The real sink: Flutter's platform haptics, which Android itself gates on
/// the system setting.
class FlutterHapticSink implements HapticSink {
  const FlutterHapticSink();

  @override
  Future<void> selectionClick() => HapticFeedback.selectionClick();

  @override
  Future<void> lightImpact() => HapticFeedback.lightImpact();

  @override
  Future<void> mediumImpact() => HapticFeedback.mediumImpact();
}

/// Haptics as the UI calls them: one method, a real check of the system
/// setting, and never an exception.
class Haptics {
  Haptics({
    HapticsPlatform platform = const SystemHapticsPlatform(),
    HapticSink sink = const FlutterHapticSink(),
  })  : _platform = platform,
        _sink = sink;

  final HapticsPlatform _platform;
  final HapticSink _sink;

  /// How long a platform answer is trusted; the setting can change while the
  /// app is in the background.
  static const Duration cacheTtl = Duration(seconds: 5);

  bool? _cached;
  DateTime? _checkedAt;

  /// The system setting, as last read.
  Future<bool> get enabled async {
    final checkedAt = _checkedAt;
    if (_cached != null &&
        checkedAt != null &&
        DateTime.now().difference(checkedAt) < cacheTtl) {
      return _cached!;
    }
    final value = await _platform.isEnabled();
    _cached = value;
    _checkedAt = DateTime.now();
    return value;
  }

  /// Forget the cached answer (on app resume).
  void refresh() {
    _cached = null;
    _checkedAt = null;
  }

  /// Fire [pulse] if the system allows it. Never throws.
  Future<void> pulse(HapticPulse pulse) async {
    if (!await enabled) return;
    try {
      await switch (pulse) {
        HapticPulse.selection => _sink.selectionClick(),
        HapticPulse.light => _sink.lightImpact(),
        HapticPulse.medium => _sink.mediumImpact(),
      };
    } on PlatformException {
      // A device without a vibrator is not an error worth surfacing.
    }
  }
}
