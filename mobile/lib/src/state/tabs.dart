/// Which tab the shell is showing. A provider, because a session tile or a
/// goal can send the user back to the conversation.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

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

/// Holds the chosen theme mode.
class ThemeModeController extends Notifier<ThemeMode> {
  @override
  ThemeMode build() => ThemeMode.dark;

  void toggle() {
    state = state == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark;
  }

  void set(ThemeMode mode) => state = mode;
}
