/// The UnifiedPush background entry point: the distributor wakes a headless
/// Dart executor with `--unifiedpush-bg`, which decodes the payload and shows
/// the notification without starting the app UI.
library;

import 'dart:async';
import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:unifiedpush/unifiedpush.dart';

import '../platform/notifications.dart';
import '../platform/unified_push.dart';
import 'payload.dart';

/// Whether the Dart executor was started by UnifiedPush in the background.
bool isUnifiedPushBackground(List<String> args) =>
    args.contains('--unifiedpush-bg');

/// The notification a push payload describes, or null when it is unknown.
AppNotification? backgroundNotificationFromPayload(String payload) {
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

/// Initialize the UnifiedPush callbacks in the background and show each
/// delivered payload through the local notification gateway; never run the UI.
Future<void> runUnifiedPushBackground({
  PushEndpointRegistrar? registrar,
  NotificationGateway? gateway,
}) async {
  WidgetsFlutterBinding.ensureInitialized();
  final notifications = gateway ?? LocalNotificationGateway();

  void show(String payload) {
    final notification = backgroundNotificationFromPayload(payload);
    if (notification == null) return;
    unawaited(
      notifications.show(notification).catchError((Object _) {
        // Notifications are hints: a failed post ends the background process.
      }),
    );
  }

  if (registrar != null) {
    registrar.onMessage = show;
    try {
      await registrar.start();
    } catch (_) {
      // Best effort: no registrar means nothing to receive.
    }
    return;
  }

  try {
    await UnifiedPush.initialize(
      onNewEndpoint: (_, _) {},
      onRegistrationFailed: (_, _) {},
      onUnregistered: (_) {},
      onMessage: (message, _) {
        if (!message.decrypted) return;
        show(utf8.decode(message.content, allowMalformed: true));
      },
      onTempUnavailable: (_) {},
    );
  } catch (_) {
    // No distributor or no plugin: the background process exits quietly.
  }
}
