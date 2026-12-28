/// The shell: four surfaces behind one navigation bar, with the health refresh
/// that belongs to the app's lifecycle.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../design/theme.dart';
import '../../design/tokens.dart';
import '../state/chat_controller.dart';
import '../state/chat_state.dart';
import '../state/providers.dart';
import '../state/tabs.dart';
import 'chat/chat_screen.dart';
import 'goals_screen.dart';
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
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Coming back to the app: re-read the health, forget the cached haptics
  /// setting, pick up a pairing the store may have changed, and try the resume
  /// once for a cut or unfinished last turn. Offline leaves the banner.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) return;
    ref.read(hapticsProvider).refresh();
    if (ref.read(pairingProvider).value != null) {
      ref.read(healthProvider.notifier).refresh();
      final chat = ref.read(chatProvider);
      final last = chat.lastTurn;
      if (last != null &&
          (last.status == TurnStatus.disconnected || last.status == TurnStatus.streaming)) {
        unawaited(ref.read(chatProvider.notifier).resumeTurn());
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final tab = ref.watch(tabProvider);
    final colors = context.cortex;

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
          border: Border(top: BorderSide(color: colors.outline, width: CortexSize.hairline)),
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
