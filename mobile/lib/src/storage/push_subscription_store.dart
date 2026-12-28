/// Where the device's push subscription id and the one-time rationale flag
/// live: shared preferences, beside the paired base URL. Neither is a secret:
/// the id names this device's endpoint row, the flag remembers that the
/// rationale bottom sheet was already answered.
library;

import 'package:shared_preferences/shared_preferences.dart';

/// The storage seam: a fake in widget tests, shared preferences in the app.
abstract interface class PushSubscriptionStore {
  Future<String?> loadId();

  Future<void> saveId(String id);

  Future<void> clearId();

  Future<bool> loadRationaleShown();

  Future<void> saveRationaleShown();
}

/// Device storage: `SharedPreferences`.
class DevicePushSubscriptionStore implements PushSubscriptionStore {
  DevicePushSubscriptionStore({SharedPreferences? preferences}) : _preferences = preferences;

  final SharedPreferences? _preferences;

  static const String subscriptionIdKey = 'cortex.push_subscription_id';
  static const String rationaleShownKey = 'cortex.notifications_rationale_shown';

  Future<SharedPreferences> get _prefs async =>
      _preferences ?? await SharedPreferences.getInstance();

  @override
  Future<String?> loadId() async {
    final prefs = await _prefs;
    final id = prefs.getString(subscriptionIdKey);
    return id == null || id.isEmpty ? null : id;
  }

  @override
  Future<void> saveId(String id) async {
    final prefs = await _prefs;
    await prefs.setString(subscriptionIdKey, id);
  }

  @override
  Future<void> clearId() async {
    final prefs = await _prefs;
    await prefs.remove(subscriptionIdKey);
  }

  @override
  Future<bool> loadRationaleShown() async {
    final prefs = await _prefs;
    return prefs.getBool(rationaleShownKey) ?? false;
  }

  @override
  Future<void> saveRationaleShown() async {
    final prefs = await _prefs;
    await prefs.setBool(rationaleShownKey, true);
  }
}
