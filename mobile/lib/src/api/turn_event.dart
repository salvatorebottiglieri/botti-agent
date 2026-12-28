/// The loop's events, as the wire names them.
///
/// `docs/specs/agentic-loop.md` § "The event stream": `event_type` **is** the
/// wire name, and the only renamed fields are `done`'s `final_message` (was
/// `message`) and `tool_calls` (was `tools_used`).
library;

import 'dart:convert';

import 'sse.dart';

/// One event of a chat turn.
sealed class TurnEvent {
  const TurnEvent();
}

/// The turn opened: the server's turn id and the session it belongs to.
final class TurnOpenedEvent extends TurnEvent {
  const TurnOpenedEvent({required this.turnId, required this.sessionId});

  final String turnId;
  final String sessionId;
}

/// The loop is working on an iteration. It carries a placeholder, not the
/// model's reasoning.
final class ThinkingEvent extends TurnEvent {
  const ThinkingEvent(this.message);

  final String message;
}

/// A chunk of response text. Consumers append; they never assume a chunk size.
final class TextDeltaEvent extends TurnEvent {
  const TextDeltaEvent(this.delta);

  final String delta;
}

/// A tool call started.
final class ToolStartEvent extends TurnEvent {
  const ToolStartEvent({required this.toolName, required this.toolCallId});

  final String toolName;
  final String toolCallId;
}

/// A tool call finished, successfully or not.
final class ToolDoneEvent extends TurnEvent {
  const ToolDoneEvent({
    required this.toolName,
    required this.toolCallId,
    required this.success,
    this.output,
    this.error,
    this.executionTimeMs,
  });

  final String toolName;
  final String toolCallId;
  final bool success;
  final String? output;
  final String? error;
  final double? executionTimeMs;
}

/// The loop halted to ask a clarifying question.
final class AskUserEvent extends TurnEvent {
  const AskUserEvent({required this.question, required this.options});

  final String question;
  final List<String> options;
}

/// The loop halted until a human approves or denies a host call.
final class ConsentRequestedEvent extends TurnEvent {
  const ConsentRequestedEvent({
    required this.toolName,
    required this.toolCallId,
    required this.question,
    required this.options,
  });

  final String toolName;
  final String toolCallId;
  final String question;
  final List<String> options;
}

/// The turn's final answer and metadata.
final class TurnDoneEvent extends TurnEvent {
  const TurnDoneEvent({
    required this.finalMessage,
    required this.toolCalls,
    required this.iterations,
  });

  final String finalMessage;
  final List<String> toolCalls;
  final int iterations;
}

/// The turn failed. [code] is `max_iterations` or null.
final class TurnErrorEvent extends TurnEvent {
  const TurnErrorEvent({required this.error, this.code});

  final String error;
  final String? code;
}

/// Decode one frame, or `null` when it is not an event this app knows.
///
/// An unknown `event:` name and a frame whose data is not a JSON object are
/// both ignored: a newer server must not break an older app, and one malformed
/// frame must not end the turn.
TurnEvent? decodeTurnEvent(SseFrame frame) {
  final Object? decoded;
  try {
    decoded = jsonDecode(frame.data);
  } on FormatException {
    return null;
  }
  if (decoded is! Map<String, dynamic>) return null;
  final data = decoded;

  String str(String key) => data[key] is String ? data[key] as String : '';
  String? strOrNull(String key) => data[key] is String ? data[key] as String : null;
  bool boolean(String key) => data[key] == true;
  double? numOrNull(String key) => data[key] is num ? (data[key] as num).toDouble() : null;
  int intOrZero(String key) => data[key] is num ? (data[key] as num).toInt() : 0;
  List<String> strings(String key) => data[key] is List
      ? (data[key] as List).whereType<String>().toList(growable: false)
      : const <String>[];

  return switch (frame.event) {
    'turn' => TurnOpenedEvent(turnId: str('turn_id'), sessionId: str('session_id')),
    'thinking' => ThinkingEvent(str('message')),
    'text' => TextDeltaEvent(str('delta')),
    'tool_start' => ToolStartEvent(
        toolName: str('tool_name'),
        toolCallId: str('tool_call_id'),
      ),
    'tool_done' => ToolDoneEvent(
        toolName: str('tool_name'),
        toolCallId: str('tool_call_id'),
        success: boolean('success'),
        output: strOrNull('output'),
        error: strOrNull('error'),
        executionTimeMs: numOrNull('execution_time_ms'),
      ),
    'ask_user' => AskUserEvent(question: str('question'), options: strings('options')),
    'consent_requested' => ConsentRequestedEvent(
        toolName: str('tool_name'),
        toolCallId: str('tool_call_id'),
        question: str('question'),
        options: strings('options'),
      ),
    'done' => TurnDoneEvent(
        finalMessage: str('final_message'),
        toolCalls: strings('tool_calls'),
        iterations: intOrZero('iterations'),
      ),
    'error' => TurnErrorEvent(error: str('error'), code: strOrNull('code')),
    _ => null,
  };
}
