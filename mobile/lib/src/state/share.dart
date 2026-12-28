/// The pending share: one slot written by the platform drain and taken by the
/// composer.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../platform/share_intent.dart';

/// The platform seam; overridden with a fake in widget tests.
final Provider<SharePlatform> sharePlatformProvider = Provider<SharePlatform>(
  (ref) => const SystemSharePlatform(),
);

/// The shared text waiting to reach the composer, if any.
final NotifierProvider<PendingShareController, String?> pendingShareProvider =
    NotifierProvider<PendingShareController, String?>(
  PendingShareController.new,
);

/// Holds the one pending share: `drain` writes it, `take` hands it over once.
class PendingShareController extends Notifier<String?> {
  @override
  String? build() => null;

  /// Ask the platform for the pending share and store it when the gate accepts.
  ///
  /// A null or rejected answer leaves the slot untouched, and a platform error
  /// is read as "no share": this method never throws.
  Future<void> drain() async {
    final platform = ref.read(sharePlatformProvider);
    final Map<Object?, Object?>? payload;
    try {
      payload = await platform.takeSharedContent();
    } catch (_) {
      return;
    }
    final text = sharedTextOf(payload);
    if (text == null) return;
    if (!ref.mounted) return;
    state = text;
  }

  /// The pending text, cleared in the same call; null when the slot is empty.
  String? take() {
    final text = state;
    state = null;
    return text;
  }
}
