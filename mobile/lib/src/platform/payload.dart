/// The push wire contract, as the app reads it: two kinds of facts, decoded
/// without Flutter and rendered here, not by the server.
///
/// `docs/specs/mobile-notifications.md` § "Outbound push contract": the body is
/// a compact JSON object of facts (`kind` plus ids and fact fields), never a
/// pre-rendered title or body. Unknown kinds and missing fields are ignored —
/// the same forward-compatible rule as the SSE parser — and nothing here
/// throws on bad input.
library;

import 'dart:convert';

/// `NotificationKind.GOAL_TERMINAL` in `src/cortex/notifications/models.py`.
const String goalTerminalKind = 'goal_terminal';

/// `NotificationKind.CONSENT_PENDING` in `src/cortex/notifications/models.py`.
const String consentPendingKind = 'consent_pending';

/// The goal outcomes the server publishes (`status` in a `goal_terminal`).
const String goalCompleted = 'completed';
const String goalFailed = 'failed';

/// One decoded push payload: facts plus the idempotency key the gateway uses.
sealed class IncomingNotification {
  const IncomingNotification();

  /// The D3 idempotency key: local and push paths meet on it, and the Android
  /// notification id is derived from it.
  String get key;
}

/// `{"kind": "goal_terminal", "goal_id", "status", "description", "message", "error"}`.
final class GoalTerminalNotification extends IncomingNotification {
  const GoalTerminalNotification({
    required this.goalId,
    required this.status,
    this.description = '',
    this.message,
    this.error,
  });

  final String goalId;

  /// `completed` or `failed`.
  final String status;
  final String description;
  final String? message;
  final String? error;

  @override
  String get key => 'goal:$goalId:$status';
}

/// `{"kind": "consent_pending", "session_id", "tool_name", "tool_call_id", "question"}`.
///
/// Navigation only: the payload carries no answer, option or action, and the
/// app never answers from a notification (ADR-0032).
final class ConsentPendingNotification extends IncomingNotification {
  const ConsentPendingNotification({
    required this.sessionId,
    required this.toolName,
    required this.toolCallId,
    required this.question,
  });

  final String sessionId;
  final String toolName;
  final String toolCallId;
  final String question;

  @override
  String get key => 'consent:$sessionId:$toolCallId';
}

String _required(Map<String, dynamic> data, String key) {
  final value = data[key];
  return value is String ? value.trim() : '';
}

String? _optionalOrNull(Map<String, dynamic> data, String key) {
  final value = data[key];
  if (value is! String) return null;
  return value.isEmpty ? null : value;
}

/// Decode one push payload, or `null` when it is not one this app shows.
///
/// Never throws: non-JSON, a non-object, an unknown or missing `kind`, and a
/// payload missing one of its required ids all yield `null`.
IncomingNotification? decodeNotificationPayload(String raw) {
  final Object? decoded;
  try {
    decoded = jsonDecode(raw);
  } on FormatException {
    return null;
  }
  if (decoded is! Map<String, dynamic>) return null;

  switch (_required(decoded, 'kind')) {
    case goalTerminalKind:
      final goalId = _required(decoded, 'goal_id');
      final status = _required(decoded, 'status');
      // The only two terminal outcomes the publisher emits; anything else is
      // an unknown payload, not a goal outcome to guess at.
      if (goalId.isEmpty || (status != goalCompleted && status != goalFailed)) return null;
      return GoalTerminalNotification(
        goalId: goalId,
        status: status,
        description: _optionalOrNull(decoded, 'description') ?? '',
        message: _optionalOrNull(decoded, 'message'),
        error: _optionalOrNull(decoded, 'error'),
      );

    case consentPendingKind:
      final sessionId = _required(decoded, 'session_id');
      final toolName = _required(decoded, 'tool_name');
      final toolCallId = _required(decoded, 'tool_call_id');
      final question = _required(decoded, 'question');
      if (sessionId.isEmpty || toolName.isEmpty || toolCallId.isEmpty || question.isEmpty) {
        return null;
      }
      return ConsentPendingNotification(
        sessionId: sessionId,
        toolName: toolName,
        toolCallId: toolCallId,
        question: question,
      );

    default:
      return null;
  }
}

/// Joins [facts] with an em dash, dropping empty ones; null when all are empty.
String? joinFacts(List<String?> facts) {
  final kept = <String>[
    for (final fact in facts)
      if (fact != null && fact.trim().isNotEmpty) fact.trim(),
  ];
  return kept.isEmpty ? null : kept.join(' — ');
}

/// The one goal title/body rule local and push notifications share.
({String title, String body}) goalText({
  required String status,
  required String description,
  String? message,
  String? error,
}) {
  if (status == goalCompleted) {
    final trimmedDescription = description.trim();
    final trimmedMessage = message?.trim() ?? '';
    final body = trimmedDescription.isNotEmpty
        ? trimmedDescription
        : (trimmedMessage.isNotEmpty ? trimmedMessage : 'A goal finished.');
    return (title: 'Goal completed', body: body);
  }
  final body = joinFacts(<String?>[description, error]);
  return (title: 'Goal failed', body: body ?? 'A goal failed.');
}

/// The title and body the app composes from the facts.
({String title, String body}) notificationText(IncomingNotification notification) {
  switch (notification) {
    case GoalTerminalNotification(:final status, :final description, :final message, :final error):
      return goalText(
        status: status,
        description: description,
        message: message,
        error: error,
      );

    case ConsentPendingNotification(:final question):
      final body = question.trim();
      return (
        title: 'Consent needed',
        body: body.isEmpty ? 'A tool call is waiting for your approval.' : body,
      );
  }
}

/// A stable Android notification id for an idempotency key: FNV-1a over the
/// key's UTF-8 bytes, masked to 31 bits, so a duplicate replaces the card in
/// place instead of posting a second one.
int notificationIdFor(String key) {
  var hash = 0x811c9dc5;
  for (final byte in utf8.encode(key)) {
    hash ^= byte;
    hash = (hash * 0x01000193) & 0xffffffff;
  }
  return hash & 0x7fffffff;
}
