/// The shell: four surfaces behind one navigation bar, with the health refresh
/// and the presence flag that belong to the app's lifecycle.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../platform/presence.dart';
import '../state/chat_controller.dart';
import '../state/notification_center.dart';
import '../state/providers.dart';
import '../state/tabs.dart';
import 'chat/chat_screen.dart';
import 'goals_screen.dart';
import 'notifications_rationale.dart';
import 'sessions_screen.dart';
import 'status_screen.dart';

/// The paired app: chat, sessions, goals and the presence surface.
class HomeShell extends ConsumerStatefulWidget {
  const HomeShell({super.key});

  @override
  ConsumerState<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends ConsumerState<HomeShell> with WidgetsBindingObserver {
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) => unawaited(_afterFirstFrame()));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Coming back to the app: record presence, re-read the health, forget the
  /// cached haptics setting and the notification permission, pick up a pairing
  /// the store may have changed, and try the resume once for a cut or
  /// unfinished last turn. Offline leaves the banner.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Every state counts: a turn ending while the phone is in a pocket must
    // raise a local notification, and the resumed state is the screen.
    ref.read(appPresenceProvider).update(state);
    if (state != AppLifecycleState.resumed) return;
    ref.read(hapticsProvider).refresh();
    ref.invalidate(notificationPermissionProvider);
    if (ref.read(pairingProvider).value != null) {
      ref.read(healthProvider.notifier).refresh();
      final chat = ref.read(chatProvider);
      final last = chat.lastTurn;
      if (last != null && last.resumable) {
        unawaited(ref.read(chatProvider.notifier).resumeTurn());
      }
    }
  }

  /// The first frame after the shell appears: route the notification that
  /// launched the app, explain notifications once, and re-arm a device that
  /// was already registered.
  Future<void> _afterFirstFrame() async {
    if (!mounted) return;
    await ref.read(notificationCenterProvider.notifier).consumeLaunchTarget();
    if (!mounted) return;
    await _maybeShowRationale();
    if (!mounted) return;
    await _rearmPushRegistration();
  }

  /// The one-time rationale: only when paired and the store says it was never
  /// answered. Storage that cannot remember the answer fails closed — the sheet
  /// is skipped rather than shown on every launch.
  Future<void> _maybeShowRationale() async {
    if (!mounted || ref.read(pairingProvider).value == null) return;
    bool shown;
    try {
      shown = await ref.read(pushSubscriptionStoreProvider).loadRationaleShown();
    } catch (_) {
      return;
    }
    if (shown || !mounted) return;
    if (ref.read(pairingProvider).value == null) return;
    await NotificationsRationaleSheet.show(context);
  }

  /// UnifiedPush wants a registration at every launch with the same instance:
  /// a device that stored a subscription id re-arms its receiver here.
  Future<void> _rearmPushRegistration() async {
    if (!mounted || ref.read(pairingProvider).value == null) return;
    bool registered;
    try {
      registered = (await ref.read(pushSubscriptionStoreProvider).loadId()) != null;
    } catch (_) {
      return;
    }
    if (!registered || !mounted) return;
    unawaited(ref.read(notificationCenterProvider.notifier).registerDevice());
  }

  @override
  Widget build(BuildContext context) {
    final tab = ref.watch(tabProvider);

    // A goal notification tap asks the shell to open that goal's detail screen
    // by id; the intent is cleared so a second tap navigates again.
    ref.listen<NotificationCenterState>(notificationCenterProvider, (previous, next) {
      final goalId = next.pendingGoalId;
      if (goalId == null) return;
      ref.read(notificationCenterProvider.notifier).clearPendingGoal();
      unawaited(
        Navigator.of(context).push(
          MaterialPageRoute<void>(builder: (_) => GoalDetailScreen(goalId: goalId)),
        ),
      );
    });

    return Scaffold(
      body: IndexedStack(
        index: tab.index,
        children: const <Widget>[
          ChatScreen(),
          SessionsScreen(),
          GoalsScreen(),
          StatusScreen(),
        ],
      ),
      bottomNavigationBar: DecoratedBox(
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: context.cortex.outline, width: CortexSize.hairline)),
        ),
        child: NavigationBar(
          selectedIndex: tab.index,
          onDestinationSelected: (index) => ref.read(tabProvider.notifier).select(HomeTab.values[index]),
          destinations: const <NavigationDestination>[
            NavigationDestination(
              icon: Icon(Icons.forum_outlined),
              selectedIcon: Icon(Icons.forum),
              label: 'Chat',
            ),
            NavigationDestination(
              icon: Icon(Icons.history_outlined),
              selectedIcon: Icon(Icons.history),
              label: 'Sessions',
            ),
            NavigationDestination(
              icon: Icon(Icons.flag_outlined),
              selectedIcon: Icon(Icons.flag),
              label: 'Goals',
            ),
            NavigationDestination(
              icon: Icon(Icons.monitor_heart_outlined),
              selectedIcon: Icon(Icons.monitor_heart),
              label: 'Status',
            ),
          ],
        ),
      ),
    );
  }
}
