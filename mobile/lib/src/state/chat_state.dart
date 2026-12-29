/// One turn of the loop, as the app builds it from the stream: a sequence of
/// parts rather than a single bubble, because the interesting part of an agent
/// turn is the tools between the text runs.
library;

import '../api/models.dart';
import '../api/think.dart';

/// The loop's literal failure prefix on a stored `tool_result`. History has no
/// success flag; the prefix is the storage convention.
const String _errorPrefix = 'Error: ';

/// Where a turn stands.
enum TurnStatus {
  /// Frames are arriving.
  streaming,

  /// The loop halted on `ask_user` or `consent_requested`; the answer is the
  /// next message on the same session.
  awaitingAnswer,

  /// A `done` frame closed the turn.
  complete,

  /// The stream ended without a `done` frame. The turn is kept; nothing was
  /// lost except the closing metadata.
  incomplete,

  /// The server sent an `error` frame.
  failed,

  /// The transport failed mid-stream. The turn is kept and the reconnect is
  /// explicit.
  disconnected,

  /// The resume stream is open, before its first replayed frame.
  resuming;

  /// Whether the composer should offer to send.
  bool get acceptsInput =>
      this != TurnStatus.streaming && this != TurnStatus.resuming;
}

/// One visual part of an assistant turn.
sealed class TurnPart {
  const TurnPart({required this.id});

  /// Stable across rebuilds; the list keys rows by it.
  final String id;
}

/// A run of response text. Consecutive `text` deltas append to one of these.
final class TextPart extends TurnPart {
  const TextPart({required super.id, required this.text});

  final String text;

  TextPart appended(String delta) => TextPart(id: id, text: '$text$delta');
}

/// One tool call: it grows on `tool_start` and resolves in place on
/// `tool_done`.
final class ToolPart extends TurnPart {
  const ToolPart({
    required super.id,
    required this.toolName,
    required this.toolCallId,
    required this.startedAt,
    this.durationMs,
    this.success,
    this.output,
    this.error,
    this.arguments,
  });

  final String toolName;
  final String toolCallId;
  final DateTime startedAt;

  /// The server's execution time when it sent one, else the app's own stopwatch.
  final double? durationMs;
  final bool? success;
  final String? output;
  final String? error;

  /// The stored call's arguments, when history carries them; live `tool_start`
  /// frames do not.
  final Map<String, Object?>? arguments;

  bool get resolved => success != null;

  /// Failed, as opposed to still running.
  bool get failed => success == false;

  /// The line under the tool name: what it did or how it went.
  String? get outcomeText => failed ? (error ?? 'failed') : output;

  ToolPart resolvedWith({
    required bool success,
    String? output,
    String? error,
    double? executionTimeMs,
    required double fallbackDurationMs,
  }) {
    return ToolPart(
      id: id,
      toolName: toolName,
      toolCallId: toolCallId,
      startedAt: startedAt,
      durationMs: executionTimeMs ?? fallbackDurationMs,
      success: success,
      output: output,
      error: error,
      arguments: arguments,
    );
  }
}

/// The loop's clarifying question, frozen in the conversation with its
/// options. [answer] is the exact label that was sent as the next message.
final class AskUserPart extends TurnPart {
  const AskUserPart({
    required super.id,
    required this.question,
    required this.options,
    this.answer,
  });

  final String question;
  final List<String> options;
  final String? answer;

  bool get answered => answer != null;

  AskUserPart answeredWith(String label) =>
      AskUserPart(id: id, question: question, options: options, answer: label);
}

/// A pending host call awaiting consent, frozen in the conversation. It is a
/// card, not a modal: it cannot be dismissed by tapping outside.
final class ConsentPart extends TurnPart {
  const ConsentPart({
    required super.id,
    required this.toolName,
    required this.toolCallId,
    required this.question,
    required this.options,
    this.answer,
  });

  final String toolName;
  final String toolCallId;
  final String question;
  final List<String> options;
  final String? answer;

  bool get answered => answer != null;

  ConsentPart answeredWith(String label) => ConsentPart(
        id: id,
        toolName: toolName,
        toolCallId: toolCallId,
        question: question,
        options: options,
        answer: label,
      );
}

/// An `error` frame: the code and the text, kept in the turn.
final class ErrorPart extends TurnPart {
  const ErrorPart({required super.id, required this.message, this.code});

  final String message;
  final String? code;

  /// The human line: the error text, with the code when the loop named one.
  String get headline => switch (code) {
        null => 'The turn failed',
        'max_iterations' => 'The turn hit the iteration cap',
        _ => 'The turn failed ($code)',
      };
}

/// What the `done` frame carried.
class DoneInfo {
  const DoneInfo({
    required this.finalMessage,
    required this.toolCalls,
    required this.iterations,
  });

  final String finalMessage;
  final List<String> toolCalls;
  final int iterations;
}

/// One user message and the assistant's response to it.
class Turn {
  const Turn({
    required this.id,
    required this.userMessage,
    this.parts = const <TurnPart>[],
    this.reasoning = '',
    this.status = TurnStatus.streaming,
    this.thinking = false,
    this.done,
    this.note,
    this.serverTurnId,
    this.lastSeq = 0,
  });

  final String id;
  final String userMessage;

  /// The server's turn id from the opening `turn` frame, needed to resume.
  final String? serverTurnId;

  /// The highest SSE `id:` seq received for this turn.
  final int lastSeq;
  final List<TurnPart> parts;

  /// The model's reasoning for this turn, stripped out of the text it streamed.
  /// Shown behind a toggle, never as the answer.
  final String reasoning;
  final TurnStatus status;

  /// The loop is on an iteration with no text yet: show the thinking state.
  final bool thinking;
  final DoneInfo? done;

  /// A one-line explanation for [TurnStatus.incomplete] or
  /// [TurnStatus.disconnected].
  final String? note;

  bool get streaming => status == TurnStatus.streaming;

  bool get resuming => status == TurnStatus.resuming;

  /// Cut or still streaming: the turn is worth reconnecting through the resume
  /// route (or reconciling from history when it has no server turn id).
  bool get resumable =>
      status == TurnStatus.disconnected || status == TurnStatus.streaming;

  bool get awaitingAnswer => status == TurnStatus.awaitingAnswer;

  /// The answer text the read-aloud path speaks: the [TextPart]s in order,
  /// excluding reasoning, tool output, questions, errors and done metadata.
  String get answerMarkdown => parts
      .whereType<TextPart>()
      .map((part) => part.text)
      .join('\n');

  /// A turn is worth rendering even with no assistant parts yet: the user's
  /// message is there.
  List<TurnPart> get visibleParts => parts;

  TextPart? get lastText {
    for (var i = parts.length - 1; i >= 0; i--) {
      final part = parts[i];
      if (part is TextPart) return part;
    }
    return null;
  }

  ToolPart? toolByCallId(String callId) {
    for (var i = parts.length - 1; i >= 0; i--) {
      final part = parts[i];
      if (part is ToolPart && part.toolCallId == callId) return part;
    }
    return null;
  }

  /// The unresolved tool card, when a `tool_done` arrived without a usable id.
  ToolPart? get lastOpenTool {
    for (var i = parts.length - 1; i >= 0; i--) {
      final part = parts[i];
      if (part is ToolPart && !part.resolved) return part;
    }
    return null;
  }

  Turn copyWith({
    List<TurnPart>? parts,
    String? reasoning,
    TurnStatus? status,
    bool? thinking,
    DoneInfo? done,
    String? note,
    bool clearNote = false,
    String? serverTurnId,
    int? lastSeq,
  }) {
    return Turn(
      id: id,
      userMessage: userMessage,
      parts: parts ?? this.parts,
      reasoning: reasoning ?? this.reasoning,
      status: status ?? this.status,
      thinking: thinking ?? this.thinking,
      done: done ?? this.done,
      note: clearNote ? null : (note ?? this.note),
      serverTurnId: serverTurnId ?? this.serverTurnId,
      lastSeq: lastSeq ?? this.lastSeq,
    );
  }

  /// Replace the part with the same id, keeping order.
  Turn withPart(TurnPart part) {
    final next = <TurnPart>[
      for (final existing in parts) existing.id == part.id ? part : existing,
    ];
    return copyWith(parts: next);
  }
}

/// The chat screen's whole state: one session and its turns.
class ChatState {
  const ChatState({
    this.sessionId,
    this.sessionState,
    this.turns = const <Turn>[],
    this.historyLoading = false,
    this.checkingConsent = false,
    this.error,
    this.stale = false,
    this.cachedAt,
    this.unauthorized = false,
  });

  /// Null until the first message creates one.
  final String? sessionId;

  /// `active`, `idle`, `ended`, once known.
  final String? sessionState;
  final List<Turn> turns;
  final bool historyLoading;

  /// The pending-consent read for the opened session is in flight: the screen
  /// shows the loading card and never guesses an option.
  final bool checkingConsent;

  /// A session-level failure (could not open or create the session).
  final String? error;

  /// Cached state rendered without a successful server answer.
  final bool stale;

  /// When the rendered cache was last written.
  final DateTime? cachedAt;

  /// The server answered 401: a pairing problem, never a cache wipe.
  final bool unauthorized;

  Turn? get lastTurn => turns.isEmpty ? null : turns.last;

  bool get streaming => lastTurn?.streaming ?? false;

  bool get resuming => lastTurn?.resuming ?? false;

  bool get awaitingAnswer => lastTurn?.awaitingAnswer ?? false;

  bool get ended => sessionState == 'ended';

  bool get canSend =>
      !streaming && !resuming && !ended && !historyLoading;

  String? get lastUserMessage => turns.isEmpty ? null : turns.last.userMessage;

  ChatState copyWith({
    String? sessionId,
    String? sessionState,
    List<Turn>? turns,
    bool? historyLoading,
    bool? checkingConsent,
    String? error,
    bool clearError = false,
    bool? stale,
    DateTime? cachedAt,
    bool clearCachedAt = false,
    bool? unauthorized,
  }) {
    return ChatState(
      sessionId: sessionId ?? this.sessionId,
      sessionState: sessionState ?? this.sessionState,
      turns: turns ?? this.turns,
      historyLoading: historyLoading ?? this.historyLoading,
      checkingConsent: checkingConsent ?? this.checkingConsent,
      error: clearError ? null : (error ?? this.error),
      stale: stale ?? this.stale,
      cachedAt: clearCachedAt ? null : (cachedAt ?? this.cachedAt),
      unauthorized: unauthorized ?? this.unauthorized,
    );
  }

  /// Build the turn list from a session's stored messages. Stored tool rounds
  /// are rebuilt as [ToolPart] cards inside the user turn they belong to:
  /// assistant `tool_calls` become cards in order, `tool_result` rows resolve
  /// them by call id (legacy rows pair in order), and the final answer is split
  /// by [ThinkText] with its reasoning kept beside it.
  static ChatState fromConversation(SessionConversation conversation, {String? currentSessionId}) {
    final builder = _HistoryTurnBuilder();
    for (final message in conversation.messages) {
      if (message.isUser) {
        builder.startTurn('history-${message.id}', message.content);
        continue;
      }
      // A non-user row before any user row starts an empty-user turn only so
      // its parts (tool cards or answer text) have a turn to attach to.
      if (!builder.hasTurn) {
        builder.startTurn('history-${message.id}', '');
      }
      if (message.isToolResult) {
        builder.resolve(message);
        continue;
      }
      if (message.role != 'assistant') continue;

      final calls = message.toolCalls;
      if (calls.isNotEmpty) builder.addCalls(message, calls);
      if (message.content.isEmpty) continue;
      builder.addText(message);
    }
    builder.flush();
    return ChatState(
      sessionId: conversation.session.id,
      sessionState: conversation.session.state,
      turns: builder.turns,
    );
  }

  /// The session list's view of the same row.
  Session get sessionRow => Session(
        id: sessionId ?? '',
        state: sessionState ?? 'active',
        lastActivityAt: turns.isEmpty ? null : DateTime.now(),
      );
}

/// Walks a stored conversation into one [Turn] per user row, with tool cards
/// in order and the final answer split from its reasoning.
class _HistoryTurnBuilder {
  final List<Turn> turns = <Turn>[];
  String? _turnId;
  String _userMessage = '';
  List<TurnPart> _parts = <TurnPart>[];
  String _reasoning = '';
  bool _hasTurn = false;

  bool get hasTurn => _hasTurn;

  void startTurn(String id, String user) {
    flush();
    _turnId = id;
    _userMessage = user;
    _hasTurn = true;
  }

  void flush() {
    if (!_hasTurn) return;
    final keep = _userMessage.isNotEmpty || _parts.isNotEmpty;
    if (keep) {
      turns.add(
        Turn(
          id: _turnId ?? 'history-turn',
          userMessage: _userMessage,
          parts: List<TurnPart>.of(_parts),
          reasoning: _reasoning,
          status: TurnStatus.complete,
        ),
      );
    }
    _hasTurn = false;
    _parts = <TurnPart>[];
    _reasoning = '';
  }

  void addCalls(ChatMessage message, List<ToolCall> calls) {
    final startedAt =
        message.createdAt ?? DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);
    for (var i = 0; i < calls.length; i++) {
      final call = calls[i];
      final key = call.id.isNotEmpty ? call.id : '$i';
      _parts.add(
        ToolPart(
          id: 'history-${message.id}-tool-$key',
          toolName: call.name,
          toolCallId: call.id,
          startedAt: startedAt,
          arguments: call.arguments,
        ),
      );
    }
  }

  void resolve(ChatMessage message) {
    _resolveHistoryToolResult(message, _parts);
  }

  void addText(ChatMessage message) {
    final split = ThinkText.split(message.content);
    if (split.reasoning.isNotEmpty) {
      _reasoning = _reasoning.isEmpty ? split.reasoning : '$_reasoning\n${split.reasoning}';
    }
    if (split.answer.trim().isEmpty) return;
    final last = _parts.isEmpty ? null : _parts.last;
    if (last is TextPart) {
      _parts[_parts.length - 1] = last.appended(split.answer);
    } else {
      _parts.add(TextPart(id: 'history-${message.id}', text: split.answer));
    }
  }

  /// Resolve the first matching unresolved [ToolPart] in [parts], in place.
  /// A result without a call id (legacy row) pairs with the next unresolved
  /// card; an id that matches no card, or a legacy result with no card, is
  /// dropped without becoming text.
  static void _resolveHistoryToolResult(ChatMessage message, List<TurnPart> parts) {
    final callId = message.toolCallId;
    final byId = callId != null && callId.isNotEmpty;
    final index = parts.indexWhere(
      (part) =>
          part is ToolPart &&
          !part.resolved &&
          (!byId || part.toolCallId == callId),
    );
    if (index < 0) return;

    final part = parts[index] as ToolPart;
    final content = message.content;
    final failed = content.startsWith(_errorPrefix);
    parts[index] = ToolPart(
      id: part.id,
      toolName: part.toolName,
      toolCallId: part.toolCallId,
      startedAt: part.startedAt,
      durationMs: part.durationMs,
      success: !failed,
      output: failed ? null : content,
      error: failed ? content.substring(_errorPrefix.length) : null,
      arguments: part.arguments,
    );
  }
}
