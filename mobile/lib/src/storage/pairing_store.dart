/// Where the pair lives: the base URL in shared preferences, the token in the
/// platform keystore. Unpairing clears both.
library;

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// A paired Cortex: the address and the bearer token.
class Pairing {
  const Pairing({required this.baseUrl, required this.token});

  final String baseUrl;
  final String token;

  /// A URL is only usable if it has a scheme the client can open.
  static String? validateUrl(String raw) {
    final value = raw.trim();
    if (value.isEmpty) return 'Enter the address of your Cortex.';
    final withScheme = value.contains('://') ? value : 'https://$value';
    final uri = Uri.tryParse(withScheme);
    if (uri == null || uri.host.isEmpty) {
      return 'That is not an address. Try http://192.168.1.10:8000';
    }
    if (uri.scheme != 'http' && uri.scheme != 'https') {
      return 'Only http and https addresses are supported.';
    }
    return null;
  }

  /// The URL as the client should store it: no trailing slash, scheme given.
  static String normalizeUrl(String raw) {
    final value = raw.trim();
    final withScheme = value.contains('://') ? value : 'https://$value';
    final uri = Uri.parse(withScheme);
    final path = uri.path == '/' || uri.path.isEmpty
        ? ''
        : (uri.path.endsWith('/') ? uri.path.substring(0, uri.path.length - 1) : uri.path);
    return uri.replace(path: path).toString();
  }

  static String? validateToken(String raw) {
    if (raw.trim().isEmpty) return 'Paste the token Cortex printed for you.';
    return null;
  }
}

/// The storage seam: a fake in widget tests, the platform in the app.
abstract interface class PairingStore {
  Future<Pairing?> load();

  Future<void> save(Pairing pairing);

  Future<void> clear();
}

/// Device storage: `SharedPreferences` for the URL, `FlutterSecureStorage` for
/// the token (Android keystore-backed).
class DevicePairingStore implements PairingStore {
  DevicePairingStore({SharedPreferences? preferences, FlutterSecureStorage? secure})
      : _preferences = preferences,
        _secure = secure ?? const FlutterSecureStorage();

  final SharedPreferences? _preferences;
  final FlutterSecureStorage _secure;

  static const String urlKey = 'cortex.base_url';
  static const String tokenKey = 'cortex.token';

  Future<SharedPreferences> get _prefs async =>
      _preferences ?? await SharedPreferences.getInstance();

  @override
  Future<Pairing?> load() async {
    final prefs = await _prefs;
    final url = prefs.getString(urlKey);
    final token = await _secure.read(key: tokenKey);
    if (url == null || token == null || url.isEmpty || token.isEmpty) return null;
    return Pairing(baseUrl: url, token: token);
  }

  @override
  Future<void> save(Pairing pairing) async {
    final prefs = await _prefs;
    await prefs.setString(urlKey, pairing.baseUrl);
    await _secure.write(key: tokenKey, value: pairing.token);
  }

  @override
  Future<void> clear() async {
    final prefs = await _prefs;
    await prefs.remove(urlKey);
    await _secure.delete(key: tokenKey);
  }
}
