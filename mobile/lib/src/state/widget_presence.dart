/// Mirrors the app's pairing, mascot presence and health answer into the home
/// widget through [WidgetBridge].
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/models.dart';
import '../platform/widget_bridge.dart';
import '../storage/pairing_store.dart';
import 'chat_controller.dart';
import 'chat_state.dart';
import 'presence.dart';
import 'providers.dart';

/// The publisher, watched once at the app root.
final Provider<WidgetPresenceController> widgetPresenceControllerProvider =
    Provider<WidgetPresenceController>(WidgetPresenceController.new);

/// Pushes the app's current pairing, presence and health to the widget on
/// startup and on every change.
class WidgetPresenceController {
  WidgetPresenceController(this._ref) {
    _ref.listen<AsyncValue<Pairing?>>(
      pairingProvider,
      (previous, next) => _publishPairing(next),
      fireImmediately: true,
    );
    _ref.listen<ChatState>(
      chatProvider,
      (previous, next) => _publishMascot(next),
      fireImmediately: true,
    );
  }

  final Ref _ref;
  ProviderSubscription<AsyncValue<Health>>? _healthSubscription;

  WidgetBridge get _bridge => _ref.read(widgetBridgeProvider);

  void _publishPairing(AsyncValue<Pairing?> pairing) {
    if (pairing.isLoading && !pairing.hasValue) return;
    if (pairing.hasError && !pairing.hasValue) return;
    final baseUrl = pairing.value?.baseUrl;
    _push(() => _bridge.setPairing(baseUrl));
    if (baseUrl == null) {
      _healthSubscription?.close();
      _healthSubscription = null;
    } else {
      _healthSubscription ??= _ref.listen<AsyncValue<Health>>(
        healthProvider,
        (previous, next) => _publishHealth(next),
        fireImmediately: true,
      );
    }
  }

  void _publishMascot(ChatState chat) {
    final state = presenceState(chat);
    _push(() => _bridge.setMascotState(state));
  }

  void _publishHealth(AsyncValue<Health> health) {
    if (health.isLoading) return;
    if (health.hasError) {
      _push(
        () => _bridge.setHealth(
          WidgetHealth(status: WidgetHealthStatus.offline, at: DateTime.now()),
        ),
      );
      return;
    }
    final value = health.value;
    if (value == null) return;
    final status = value.status == 'healthy'
        ? WidgetHealthStatus.healthy
        : WidgetHealthStatus.unhealthy;
    _push(
      () => _bridge.setHealth(
        WidgetHealth(status: status, version: value.version, at: DateTime.now()),
      ),
    );
  }

  void _push(Future<void> Function() send) {
    unawaited(_guard(send));
  }

  Future<void> _guard(Future<void> Function() send) async {
    try {
      await send();
    } catch (_) {
      // A failing bridge or listener never disrupts the app.
    }
  }
}
