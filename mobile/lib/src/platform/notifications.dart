/// Local notifications behind one seam.
///
/// `NotificationCenter` owns the keys, the suppression rule and the navigation;
/// this file owns the Android plugin, the tap payload and the launch details,
/// so every widget test runs with a fake gateway and no plugin at all.
library;

import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../notifications/payload.dart';

/// Where a tap goes: a chat session, or a goal's detail screen by id.
sealed class NotificationTarget {
  const NotificationTarget();
}

/// A session: opens Chat on [sessionId].
final class SessionTarget extends NotificationTarget {
  const SessionTarget(this.sessionId);

  final String sessionId;
}

/// A goal: opens `GoalDetailScreen(goalId)` even though a finished goal is no
/// longer in the active list.
final class GoalTarget extends NotificationTarget {
  const GoalTarget(this.goalId);

  final String goalId;
}

/// One notification as the center hands it to the gateway: the idempotency
/// key (which derives the Android notification id), the tap target and the
/// text the app composed.
class AppNotification {
  const AppNotification({
    required this.key,
    required this.target,
    required this.title,
    required this.body,
  });

  final String key;
  final NotificationTarget target;
  final String title;
  final String body;
}

/// The OS notification permission as the app can see it.
enum NotificationPermissionState {
  /// Android will show notifications.
  granted,

  /// Android blocked them; only the system settings page can change it.
  denied,

  /// Never asked yet: the rationale may ask, and the OS dialog can still show.
  notRequested,
}

/// The tap payload string: `session:<id>` or `goal:<id>`.
String encodeTargetPayload(NotificationTarget target) => switch (target) {
  SessionTarget(:final sessionId) => 'session:$sessionId',
  GoalTarget(:final goalId) => 'goal:$goalId',
};

/// The inverse of [encodeTargetPayload]; null for anything else.
NotificationTarget? decodeTargetPayload(String? payload) {
  if (payload == null) return null;
  const sessionPrefix = 'session:';
  const goalPrefix = 'goal:';
  if (payload.startsWith(sessionPrefix)) {
    final id = payload.substring(sessionPrefix.length);
    return id.isEmpty ? null : SessionTarget(id);
  }
  if (payload.startsWith(goalPrefix)) {
    final id = payload.substring(goalPrefix.length);
    return id.isEmpty ? null : GoalTarget(id);
  }
  return null;
}

/// What the notification center needs from the platform.
abstract interface class NotificationGateway {
  /// The current permission state, without asking.
  Future<NotificationPermissionState> permission();

  /// Ask the OS (the Android 13+ dialog); resolves to the new state.
  Future<NotificationPermissionState> requestPermission();

  /// Open this app's notification settings page (after a denial).
  Future<void> openSystemSettings();

  /// Post or replace the notification for the key.
  Future<void> show(AppNotification notification);

  /// Called when the user taps a posted notification.
  void Function(NotificationTarget target)? onTap;

  /// The notification that launched the app, if any; [clear] consumes it.
  Future<NotificationTarget?> launchTarget({bool clear = true});
}

/// The real gateway: `flutter_local_notifications` behind the seam.
class LocalNotificationGateway implements NotificationGateway {
  LocalNotificationGateway({FlutterLocalNotificationsPlugin? plugin})
      : _plugin = plugin ?? FlutterLocalNotificationsPlugin();

  final FlutterLocalNotificationsPlugin _plugin;

  /// The one Android channel every Cortex notification uses.
  static const String channelId = 'cortex_events';
  static const String channelName = 'Cortex events';
  static const String channelDescription =
      'Goals ending and consent requests while the app is in the background.';

  /// The launcher icon doubles as the small icon; the app ships no separate
  /// monochrome drawable.
  static const String androidIcon = '@mipmap/ic_launcher';

  /// Answered by `MainActivity`: opens this app's notification settings page.
  static const MethodChannel settingsChannel = MethodChannel('cortex/notifications');

  bool _initialized = false;
  bool _requested = false;
  NotificationTarget? _launchTarget;

  @override
  void Function(NotificationTarget target)? onTap;

  AndroidFlutterLocalNotificationsPlugin? get _android =>
      _plugin.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>();

  Future<void> _ensureInitialized() async {
    if (_initialized) return;
    _initialized = true;
    try {
      await _plugin.initialize(
        settings: const InitializationSettings(
          android: AndroidInitializationSettings(androidIcon),
        ),
        onDidReceiveNotificationResponse: (response) {
          final target = decodeTargetPayload(response.payload);
          if (target != null) onTap?.call(target);
        },
      );
      final details = await _plugin.getNotificationAppLaunchDetails();
      if (details?.didNotificationLaunchApp ?? false) {
        _launchTarget = decodeTargetPayload(details?.notificationResponse?.payload);
      }
    } on MissingPluginException {
      // A build without the plugin (tests, desktop): nothing to initialize.
    } on PlatformException {
      // A broken channel must not break the app.
    }
  }

  @override
  Future<NotificationPermissionState> permission() async {
    try {
      final android = _android;
      if (android == null) return NotificationPermissionState.granted;
      final enabled = await android.areNotificationsEnabled();
      if (enabled == true) return NotificationPermissionState.granted;
      return _requested ? NotificationPermissionState.denied : NotificationPermissionState.notRequested;
    } on MissingPluginException {
      return NotificationPermissionState.granted;
    } on PlatformException {
      return NotificationPermissionState.granted;
    }
  }

  @override
  Future<NotificationPermissionState> requestPermission() async {
    try {
      final android = _android;
      if (android == null) return NotificationPermissionState.granted;
      await _ensureInitialized();
      final granted = await android.requestNotificationsPermission();
      _requested = true;
      return granted == true ? NotificationPermissionState.granted : NotificationPermissionState.denied;
    } on MissingPluginException {
      _requested = true;
      return NotificationPermissionState.granted;
    } on PlatformException {
      _requested = true;
      return NotificationPermissionState.denied;
    }
  }

  @override
  Future<void> openSystemSettings() async {
    try {
      await settingsChannel.invokeMethod<void>('openNotificationSettings');
    } on MissingPluginException {
      // No channel (tests, desktop): the denial is still shown in Status.
    } on PlatformException {
      // The settings activity was unavailable; the state is unchanged.
    }
  }

  @override
  Future<void> show(AppNotification notification) async {
    await _ensureInitialized();
    const details = AndroidNotificationDetails(
      channelId,
      channelName,
      channelDescription: channelDescription,
      importance: Importance.high,
      priority: Priority.high,
      // Replacing the same id in place must not alert twice for one event key.
      onlyAlertOnce: true,
    );
    await _plugin.show(
      id: notificationIdFor(notification.key),
      title: notification.title,
      body: notification.body,
      notificationDetails: const NotificationDetails(android: details),
      payload: encodeTargetPayload(notification.target),
    );
  }

  @override
  Future<NotificationTarget?> launchTarget({bool clear = true}) async {
    await _ensureInitialized();
    final target = _launchTarget;
    if (clear) _launchTarget = null;
    return target;
  }
}

/// The gateway the app uses; overridden with a fake in widget tests.
final Provider<NotificationGateway> notificationGatewayProvider = Provider<NotificationGateway>(
  (ref) => LocalNotificationGateway(),
);
