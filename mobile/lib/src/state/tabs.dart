/// Which tab the shell is showing. A provider, because a session tile or a
/// goal can send the user back to the conversation.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'providers.dart';

/// The shell's four surfaces.
enum HomeTab { chat, sessions, goals, status }

/// Maps a launcher shortcut id (`cortex://tab/<id>`) to its tab; unknown or
/// missing ids select nothing.
HomeTab? homeTabFromShortcutId(String? id) {
  return switch (id) {
    'chat' => HomeTab.chat,
    'goals' => HomeTab.goals,
    'status' => HomeTab.status,
    _ => null,
  };
}

/// The selected tab.
final NotifierProvider<TabController, HomeTab> tabProvider =
    NotifierProvider<TabController, HomeTab>(TabController.new);

/// Moves the shell between tabs.
class TabController extends Notifier<HomeTab> {
  @override
  HomeTab build() => HomeTab.chat;

  void select(HomeTab tab) => state = tab;
}

/// The theme in use: dark unless the user asks for light in the status screen.
final NotifierProvider<ThemeModeController, ThemeMode> themeModeProvider =
    NotifierProvider<ThemeModeController, ThemeMode>(ThemeModeController.new);

/// Holds the chosen theme mode, restored from the store at bootstrap and
/// written back on every change.
class ThemeModeController extends Notifier<ThemeMode> {
  @override
  ThemeMode build() => ref.read(themeStoreProvider).load();

  void toggle() {
    set(state == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark);
  }

  void set(ThemeMode mode) {
    state = mode;
    unawaited(_persist(mode));
  }

  /// Writes the choice in the background: the UI never waits on disk, and a
  /// failing store leaves the in-memory choice standing.
  Future<void> _persist(ThemeMode mode) async {
    try {
      await ref.read(themeStoreProvider).save(mode);
    } catch (_) {
      // A write failure never changes what the screen shows.
    }
  }
}
