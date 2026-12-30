/// The REST payloads the app reads, parsed leniently: a field the server drops
/// must not crash a screen.
library;

import 'dart:convert';

String _str(Object? value, [String fallback = '']) => value is String ? value : fallback;

String? _strOrNull(Object? value) => value is String && value.isNotEmpty ? value : null;

bool _bool(Object? value) => value == true;

int _int(Object? value) => value is num ? value.toInt() : 0;

double? _double(Object? value) => value is num ? value.toDouble() : null;

DateTime? _date(Object? value) => value is String ? DateTime.tryParse(value) : null;

/// A string-keyed view of a JSON map, keeping only string keys; null when
/// [value] is not a map.
Map<String, Object?>? stringKeyedMap(Object? value) {
  if (value is! Map) return null;
  final result = <String, Object?>{};
  for (final entry in value.entries) {
    final key = entry.key;
    if (key is String) result[key] = entry.value;
  }
  return result;
}

/// Tool arguments: a decoded JSON object map; anything else is empty.
Map<String, Object?> _arguments(Object? value) {
  var decoded = value;
  if (decoded is String) {
    try {
      decoded = jsonDecode(decoded);
    } catch (_) {
      return <String, Object?>{};
    }
  }
  return stringKeyedMap(decoded) ?? <String, Object?>{};
}

List<ToolCall> _toolCalls(Object? value) {
  if (value is! List) return const <ToolCall>[];
  final calls = <ToolCall>[];
  for (final entry in value) {
    if (entry is Map) calls.add(ToolCall.fromJson(stringKeyedMap(entry)!));
  }
  return List<ToolCall>.unmodifiable(calls);
}

/// One component of `GET /health`.
class HealthComponent {
  const HealthComponent({required this.name, required this.status, this.latencyMs, this.error});

  factory HealthComponent.fromJson(String name, Map<String, dynamic> json) {
    return HealthComponent(
      name: name,
      status: _str(json['status'], 'unknown'),
      latencyMs: _double(json['latency_ms']),
      error: _strOrNull(json['error']),
    );
  }

  final String name;

  /// `healthy`, `unhealthy` or `unknown`.
  final String status;
  final double? latencyMs;
  final String? error;
}

/// `GET /health`: the per-component status surface.
class Health {
  const Health({
    required this.status,
    required this.components,
    required this.version,
    this.timestamp,
    this.roundTrip,
  });

  factory Health.fromJson(Map<String, dynamic> json, {Duration? roundTrip}) {
    final raw = json['components'];
    final components = <String, HealthComponent>{};
    if (raw is Map) {
      for (final entry in raw.entries) {
        if (entry.value is Map<String, dynamic>) {
          components[entry.key.toString()] = HealthComponent.fromJson(
            entry.key.toString(),
            entry.value as Map<String, dynamic>,
          );
        }
      }
    }
    return Health(
      status: _str(json['status'], 'unknown'),
      components: components,
      version: _str(json['version'], 'unknown'),
      timestamp: _date(json['timestamp']),
      roundTrip: roundTrip,
    );
  }

  final String status;
  final Map<String, HealthComponent> components;
  final String version;
  final DateTime? timestamp;

  /// The HTTP round trip the app measured itself (the server reports its own
  /// per-component latency, which is a different number).
  final Duration? roundTrip;

  bool get isHealthy => status == 'healthy';
}

/// A session row (`/sessions`, `/sessions/{id}`).
class Session {
  const Session({
    required this.id,
    required this.state,
    this.createdAt,
    this.lastActivityAt,
    this.endedAt,
    this.traceEnabled = false,
  });

  factory Session.fromJson(Map<String, dynamic> json) {
    return Session(
      id: _str(json['id']),
      state: _str(json['state'], 'unknown'),
      createdAt: _date(json['created_at']),
      lastActivityAt: _date(json['last_activity_at']),
      endedAt: _date(json['ended_at']),
      traceEnabled: _bool(json['trace_enabled']),
    );
  }

  final String id;

  /// `active`, `idle` or `ended`.
  final String state;
  final DateTime? createdAt;
  final DateTime? lastActivityAt;
  final DateTime? endedAt;
  final bool traceEnabled;

  bool get isEnded => state == 'ended';

  /// Only an idle session can be resumed; an active one is already usable.
  bool get canResume => state == 'idle';

  /// The time a list tile shows: last activity, falling back to creation.
  DateTime? get activity => lastActivityAt ?? createdAt;
}

/// One tool call stored on an assistant message: id, name and arguments.
class ToolCall {
  const ToolCall({
    required this.id,
    required this.name,
    this.arguments = const <String, Object?>{},
  });

  factory ToolCall.fromJson(Map<String, dynamic> json) {
    return ToolCall(
      id: _str(json['id']),
      name: _str(json['name']),
      arguments: _arguments(json['arguments']),
    );
  }

  final String id;
  final String name;
  final Map<String, Object?> arguments;
}

/// One message of a session's history.
class ChatMessage {
  const ChatMessage({
    required this.id,
    required this.role,
    required this.content,
    this.toolCalls = const <ToolCall>[],
    this.toolCallId,
    this.createdAt,
  });

  factory ChatMessage.fromJson(Map<String, dynamic> json) {
    return ChatMessage(
      id: _str(json['id']),
      role: _str(json['role'], 'assistant'),
      content: _str(json['content']),
      toolCalls: _toolCalls(json['tool_calls']),
      toolCallId: _strOrNull(json['tool_call_id']),
      createdAt: _date(json['created_at']),
    );
  }

  final String id;

  /// `user`, `assistant` or `tool_result`.
  final String role;
  final String content;

  /// The structured calls stored on an assistant row.
  final List<ToolCall> toolCalls;

  /// The call id a `tool_result` answers, when the server exposes it.
  final String? toolCallId;
  final DateTime? createdAt;

  bool get isUser => role == 'user';

  bool get isToolResult => role == 'tool_result';
}

/// `GET /sessions/{id}`: the session and its messages.
class SessionConversation {
  const SessionConversation({required this.session, required this.messages});

  factory SessionConversation.fromJson(Map<String, dynamic> json) {
    final rawMessages = json['messages'];
    return SessionConversation(
      session: Session.fromJson(
        json['session'] is Map<String, dynamic>
            ? json['session'] as Map<String, dynamic>
            : const <String, dynamic>{},
      ),
      messages: rawMessages is List
          ? rawMessages
              .whereType<Map<String, dynamic>>()
              .map(ChatMessage.fromJson)
              .toList(growable: false)
          : const <ChatMessage>[],
    );
  }

  final Session session;
  final List<ChatMessage> messages;
}

/// One step of a goal.
class GoalStep {
  const GoalStep({required this.stepNumber, required this.action, this.result, this.error});

  factory GoalStep.fromJson(Map<String, dynamic> json) {
    return GoalStep(
      stepNumber: _int(json['step_number']),
      action: _str(json['action']),
      result: _strOrNull(json['result']),
      error: _strOrNull(json['error']),
    );
  }

  final int stepNumber;
  final String action;
  final String? result;
  final String? error;

  bool get failed => error != null;
}

/// A goal (`/goals`); also the `completed`/`failed` result shape of
/// `GET /goals/{id}`, which the route returns as a union.
class Goal {
  const Goal({
    required this.id,
    required this.description,
    required this.status,
    required this.priority,
    this.createdAt,
    this.startedAt,
    this.completedAt,
    this.error,
    this.steps = const <GoalStep>[],
    this.resultMessage,
    this.iterations,
  });

  factory Goal.fromJson(Map<String, dynamic> json) {
    final rawSteps = json['steps'];
    return Goal(
      id: _str(json['id']),
      description: _str(json['description']),
      status: _str(json['status'], 'unknown'),
      priority: _str(json['priority'], 'normal'),
      createdAt: _epoch(json['created_at']),
      startedAt: _epoch(json['started_at']),
      completedAt: _epoch(json['completed_at']),
      error: _strOrNull(json['error']),
      steps: rawSteps is List
          ? rawSteps
              .whereType<Map<String, dynamic>>()
              .map(GoalStep.fromJson)
              .toList(growable: false)
          : const <GoalStep>[],
    );
  }

  /// `GET /goals/{id}` answers `GoalResultResponse` once the goal is done:
  /// `{goal_id, success, message, iterations, error}`. It is the same goal,
  /// with less of it, so it is read into the same type.
  factory Goal.fromResultJson(Map<String, dynamic> json) {
    final success = _bool(json['success']);
    return Goal(
      id: _str(json['goal_id']),
      description: _str(json['message']),
      status: success ? 'completed' : 'failed',
      priority: 'normal',
      error: _strOrNull(json['error']),
      resultMessage: _str(json['message']),
      iterations: _int(json['iterations']),
    );
  }

  /// True for the result shape, so the detail route's union can be told apart.
  static bool isResultShape(Map<String, dynamic> json) => json.containsKey('goal_id');

  final String id;
  final String description;
  final String status;
  final String priority;
  final DateTime? createdAt;
  final DateTime? startedAt;
  final DateTime? completedAt;
  final String? error;
  final List<GoalStep> steps;
  final String? resultMessage;
  final int? iterations;

  bool get isTerminal => status == 'completed' || status == 'failed' || status == 'cancelled';

  bool get isRunning => status == 'running' || status == 'pending';

  bool get succeeded => status == 'completed';

  Goal copyWith({String? status, List<GoalStep>? steps, String? error}) {
    return Goal(
      id: id,
      description: description,
      status: status ?? this.status,
      priority: priority,
      createdAt: createdAt,
      startedAt: startedAt,
      completedAt: completedAt,
      error: error ?? this.error,
      steps: steps ?? this.steps,
      resultMessage: resultMessage,
      iterations: iterations,
    );
  }
}

/// One minion row (`/admin/minions`, `/admin/minions/{id}`).
class Minion {
  const Minion({
    required this.minionId,
    required this.minionType,
    required this.state,
    this.minionVersion,
    this.registeredAt,
    this.lastHeartbeatAt,
    this.lastKnownIp,
    this.metadata = const <String, dynamic>{},
  });

  factory Minion.fromJson(Map<String, dynamic> json) {
    final rawMetadata = json['metadata'];
    return Minion(
      minionId: _str(json['minion_id']),
      minionType: _str(json['minion_type']),
      minionVersion: _strOrNull(json['minion_version']),
      state: _str(json['state'], 'unknown'),
      registeredAt: _date(json['registered_at']),
      lastHeartbeatAt: _date(json['last_heartbeat_at']),
      lastKnownIp: _strOrNull(json['last_known_ip']),
      metadata: rawMetadata is Map
          ? <String, dynamic>{
              for (final entry in rawMetadata.entries) entry.key.toString(): entry.value,
            }
          : const <String, dynamic>{},
    );
  }

  final String minionId;
  final String minionType;
  final String? minionVersion;
  final String state;
  final DateTime? registeredAt;
  final DateTime? lastHeartbeatAt;
  final String? lastKnownIp;
  final Map<String, dynamic> metadata;
}

/// One device's UnifiedPush endpoint registered with Cortex
/// (`POST /notifications/subscriptions`).
class PushSubscription {
  const PushSubscription({required this.id, required this.endpoint, this.deviceLabel});

  factory PushSubscription.fromJson(Map<String, dynamic> json) {
    return PushSubscription(
      id: _str(json['id']),
      endpoint: _str(json['endpoint']),
      deviceLabel: _strOrNull(json['device_label']),
    );
  }

  final String id;
  final String endpoint;
  final String? deviceLabel;
}

/// `GET /sessions/{id}/pending-consent`: the frozen card a reopened session
/// rebuilds from the server's own truth. `options` are the server's labels, in
/// order; the app never invents one.
class PendingConsent {
  const PendingConsent({
    required this.sessionId,
    required this.toolName,
    required this.toolCallId,
    required this.question,
    required this.options,
  });

  factory PendingConsent.fromJson(Map<String, dynamic> json) {
    final rawOptions = json['options'];
    return PendingConsent(
      sessionId: _str(json['session_id']),
      toolName: _str(json['tool_name']),
      toolCallId: _str(json['tool_call_id']),
      question: _str(json['question']),
      options: rawOptions is List
          ? rawOptions.whereType<String>().toList(growable: false)
          : const <String>[],
    );
  }

  final String sessionId;
  final String toolName;
  final String toolCallId;
  final String question;
  final List<String> options;
}

/// Goal timestamps are epoch seconds (`float`) while session timestamps are
/// ISO strings; a goal parsed as a date is null rather than 1970.
DateTime? _epoch(Object? value) {
  if (value is! num) return null;
  return DateTime.fromMillisecondsSinceEpoch((value * 1000).round(), isUtc: true);
}
