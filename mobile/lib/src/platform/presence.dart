/// Whether the app is in front of the user, as the OS tells the shell.
///
/// The one rule the local notification path reads (D4): when the app is
/// resumed, the screen is the notification and nothing is posted.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

/// The app's foreground flag, fed by `HomeShell.didChangeAppLifecycleState`
/// for every state. Starts resumed: a freshly built shell is on screen.
class AppPresence {
  bool _resumed = true;

  /// True while the app is in front; only `AppLifecycleState.resumed` counts.
  bool get resumed => _resumed;

  /// Record a lifecycle state. `inactive` (a shade pulled down, a call) and
  /// `paused` / `hidden` / `detached` are all "not in front".
  void update(AppLifecycleState state) {
    _resumed = state == AppLifecycleState.resumed;
  }
}

/// The one presence flag the notification center reads. Overridden in tests
/// only when the test needs its own instance; the shell updates it in place.
final Provider<AppPresence> appPresenceProvider = Provider<AppPresence>(
  (ref) => AppPresence(),
);
