/// The UnifiedPush endpoint seam: a registered endpoint is the phone's address
/// for server push, and a message arrives on the same seam.
///
/// The ntfy Android app is the UnifiedPush distributor; the SDK is behind this
/// interface so every test runs with a fake registrar and no distributor.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:unifiedpush/constants.dart' show defaultInstance;
import 'package:unifiedpush/unifiedpush.dart';

/// The seam the notification center registers a device through.
abstract interface class PushEndpointRegistrar {
  /// Ask the distributor to register this app. Best effort: no distributor is
  /// not an error, it simply yields no endpoint.
  Future<void> start();

  /// Stop receiving for this app (Unpair).
  Future<void> stop();

  /// The endpoint in hand, if any.
  Future<String?> currentEndpoint();

  /// Endpoint rotations and first registrations, as the distributor announces
  /// them.
  Stream<String> get endpoints;

  /// Set by the notification center: a delivered push payload, already UTF-8
  /// decoded. The center routes it through the one notification path.
  set onMessage(void Function(String payload)? handler);
}

/// The real registrar: the UnifiedPush SDK behind the seam.
class UnifiedPushRegistrar implements PushEndpointRegistrar {
  UnifiedPushRegistrar({this.instance = defaultInstance});

  /// The UnifiedPush instance name (the SDK's `defaultInstance`).
  final String instance;

  final StreamController<String> _endpoints = StreamController<String>.broadcast();

  void Function(String payload)? _onMessage;
  String? _endpoint;
  bool _initialized = false;
  bool _started = false;

  @override
  set onMessage(void Function(String payload)? handler) => _onMessage = handler;

  @override
  Stream<String> get endpoints => _endpoints.stream;

  @override
  Future<String?> currentEndpoint() async => _endpoint;

  @override
  Future<void> start() async {
    if (_started) return;
    _started = true;
    try {
      if (!_initialized) {
        _initialized = true;
        await UnifiedPush.initialize(
          onNewEndpoint: (endpoint, _) => _record(endpoint.url),
          onRegistrationFailed: (_, _) {
            // No network or a distributor that refused: the next pairing or
            // launch tries again; nothing is surfaced as an error.
          },
          onUnregistered: (_) => _record(null),
          onMessage: (message, _) {
            if (!message.decrypted) return;
            final payload = utf8.decode(message.content, allowMalformed: true);
            _onMessage?.call(payload);
          },
          onTempUnavailable: (_) {},
        );
      }
      final available = await UnifiedPush.tryUseCurrentOrDefaultDistributor();
      if (!available) return;
      await UnifiedPush.register(instance: instance);
    } catch (_) {
      // No distributor installed, no network, or a build without the plugin
      // (tests, desktop): the app stays usable with no push endpoint.
    }
  }

  @override
  Future<void> stop() async {
    if (!_started) return;
    _started = false;
    try {
      await UnifiedPush.unregister(instance);
    } catch (_) {
      // Nothing registered or no plugin: nothing to release.
    }
    _record(null);
  }

  void _record(String? url) {
    if (url == null || url.isEmpty) {
      _endpoint = null;
      return;
    }
    if (_endpoint == url) return;
    _endpoint = url;
    if (!_endpoints.isClosed) _endpoints.add(url);
  }
}

/// The registrar the app uses; overridden with a fake in widget tests.
final Provider<PushEndpointRegistrar> pushEndpointRegistrarProvider =
    Provider<PushEndpointRegistrar>((ref) => UnifiedPushRegistrar());
