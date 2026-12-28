/// The UnifiedPush background entry point: the distributor wakes a headless
/// Dart executor with `--unifiedpush-bg`, which decodes the payload and shows
/// the notification without starting the app UI.
library;

import 'dart:async';

import 'package:flutter/widgets.dart';

import '../platform/notifications.dart';
import '../platform/unified_push.dart';
import 'payload.dart';

/// Whether the Dart executor was started by UnifiedPush in the background.
bool isUnifiedPushBackground(List<String> args) =>
    args.contains('--unifiedpush-bg');

/// The notification a push payload describes, or null when it is unknown.
///
/// The one payload-to-notification mapping: the app's notification center and
/// the headless background entry point both route through it.
AppNotification? appNotificationFromPayload(String payload) {
  final incoming = decodeNotificationPayload(payload);
  if (incoming == null) return null;
  final text = notificationText(incoming);
  return switch (incoming) {
    GoalTerminalNotification(:final goalId) => AppNotification(
        key: incoming.key,
        target: GoalTarget(goalId),
        title: text.title,
        body: text.body,
      ),
    ConsentPendingNotification(:final sessionId) => AppNotification(
        key: incoming.key,
        target: SessionTarget(sessionId),
        title: text.title,
        body: text.body,
      ),
  };
}

/// Start the UnifiedPush registrar in the background and show each delivered
/// payload through the local notification gateway; never run the UI.
Future<void> runUnifiedPushBackground({
  PushEndpointRegistrar? registrar,
  NotificationGateway? gateway,
}) async {
  WidgetsFlutterBinding.ensureInitialized();
  final notifications = gateway ?? LocalNotificationGateway();
  final push = registrar ?? UnifiedPushRegistrar();
  push.onMessage = (payload) {
    final notification = appNotificationFromPayload(payload);
    if (notification == null) return;
    unawaited(
      notifications.show(notification).catchError((Object _) {
        // Notifications are hints: a failed post ends the background process.
      }),
    );
  };
  try {
    await push.start();
  } catch (_) {
    // Best effort: no distributor or no plugin means nothing to receive.
  }
}
