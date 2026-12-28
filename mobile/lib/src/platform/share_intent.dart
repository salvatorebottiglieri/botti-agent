/// The pending share from Android: the pure `text/plain` gate and the
/// `cortex/share` platform channel.
library;

import 'package:flutter/services.dart';

/// The one gate: a text/plain body, non-blank, returned verbatim; else null.
String? sharedTextOf(Map<Object?, Object?>? payload) {
  if (payload == null) return null;
  final mimeType = payload['mimeType'];
  final text = payload['text'];
  if (mimeType is! String || !mimeType.startsWith('text/plain')) return null;
  if (text is! String || text.trim().isEmpty) return null;
  return text;
}

/// The pending share as Android saw it: `{mimeType, text}`.
abstract interface class SharePlatform {
  /// The pending share, drained once; null when there is none.
  Future<Map<Object?, Object?>?> takeSharedContent();
}

/// Asks Android; falls back to no share when the channel is missing (tests,
/// desktop builds, an older MainActivity).
class SystemSharePlatform implements SharePlatform {
  const SystemSharePlatform();

  static const MethodChannel channel = MethodChannel('cortex/share');

  @override
  Future<Map<Object?, Object?>?> takeSharedContent() async {
    try {
      return await channel.invokeMethod<Map>('takeSharedContent');
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }
}
