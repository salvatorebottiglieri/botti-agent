/// Launcher shortcuts to tabs: consumes the cold-start tab once, handles warm
/// `openTab` callbacks, and holds a pending tab across an unpaired start.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'providers.dart';
import 'tabs.dart';

/// What the launcher is waiting for: a tab id held until the app is paired.
class LaunchState {
  const LaunchState({this.pending});

  /// The shortcut id waiting for pairing, or null.
  final String? pending;
}

/// The launch controller, watched once at the app root.
final NotifierProvider<LaunchController, LaunchState> launchControllerProvider =
    NotifierProvider<LaunchController, LaunchState>(LaunchController.new);

/// Routes launcher shortcuts into [tabProvider].
class LaunchController extends Notifier<LaunchState> {
  @override
  LaunchState build() {
    final source = ref.read(launchSourceProvider);
    source.setTabHandler(_onOpenTab);
    ref.onDispose(() => source.setTabHandler(null));

    ref.listen(pairingProvider, (previous, next) {
      if (next.value != null) _applyPending();
    });

    unawaited(Future<void>.microtask(_consumeInitialTab));
    return const LaunchState();
  }

  Future<void> _consumeInitialTab() async {
    final id = await ref.read(launchSourceProvider).initialTab();
    if (!ref.mounted) return;
    _request(id);
  }

  void _request(String? id) {
    final tab = homeTabFromShortcutId(id);
    if (tab == null) return;
    if (ref.read(pairingProvider).value != null) {
      ref.read(tabProvider.notifier).select(tab);
      state = const LaunchState();
    } else {
      state = LaunchState(pending: id);
    }
  }

  void _onOpenTab(String id) => _request(id);

  void _applyPending() {
    final pending = state.pending;
    if (pending == null) return;
    state = const LaunchState();
    final tab = homeTabFromShortcutId(pending);
    if (tab != null) {
      ref.read(tabProvider.notifier).select(tab);
    }
  }
}
