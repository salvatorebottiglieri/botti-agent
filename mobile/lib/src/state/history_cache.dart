/// The device-side read model of Cortex: the last sessions list and the turns
/// of the most recently opened sessions, kept in `shared_preferences` under
/// `cortex.cache.*`, scoped to the pairing and free of any credential.
///
/// The cache is a read model, never the truth: the server's database stays the
/// truth, and a successful answer replaces what is rendered and rewrites what
/// is saved. No token or auth header is ever part of the payload.
library;

import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../api/models.dart';
import '../storage/pairing_store.dart';
import 'chat_state.dart';

/// The cache's pinned constants.
abstract final class CortexCache {
  static const int schemaVersion = 1;
  static const String keyPrefix = 'cortex.cache.';
  static const String entryKey = '${keyPrefix}history';
  static const int maxSessions = 3;
  static const Duration writeDebounce = Duration(milliseconds: 250);
}

/// One cached turn: the local view of a turn, its stream cursor and the server
/// turn id needed to resume it.
class CachedTurn {
  const CachedTurn({
    required this.turnId,
    this.serverTurnId,
    this.lastSeq = 0,
    required this.userMessage,
    this.status = TurnStatus.streaming,
    this.reasoning = '',
    this.note,
    this.done,
    this.parts = const <TurnPart>[],
  });

  factory CachedTurn.fromTurn(Turn turn) {
    return CachedTurn(
      turnId: turn.id,
      serverTurnId: turn.serverTurnId,
      lastSeq: turn.lastSeq,
      userMessage: turn.userMessage,
      // A resuming turn is a cut turn on disk: a cold start resumes it.
      status: turn.status == TurnStatus.resuming
          ? TurnStatus.disconnected
          : turn.status,
      reasoning: turn.reasoning,
      note: turn.note,
      done: turn.done,
      parts: turn.parts,
    );
  }

  final String turnId;
  final String? serverTurnId;
  final int lastSeq;
  final String userMessage;
  final TurnStatus status;
  final String reasoning;
  final String? note;
  final DoneInfo? done;
  final List<TurnPart> parts;

  Turn toTurn() {
    return Turn(
      id: turnId,
      userMessage: userMessage,
      parts: parts,
      reasoning: reasoning,
      status: status,
      done: done,
      note: note,
      serverTurnId: serverTurnId,
      lastSeq: lastSeq,
    );
  }

  Map<String, Object?> toJson() {
    return <String, Object?>{
      'turnId': turnId,
      'serverTurnId': serverTurnId,
      'lastSeq': lastSeq,
      'userMessage': userMessage,
      'status': status.name,
      'reasoning': reasoning,
      'note': note,
      'done': done == null ? null : _doneToJson(done!),
      'parts': <Object?>[for (final part in parts) _partToJson(part)],
    };
  }

  /// Decode one cached turn, or null when its shape is not the cache's.
  static CachedTurn? fromJson(Object? json) {
    if (json is! Map) return null;
    try {
      final map = Map<String, Object?>.from(json);
      final turnId = map['turnId'];
      final userMessage = map['userMessage'];
      if (turnId is! String || userMessage is! String) return null;
      final status = _statusFromJson(map['status']);
      if (status == null) return null;
      final rawParts = map['parts'];
      final List<TurnPart> parts;
      if (rawParts == null) {
        parts = const <TurnPart>[];
      } else {
        final decoded = _partsFromJson(rawParts);
        if (decoded == null) return null;
        parts = decoded;
      }
      final DoneInfo? done;
      if (map['done'] == null) {
        done = null;
      } else {
        final decoded = _doneFromJson(map['done']);
        if (decoded == null) return null;
        done = decoded;
      }
      final lastSeq = map['lastSeq'];
      return CachedTurn(
        turnId: turnId,
        serverTurnId: map['serverTurnId'] is String ? map['serverTurnId'] as String : null,
        lastSeq: lastSeq is num ? lastSeq.toInt() : 0,
        userMessage: userMessage,
        status: status,
        reasoning: map['reasoning'] is String ? map['reasoning'] as String : '',
        note: map['note'] is String ? map['note'] as String : null,
        done: done,
        parts: parts,
      );
    } catch (_) {
      return null;
    }
  }

  static TurnStatus? _statusFromJson(Object? raw) {
    if (raw is! String) return null;
    for (final status in TurnStatus.values) {
      if (status.name == raw) {
        return status == TurnStatus.resuming ? TurnStatus.disconnected : status;
      }
    }
    return null;
  }

  static Map<String, Object?>? _doneToJson(DoneInfo done) {
    return <String, Object?>{
      'finalMessage': done.finalMessage,
      'toolCalls': done.toolCalls,
      'iterations': done.iterations,
    };
  }

  static DoneInfo? _doneFromJson(Object? raw) {
    if (raw is! Map) return null;
    try {
      final map = Map<String, Object?>.from(raw);
      final finalMessage = map['finalMessage'];
      if (finalMessage is! String) return null;
      final toolCalls = map['toolCalls'] is List
          ? (map['toolCalls'] as List).whereType<String>().toList(growable: false)
          : const <String>[];
      final iterations = map['iterations'];
      return DoneInfo(
        finalMessage: finalMessage,
        toolCalls: toolCalls,
        iterations: iterations is num ? iterations.toInt() : 0,
      );
    } catch (_) {
      return null;
    }
  }

  static Map<String, Object?> _partToJson(TurnPart part) {
    return switch (part) {
      TextPart() => <String, Object?>{
          'kind': 'text',
          'id': part.id,
          'text': part.text,
        },
      ToolPart() => <String, Object?>{
          'kind': 'tool',
          'id': part.id,
          'toolName': part.toolName,
          'toolCallId': part.toolCallId,
          'success': part.success,
          'output': part.output,
          'error': part.error,
          'durationMs': part.durationMs,
          'startedAt': part.startedAt.toUtc().toIso8601String(),
          'arguments': part.arguments,
        },
      AskUserPart() => <String, Object?>{
          'kind': 'ask',
          'id': part.id,
          'question': part.question,
          'options': part.options,
          'answer': part.answer,
        },
      ConsentPart() => <String, Object?>{
          'kind': 'consent',
          'id': part.id,
          'toolName': part.toolName,
          'toolCallId': part.toolCallId,
          'question': part.question,
          'options': part.options,
          'answer': part.answer,
        },
      ErrorPart() => <String, Object?>{
          'kind': 'error',
          'id': part.id,
          'message': part.message,
          'code': part.code,
        },
    };
  }

  static List<TurnPart>? _partsFromJson(Object? raw) {
    if (raw is! List) return null;
    final parts = <TurnPart>[];
    for (final item in raw) {
      if (item is! Map) return null;
      final map = Map<String, Object?>.from(item);
      final kind = map['kind'];
      final id = map['id'];
      if (kind is! String || id is! String) return null;
      final options = map['options'] is List
          ? (map['options'] as List).whereType<String>().toList(growable: false)
          : const <String>[];
      final answer = map['answer'] is String ? map['answer'] as String : null;
      switch (kind) {
        case 'text':
          final text = map['text'];
          if (text is! String) return null;
          parts.add(TextPart(id: id, text: text));
        case 'tool':
          final success = map['success'];
          if (success != null && success is! bool) return null;
          final startedAtRaw = map['startedAt'];
          final startedAt = startedAtRaw is String ? DateTime.tryParse(startedAtRaw) : null;
          parts.add(
            ToolPart(
              id: id,
              toolName: map['toolName'] is String ? map['toolName'] as String : '',
              toolCallId: map['toolCallId'] is String ? map['toolCallId'] as String : '',
              startedAt: startedAt ?? DateTime.fromMillisecondsSinceEpoch(0, isUtc: true),
              durationMs: map['durationMs'] is num ? (map['durationMs'] as num).toDouble() : null,
              success: success as bool?,
              output: map['output'] is String ? map['output'] as String : null,
              error: map['error'] is String ? map['error'] as String : null,
              arguments: _argumentsFromJson(map['arguments']),
            ),
          );
        case 'ask':
          final question = map['question'];
          if (question is! String) return null;
          parts.add(AskUserPart(id: id, question: question, options: options, answer: answer));
        case 'consent':
          parts.add(
            ConsentPart(
              id: id,
              toolName: map['toolName'] is String ? map['toolName'] as String : '',
              toolCallId: map['toolCallId'] is String ? map['toolCallId'] as String : '',
              question: map['question'] is String ? map['question'] as String : '',
              options: options,
              answer: answer,
            ),
          );
        case 'error':
          final message = map['message'];
          if (message is! String) return null;
          parts.add(
            ErrorPart(
              id: id,
              message: message,
              code: map['code'] is String ? map['code'] as String : null,
            ),
          );
        default:
          return null;
      }
    }
    return parts;
  }

  static Map<String, Object?>? _argumentsFromJson(Object? raw) {
    if (raw is! Map) return null;
    final result = <String, Object?>{};
    for (final entry in raw.entries) {
      final key = entry.key;
      if (key is String) result[key] = entry.value;
    }
    return result;
  }
}

/// The versioned cache entry for one pairing.
class CachedHistory {
  const CachedHistory({
    this.version = CortexCache.schemaVersion,
    required this.baseUrl,
    required this.cachedAt,
    this.sessions = const <Session>[],
    this.turns = const <String, List<CachedTurn>>{},
  });

  final int version;
  final String baseUrl;
  final DateTime cachedAt;
  final List<Session> sessions;
  final Map<String, List<CachedTurn>> turns;

  Map<String, Object?> toJson() {
    return <String, Object?>{
      'version': version,
      'baseUrl': baseUrl,
      'cachedAt': cachedAt.toUtc().toIso8601String(),
      'sessions': <Object?>[
        for (final session in sessions)
          <String, Object?>{
            'id': session.id,
            'state': session.state,
            'createdAt': session.createdAt?.toUtc().toIso8601String(),
            'lastActivityAt': session.lastActivityAt?.toUtc().toIso8601String(),
            'endedAt': session.endedAt?.toUtc().toIso8601String(),
            'traceEnabled': session.traceEnabled,
          },
      ],
      'turns': <String, Object?>{
        for (final entry in turns.entries)
          entry.key: <Object?>[for (final turn in entry.value) turn.toJson()],
      },
    };
  }

  /// Decode a cache entry, or null on a version, pairing or shape mismatch.
  ///
  /// Never throws: a malformed or stale entry is discarded silently, never
  /// rendered and never fatal.
  static CachedHistory? fromJson(Map<String, Object?> json, {required String baseUrl}) {
    try {
      final version = json['version'];
      if (version is! int || version != CortexCache.schemaVersion) return null;
      final storedBaseUrl = json['baseUrl'];
      if (storedBaseUrl is! String || storedBaseUrl != baseUrl) return null;
      final rawCachedAt = json['cachedAt'];
      final cachedAt = rawCachedAt is String ? DateTime.tryParse(rawCachedAt) : null;
      if (cachedAt == null) return null;
      final rawSessions = json['sessions'];
      if (rawSessions is! List) return null;
      final sessions = <Session>[];
      for (final item in rawSessions) {
        if (item is! Map) return null;
        sessions.add(Session.fromJson(Map<String, dynamic>.from(item)));
      }
      final rawTurns = json['turns'];
      if (rawTurns is! Map) return null;
      final turns = <String, List<CachedTurn>>{};
      for (final entry in rawTurns.entries) {
        final key = entry.key;
        if (key is! String) return null;
        final value = entry.value;
        final items = value is List
            ? value
            : (value is Map ? <Object?>[value] : null);
        if (items == null) return null;
        final list = <CachedTurn>[];
        for (final item in items) {
          final turn = CachedTurn.fromJson(item);
          if (turn == null) return null;
          list.add(turn);
        }
        turns[key] = list;
      }
      return CachedHistory(
        version: version,
        baseUrl: storedBaseUrl,
        cachedAt: cachedAt,
        sessions: sessions,
        turns: turns,
      );
    } catch (_) {
      return null;
    }
  }
}

/// The storage seam: a fake in tests, `shared_preferences` in the app.
abstract interface class HistoryCache {
  Future<CachedHistory?> load();

  Future<void> save(CachedHistory history);

  Future<void> clear();
}

/// Device storage: one versioned JSON entry under `cortex.cache.`, scoped to the
/// pairing's base URL and validated on every read.
class SharedPreferencesHistoryCache implements HistoryCache {
  SharedPreferencesHistoryCache({SharedPreferences? preferences})
      : _preferences = preferences;

  final SharedPreferences? _preferences;

  /// The platform store; null when the plugin is unavailable.
  ///
  /// The legacy `getInstance()` goes through a method channel that never
  /// answers when no platform implementation is registered (widget tests that
  /// do not mock shared_preferences). The async platform is registered by the
  /// same federated implementations, so its absence is the availability probe.
  Future<SharedPreferences?> get _prefs async {
    final injected = _preferences;
    if (injected != null) return injected;
    try {
      SharedPreferencesAsync();
    } on StateError {
      return null;
    }
    try {
      return await SharedPreferences.getInstance();
    } on MissingPluginException {
      return null;
    } on PlatformException {
      return null;
    }
  }

  @override
  Future<CachedHistory?> load() async {
    try {
      final prefs = await _prefs;
      if (prefs == null) return null;
      final raw = prefs.getString(CortexCache.entryKey);
      if (raw == null || raw.isEmpty) return null;
      final pairingBaseUrl = prefs.getString(DevicePairingStore.urlKey);
      if (pairingBaseUrl == null || pairingBaseUrl.isEmpty) return null;
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return null;
      return CachedHistory.fromJson(
        Map<String, Object?>.from(decoded),
        baseUrl: pairingBaseUrl,
      );
    } catch (_) {
      // Storage unavailable or the entry is corrupt: no cache, never a crash.
      return null;
    }
  }

  @override
  Future<void> save(CachedHistory history) async {
    try {
      final prefs = await _prefs;
      if (prefs == null) return;
      await prefs.setString(CortexCache.entryKey, jsonEncode(history.toJson()));
    } catch (_) {
      // Storage unavailable: the app still runs, with no cache.
    }
  }

  @override
  Future<void> clear() async {
    try {
      final prefs = await _prefs;
      if (prefs == null) return;
      final keys = prefs
          .getKeys()
          .where((key) => key.startsWith(CortexCache.keyPrefix))
          .toList(growable: false);
      for (final key in keys) {
        await prefs.remove(key);
      }
    } catch (_) {
      // Storage unavailable: nothing to clear.
    }
  }
}

/// The device-backed history cache used by the app's bootstrap and provider.
HistoryCache deviceHistoryCache() => SharedPreferencesHistoryCache();
