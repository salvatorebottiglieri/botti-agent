/// Launcher shortcuts: the cold-start tab the activity launched with, and the
/// warm `openTab` callbacks when a shortcut is tapped while the app is open.
///
/// The channel is wrapped in an injectable seam so tests never touch a real
/// `MethodChannel`, and a build without the channel answers null / drops the
/// callback (see `MainActivity.kt`).
library;

import 'dart:async';

import 'package:flutter/services.dart';

/// Reads the cold-start tab and installs the warm `openTab` listener.
abstract interface class LaunchSource {
  /// The tab id the activity started with (`chat` | `goals` | `status`), or
  /// null when the app was opened without a shortcut.
  Future<String?> initialTab();

  /// Install the callback for warm `openTab` invocations; null clears it.
  void setTabHandler(void Function(String tabId)? handler);
}

/// Asks Android's `MainActivity` over `cortex/launch`; a missing channel
/// (tests, desktop builds) answers null and drops callbacks.
class SystemLaunchSource implements LaunchSource {
  const SystemLaunchSource();

  static const MethodChannel channel = MethodChannel('cortex/launch');

  @override
  Future<String?> initialTab() async {
    try {
      return await channel.invokeMethod<String>('initialTab');
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  void setTabHandler(void Function(String tabId)? handler) {
    if (handler == null) {
      channel.setMethodCallHandler(null);
      return;
    }
    channel.setMethodCallHandler((MethodCall call) async {
      if (call.method != 'openTab') return null;
      final arguments = call.arguments;
      if (arguments is! String) return null;
      try {
        handler(arguments);
      } catch (_) {
        // A failing listener is not the platform's error to see.
      }
      return null;
    });
  }
}
