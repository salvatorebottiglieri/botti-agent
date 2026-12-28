/// The headless UnifiedPush entry point, exposed to `main.dart` through the
/// state area: `main` may import `state`, not `platform` (module map).
library;

import '../platform/background.dart' as background;

/// Whether the Dart executor was started by UnifiedPush in the background.
bool isUnifiedPushBackground(List<String> args) => background.isUnifiedPushBackground(args);

/// Start the UnifiedPush registrar in the background and show each delivered
/// payload through the local notification gateway; never run the UI.
Future<void> runUnifiedPushBackground() => background.runUnifiedPushBackground();
