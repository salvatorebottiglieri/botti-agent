/// The notification center: one path for local and push notifications.
///
/// It owns the D3 idempotency keys, the notification id derived from a key,
/// suppression while the app is in front, tap navigation, the device's push
/// registration and the push payload entry point. Every failure is a state,
/// never an exception: notifications are hints (D13).
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../notifications/payload.dart';
import '../platform/notifications.dart';
import '../platform/presence.dart';
import '../platform/unified_push.dart';
import '../storage/push_subscription_store.dart';
import 'chat_controller.dart';
import 'chat_state.dart';
import 'providers.dart';
import 'tabs.dart';

/// The store the device's subscription id and the rationale flag live in.
final Provider<PushSubscriptionStore> pushSubscriptionStoreProvider =
    Provider<PushSubscriptionStore>((ref) => DevicePushSubscriptionStore());

/// The notification center's state: this device's push registration and the
/// one navigation intent a tap leaves for the shell to consume.
class NotificationCenterState {
  const NotificationCenterState({
    this.registered = false,
    this.subscriptionId,
    this.pendingGoalId,
  });

  /// Whether this device has a push subscription registered with Cortex.
  final bool registered;

  /// The subscription id the server answered with, when registered.
  final String? subscriptionId;

  /// A goal a notification tap asked to open; the shell pushes the detail
  /// screen and clears it.
  final String? pendingGoalId;

  NotificationCenterState copyWith({
    bool? registered,
    String? subscriptionId,
    bool clearSubscriptionId = false,
    String? pendingGoalId,
    bool clearPendingGoalId = false,
  }) {
    return NotificationCenterState(
      registered: registered ?? this.registered,
      subscriptionId: clearSubscriptionId ? null : (subscriptionId ?? this.subscriptionId),
      pendingGoalId: clearPendingGoalId ? null : (pendingGoalId ?? this.pendingGoalId),
    );
  }

  @override
  bool operator ==(Object other) =>
      other is NotificationCenterState &&
      other.registered == registered &&
      other.subscriptionId == subscriptionId &&
      other.pendingGoalId == pendingGoalId;

  @override
  int get hashCode => Object.hash(registered, subscriptionId, pendingGoalId);
}

/// The one notification path the app has.
final NotifierProvider<NotificationCenter, NotificationCenterState> notificationCenterProvider =
    NotifierProvider<NotificationCenter, NotificationCenterState>(NotificationCenter.new);

/// The OS permission state, read from the gateway and refreshed after a
/// request or on resume.
final FutureProvider<NotificationPermissionState> notificationPermissionProvider =
    FutureProvider<NotificationPermissionState>((ref) {
  return ref.read(notificationGatewayProvider).permission();
});

/// Whether this device's push subscription is registered, as Status reads it.
class PushRegistrationState {
  const PushRegistrationState({this.registered = false, this.subscriptionId});

  final bool registered;
  final String? subscriptionId;

  @override
  bool operator ==(Object other) =>
      other is PushRegistrationState &&
      other.registered == registered &&
      other.subscriptionId == subscriptionId;

  @override
  int get hashCode => Object.hash(registered, subscriptionId);
}

/// The push subscription row's state: a mirror of the center's registration
/// fields, so Status watches one small value.
final NotifierProvider<PushSubscriptionController, PushRegistrationState> pushSubscriptionProvider =
    NotifierProvider<PushSubscriptionController, PushRegistrationState>(
  PushSubscriptionController.new,
);

/// Mirrors [NotificationCenterState.registered] and
/// [NotificationCenterState.subscriptionId].
class PushSubscriptionController extends Notifier<PushRegistrationState> {
  @override
  PushRegistrationState build() {
    final registration = ref.watch(
      notificationCenterProvider.select(
        (NotificationCenterState state) => (state.registered, state.subscriptionId),
      ),
    );
    return PushRegistrationState(registered: registration.$1, subscriptionId: registration.$2);
  }
}

/// Owns the notification keys, the tap navigation and the device registration.
class NotificationCenter extends Notifier<NotificationCenterState> {
  /// How many keys the in-memory dedupe set remembers before forgetting the
  /// oldest; one event key is one notification, and the bound keeps the set
  /// small on a long-lived process.
  static const int maxRememberedKeys = 128;

  final Set<String> _seenKeys = <String>{};
  final List<String> _keyOrder = <String>[];
  StreamSubscription<String>? _endpointsSub;
  String? _registeredEndpoint;

  NotificationGateway get _gateway => ref.read(notificationGatewayProvider);

  PushEndpointRegistrar get _registrar => ref.read(pushEndpointRegistrarProvider);

  PushSubscriptionStore get _store => ref.read(pushSubscriptionStoreProvider);

  AppPresence get _presence => ref.read(appPresenceProvider);

  CortexApi get _api => ref.read(cortexApiProvider);

  @override
  NotificationCenterState build() {
    ref.read(notificationGatewayProvider).onTap = handleTap;
    ref.onDispose(() {
      _endpointsSub?.cancel();
      _endpointsSub = null;
    });
    return const NotificationCenterState();
  }

  /// Register this device's UnifiedPush endpoint with Cortex.
  ///
  /// Starts the registrar, registers the current endpoint (or the one that
  /// arrives first on [PushEndpointRegistrar.endpoints]) and stores the id the
  /// server answered with. Best effort: no distributor, no endpoint or a failed
  /// request leaves the device unregistered and never throws.
  Future<void> registerDevice() async {
    try {
      final registrar = _registrar;
      registrar.onMessage = onPushMessage;
      _endpointsSub ??= registrar.endpoints.listen(_onEndpoint);
      await registrar.start();
      final endpoint = await registrar.currentEndpoint();
      if (endpoint == null || endpoint.isEmpty) return;
      await _registerEndpoint(endpoint);
    } catch (_) {
      // Best effort: a missing seam or a failed start is "not registered".
      _setRegistration(registered: false);
    }
  }

  void _onEndpoint(String endpoint) {
    unawaited(_registerEndpoint(endpoint));
  }

  Future<void> _registerEndpoint(String endpoint) async {
    if (endpoint.isEmpty) return;
    if (state.registered && _registeredEndpoint == endpoint) return;
    try {
      final subscription = await _api.registerPushSubscription(endpoint: endpoint);
      await _store.saveId(subscription.id);
      _registeredEndpoint = endpoint;
      _setRegistration(registered: true, subscriptionId: subscription.id);
    } catch (_) {
      // A stale or unreachable server leaves the device unregistered; pairing,
      // turns and goals carry on.
      _setRegistration(registered: false);
    }
  }

  /// Remove this device's subscription and stop the registrar.
  ///
  /// A failed request never blocks an Unpair: the store is cleared and the
  /// state says not registered anyway.
  Future<void> unregisterDevice() async {
    try {
      final storedId = await _store.loadId();
      if (storedId != null && storedId.isNotEmpty) {
        try {
          await _api.removePushSubscription(storedId);
        } catch (_) {
          // A stale row costs one logged failed POST on the server (D6).
        }
      }
    } catch (_) {
      // No store or no pair: still clear and stop below.
    }
    try {
      await _store.clearId();
    } catch (_) {
      // Nothing stored that could be cleared.
    }
    final subscription = _endpointsSub;
    _endpointsSub = null;
    if (subscription != null) unawaited(subscription.cancel());
    try {
      await _registrar.stop();
    } catch (_) {
      // No registrar: nothing to stop.
    }
    _registeredEndpoint = null;
    _setRegistration(registered: false);
  }

  /// A turn entered `complete`, `failed` or `awaitingAnswer` while the app is
  /// in the background. [turnOrdinal] is the numeric part of the turn id.
  void onTurnEnded({
    required String sessionId,
    required int turnOrdinal,
    required TurnStatus status,
    String? body,
  }) {
    final ({String title, String fallback})? text = switch (status) {
      TurnStatus.complete => (title: 'Turn finished', fallback: 'The turn ended.'),
      TurnStatus.failed => (title: 'Turn failed', fallback: 'The turn failed.'),
      TurnStatus.awaitingAnswer => (
        title: 'Consent needed',
        fallback: 'A tool call is waiting for your approval.',
      ),
      _ => null,
    };
    if (text == null) return;
    final trimmed = body?.trim() ?? '';
    _notify(
      AppNotification(
        key: 'turn:$sessionId:$turnOrdinal',
        target: SessionTarget(sessionId),
        title: text.title,
        body: trimmed.isEmpty ? text.fallback : trimmed,
      ),
    );
  }

  /// A watched goal reached `completed` or `failed`.
  void onGoalTerminal(Goal goal) {
    final status = goal.status;
    if (status != goalCompleted && status != goalFailed) return;
    final detail = status == goalCompleted
        ? (goal.resultMessage ?? goal.error)
        : (goal.error ?? goal.resultMessage);
    final body = joinFacts(<String?>[goal.description, detail]) ??
        (status == goalCompleted ? 'A goal finished.' : 'A goal failed.');
    _notify(
      AppNotification(
        key: 'goal:${goal.id}:$status',
        target: GoalTarget(goal.id),
        title: status == goalCompleted ? 'Goal completed' : 'Goal failed',
        body: body,
      ),
    );
  }

  /// A push payload arrived (from the UnifiedPush registrar).
  void onPushMessage(String payload) {
    final incoming = decodeNotificationPayload(payload);
    if (incoming == null) return;
    final text = notificationText(incoming);
    switch (incoming) {
      case GoalTerminalNotification(:final goalId):
        _notify(
          AppNotification(
            key: incoming.key,
            target: GoalTarget(goalId),
            title: text.title,
            body: text.body,
          ),
        );
      case ConsentPendingNotification(:final sessionId):
        _notify(
          AppNotification(
            key: incoming.key,
            target: SessionTarget(sessionId),
            title: text.title,
            body: text.body,
          ),
        );
    }
  }

  /// A notification was tapped: route it to the session or the goal.
  void handleTap(NotificationTarget target) {
    switch (target) {
      case GoalTarget(:final goalId):
        if (!ref.mounted) return;
        state = state.copyWith(pendingGoalId: goalId);
      case SessionTarget(:final sessionId):
        ref.read(tabProvider.notifier).select(HomeTab.chat);
        unawaited(ref.read(chatProvider.notifier).openSession(sessionId));
    }
  }

  /// Consume the notification that launched the app, once, post-frame: the
  /// same routing as a tap.
  Future<void> consumeLaunchTarget() async {
    try {
      final target = await _gateway.launchTarget();
      if (target != null) handleTap(target);
    } catch (_) {
      // A build without launch details (tests, desktop) has no target.
    }
  }

  /// The shell opened the goal a tap asked for.
  void clearPendingGoal() {
    if (state.pendingGoalId == null) return;
    state = state.copyWith(clearPendingGoalId: true);
  }

  /// The one show path both local events and push payloads go through.
  ///
  /// A key already shown is dropped (one event key, one notification), and
  /// while the app is resumed the screen is the notification, so nothing is
  /// posted at all.
  void _notify(AppNotification notification) {
    if (_seenKeys.contains(notification.key)) return;
    if (_presence.resumed) return;
    _rememberKey(notification.key);
    unawaited(
      _gateway.show(notification).catchError((Object _) {
        // Notifications are hints: a failed post never breaks the app.
      }),
    );
  }

  void _rememberKey(String key) {
    if (!_seenKeys.add(key)) return;
    _keyOrder.add(key);
    while (_keyOrder.length > maxRememberedKeys) {
      _seenKeys.remove(_keyOrder.removeAt(0));
    }
  }

  void _setRegistration({required bool registered, String? subscriptionId}) {
    if (!ref.mounted) return;
    state = state.copyWith(
      registered: registered,
      subscriptionId: subscriptionId,
      clearSubscriptionId: subscriptionId == null,
    );
  }
}
