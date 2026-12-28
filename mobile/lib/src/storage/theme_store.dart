/// Where the chosen theme lives: shared preferences under `cortex.theme_mode`
/// (`light` | `dark`), the same instance as the paired base URL and its own
/// seam so unpairing never touches the phone's appearance preference.
library;

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// The storage seam: a fake in widget tests, shared preferences in the app.
abstract interface class ThemeStore {
  /// The stored choice, read synchronously at bootstrap so the first frame is
  /// already in the stored theme.
  ThemeMode load();

  /// Persist [mode]; failures are swallowed by the device store so the
  /// in-memory choice stands for the process.
  Future<void> save(ThemeMode mode);
}

/// Device storage: [SharedPreferences], keyed by `cortex.theme_mode`.
class DeviceThemeStore implements ThemeStore {
  DeviceThemeStore({required SharedPreferences preferences}) : _preferences = preferences;

  final SharedPreferences _preferences;

  static const String themeKey = 'cortex.theme_mode';
  static const String lightValue = 'light';
  static const String darkValue = 'dark';

  @override
  ThemeMode load() {
    final stored = _preferences.getString(themeKey);
    return stored == lightValue ? ThemeMode.light : ThemeMode.dark;
  }

  @override
  Future<void> save(ThemeMode mode) async {
    try {
      await _preferences.setString(themeKey, mode == ThemeMode.light ? lightValue : darkValue);
    } catch (_) {
      // Storage unavailable or refused the write: the in-memory choice stands.
    }
  }
}

/// The no-storage fallback and the widget-test double.
class MemoryThemeStore implements ThemeStore {
  MemoryThemeStore({ThemeMode initial = ThemeMode.dark}) : _mode = initial;

  ThemeMode _mode;

  @override
  ThemeMode load() => _mode;

  @override
  Future<void> save(ThemeMode mode) async {
    _mode = mode;
  }
}
