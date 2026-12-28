/// The home widget: the one-way `cortex/widget` writes the app makes so the
/// native widget can mirror presence and the last health answer.
///
/// The channel is wrapped in an injectable seam so tests never touch a real
/// `MethodChannel`, and a build without the channel drops the writes.
library;

import 'dart:async';

import 'package:flutter/services.dart';

import '../../design/mascot.dart';

/// The health answers the widget can show.
enum WidgetHealthStatus { healthy, unhealthy, offline }

/// One health answer to mirror: the status, an optional server version and the
/// moment the app observed it.
class WidgetHealth {
  const WidgetHealth({required this.status, this.version, required this.at});

  final WidgetHealthStatus status;
  final String? version;
  final DateTime at;
}

/// The writes the app pushes to the native widget.
abstract interface class WidgetBridge {
  /// The paired base URL, or null when unpaired.
  Future<void> setPairing(String? baseUrl);

  /// The mascot's current state.
  Future<void> setMascotState(MascotState state);

  /// The app's latest health answer.
  Future<void> setHealth(WidgetHealth health);
}

/// Pushes over `cortex/widget`; a missing channel (tests, desktop builds) or
/// a platform rejection is swallowed so the app never crashes.
class SystemWidgetBridge implements WidgetBridge {
  const SystemWidgetBridge();

  static const MethodChannel channel = MethodChannel('cortex/widget');

  @override
  Future<void> setPairing(String? baseUrl) =>
      _send('setPairing', WidgetWire.pairing(baseUrl));

  @override
  Future<void> setMascotState(MascotState state) =>
      _send('setMascotState', WidgetWire.mascot(state));

  @override
  Future<void> setHealth(WidgetHealth health) =>
      _send('setHealth', WidgetWire.health(health));

  Future<void> _send(String method, Map<String, Object?> arguments) async {
    try {
      await channel.invokeMethod<void>(method, arguments);
    } on MissingPluginException {
      // No native channel in this build or test.
    } on PlatformException {
      // Native rejected the payload; the stored snapshot stays unchanged.
    }
  }
}

/// The exact channel payloads; pure functions so a test can assert their
/// shape without constructing a channel.
abstract final class WidgetWire {
  static Map<String, Object?> pairing(String? baseUrl) =>
      <String, Object?>{'baseUrl': baseUrl};

  static Map<String, Object?> mascot(MascotState state) =>
      <String, Object?>{'state': state.name};

  static Map<String, Object?> health(WidgetHealth health) => <String, Object?>{
        'status': health.status.name,
        'version': health.version,
        'at': health.at.millisecondsSinceEpoch,
      };
}
