/// The chat controller: one session, turns built from the SSE stream, and the
/// three interactions that halt the loop.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/think.dart';
import '../api/turn_event.dart';
import 'chat_state.dart';
import 'providers.dart';

/// The chat screen's state, driven by the stream.
final NotifierProvider<ChatController, ChatState> chatProvider =
    NotifierProvider<ChatController, ChatState>(ChatController.new);

/// Consumes `POST /chat/stream` and keeps the turn list.
///
/// A turn is a user message plus the parts the stream builds for the answer:
/// text runs, tool cards, the frozen ask/consent cards and error frames.
class ChatController extends Notifier<ChatState> {
  StreamSubscription<TurnEvent>? _subscription;
  int _sequence = 0;

  /// Splits reasoning out of the text of the turn being streamed. Reset per
  /// turn: its state is the tail of a tag cut across two deltas.
  ThinkSplitter _splitter = ThinkSplitter();

  @override
  ChatState build() {
    ref.onDispose(() {
      _subscription?.cancel();
      _subscription = null;
    });
    return const ChatState();
  }

  CortexApi get _api => ref.read(cortexApiProvider);

  /// Create a session up front, so the turn has an id to continue on.
  Future<void> startNewSession() async {
    if (state.streaming) return;
    try {
      final session = await _api.createSession();
      state = ChatState(sessionId: session.id, sessionState: session.state);
      ref.invalidate(sessionsProvider);
    } catch (e) {
      state = const ChatState().copyWith(error: _describe(e));
    }
  }

  /// Load a session's stored messages and continue it.
  Future<void> openSession(String sessionId) async {
    if (state.streaming) return;
    state = state.copyWith(historyLoading: true, clearError: true);
    try {
      final conversation = await _api.getSession(sessionId);
      state = ChatState.fromConversation(conversation);
    } catch (e) {
      state = state.copyWith(historyLoading: false, error: _describe(e));
    }
  }

  /// Send a message and stream the turn.
  Future<void> send(String message) async {
    final text = message.trim();
    if (text.isEmpty || !state.canSend) return;

    var sessionId = state.sessionId;
    if (sessionId == null) {
      try {
        final session = await _api.createSession();
        sessionId = session.id;
        state = state.copyWith(sessionId: session.id, sessionState: session.state, clearError: true);
        ref.invalidate(sessionsProvider);
      } catch (e) {
        state = state.copyWith(error: _describe(e));
        return;
      }
    }
    _runTurn(sessionId, text);
  }

  /// Tap an ask/consent option: freeze the answer into the card, then send that
  /// exact label as the next message on the same session.
  Future<void> answer(Turn turn, TurnPart part, String label) async {
    final next = switch (part) {
      AskUserPart() => part.answeredWith(label),
      ConsentPart() => part.answeredWith(label),
      _ => null,
    };
    if (next == null) return;
    _replaceTurn(
      turn.id,
      turn.copyWith(parts: _withPart(turn.parts, next), status: TurnStatus.complete),
    );
    await send(label);
  }

  /// Resend the last user message after a failure or a dropped connection.
  Future<void> retryLast() async {
    final message = state.lastUserMessage;
    if (message == null || message.isEmpty || state.streaming) return;
    await send(message);
  }

  /// `POST /sessions/{id}/end`.
  Future<void> endSession() async {
    final sessionId = state.sessionId;
    if (sessionId == null || state.streaming) return;
    try {
      final session = await _api.endSession(sessionId);
      state = state.copyWith(sessionState: session.state);
      ref.invalidate(sessionsProvider);
    } catch (e) {
      state = state.copyWith(error: _describe(e));
    }
  }

  /// `POST /sessions/{id}/resume`, for an idle session.
  Future<void> resumeSession() async {
    final sessionId = state.sessionId;
    if (sessionId == null || state.streaming) return;
    try {
      final session = await _api.resumeSession(sessionId);
      state = state.copyWith(sessionState: session.state);
      ref.invalidate(sessionsProvider);
    } catch (e) {
      state = state.copyWith(error: _describe(e));
    }
  }

  /// Forget the open conversation on screen (the session itself is untouched).
  void clear() {
    _subscription?.cancel();
    _subscription = null;
    state = const ChatState();
  }

  void _runTurn(String sessionId, String message) {
    final turn = Turn(id: 'turn-${_sequence++}', userMessage: message);
    _splitter = ThinkSplitter();
    state = state.copyWith(
      turns: <Turn>[...state.turns, turn],
      clearError: true,
    );

    _subscription?.cancel();
    _subscription = _api.streamChat(sessionId: sessionId, message: message).listen(
      (event) => _onEvent(turn.id, event),
      onError: (Object error) => _onError(turn.id, error),
      onDone: () => _onDone(turn.id),
      cancelOnError: true,
    );
  }

  void _onEvent(String turnId, TurnEvent event) {
    final turn = _turn(turnId);
    if (turn == null) return;

    switch (event) {
      case ThinkingEvent():
        _replaceTurn(turnId, turn.copyWith(thinking: true));

      case TextDeltaEvent(:final delta):
        if (delta.isEmpty) return;
        _replaceTurn(turnId, _absorb(turn, _splitter.feed(delta)));

      case ToolStartEvent(:final toolName, :final toolCallId):
        _replaceTurn(
          turnId,
          turn.copyWith(
            parts: <TurnPart>[
              ...turn.parts,
              ToolPart(
                id: '$turnId-tool-${toolCallId.isEmpty ? turn.parts.length : toolCallId}',
                toolName: toolName,
                toolCallId: toolCallId,
                startedAt: DateTime.now(),
              ),
            ],
            thinking: false,
          ),
        );

      case ToolDoneEvent():
        _replaceTurn(turnId, _resolveTool(turn, event));

      case AskUserEvent(:final question, :final options):
        _replaceTurn(
          turnId,
          turn.copyWith(
            parts: <TurnPart>[
              ...turn.parts,
              AskUserPart(
                id: '$turnId-ask-${turn.parts.length}',
                question: question,
                options: options,
              ),
            ],
            status: TurnStatus.awaitingAnswer,
            thinking: false,
          ),
        );

      case ConsentRequestedEvent():
        _replaceTurn(
          turnId,
          turn.copyWith(
            parts: <TurnPart>[
              ...turn.parts,
              ConsentPart(
                id: '$turnId-consent-${event.toolCallId.isEmpty ? turn.parts.length : event.toolCallId}',
                toolName: event.toolName,
                toolCallId: event.toolCallId,
                question: event.question,
                options: event.options,
              ),
            ],
            status: TurnStatus.awaitingAnswer,
            thinking: false,
          ),
        );

      case TurnDoneEvent():
        _replaceTurn(turnId, _finish(turn, event));

      case TurnErrorEvent(:final error, :final code):
        _replaceTurn(
          turnId,
          turn.copyWith(
            parts: <TurnPart>[
              ...turn.parts,
              ErrorPart(id: '$turnId-error-${turn.parts.length}', message: error, code: code),
            ],
            status: TurnStatus.failed,
            thinking: false,
          ),
        );
        _subscription?.cancel();
    }
  }

  void _onError(String turnId, Object error) {
    final turn = _turn(turnId);
    if (turn == null) return;
    final apiError = error is CortexApiException ? error : null;
    final transport = apiError == null || apiError.statusCode == null;
    _replaceTurn(
      turnId,
      turn.copyWith(
        status: transport ? TurnStatus.disconnected : TurnStatus.failed,
        thinking: false,
        parts: transport
            ? turn.parts
            : <TurnPart>[
                ...turn.parts,
                ErrorPart(
                  id: '$turnId-error-${turn.parts.length}',
                  message: apiError.message,
                  code: apiError.code,
                ),
              ],
        note: transport
            ? 'The connection dropped mid-turn. The turn is kept; reconnect to resend it.'
            : null,
      ),
    );
  }

  void _onDone(String turnId) {
    final turn = _turn(turnId);
    if (turn == null) return;
    if (turn.status == TurnStatus.streaming) {
      _replaceTurn(
        turnId,
        _absorb(turn, _splitter.flush()).copyWith(
          status: TurnStatus.incomplete,
          thinking: false,
          note: 'The stream ended without a done frame. The session is still usable.',
        ),
      );
    }
  }

  /// Apply a `done` frame. A turn that halted on a question stays frozen
  /// awaiting its answer; `done` only closes the stream's bookkeeping.
  Turn _finish(Turn turn, TurnDoneEvent event) {
    final done = DoneInfo(
      finalMessage: event.finalMessage,
      toolCalls: event.toolCalls,
      iterations: event.iterations,
    );
    final absorbed = _absorb(turn, _splitter.flush());
    final split = ThinkText.split(event.finalMessage);
    final hasQuestion = absorbed.parts.any((p) => p is AskUserPart || p is ConsentPart);
    final hasText = absorbed.parts.any((p) => p is TextPart);
    // Non-streaming answers (`stream: false`) arrive only in the done frame.
    final needsText = !hasText && !hasQuestion && split.answer.isNotEmpty;
    return absorbed.copyWith(
      done: done,
      thinking: false,
      // `final_message` is the whole content, so a block in it is the complete
      // reasoning: the stream's may have been cut short by the same frame.
      reasoning: split.reasoning.isEmpty ? null : split.reasoning,
      status: absorbed.awaitingAnswer ? TurnStatus.awaitingAnswer : TurnStatus.complete,
      parts: needsText
          ? <TurnPart>[
              ...absorbed.parts,
              TextPart(id: '${absorbed.id}-done', text: split.answer),
            ]
          : absorbed.parts,
    );
  }

  /// Add one split chunk to the turn: reasoning accumulates beside the text,
  /// the answer appends to the last text run (or starts a new one).
  Turn _absorb(Turn turn, ThinkSplit chunk) {
    if (chunk.isEmpty) return turn;
    final reasoning = chunk.reasoning.isEmpty ? turn.reasoning : '${turn.reasoning}${chunk.reasoning}';
    return turn.copyWith(
      parts: chunk.answer.isEmpty ? turn.parts : _appendAnswer(turn, chunk.answer),
      reasoning: reasoning,
      thinking: false,
    );
  }

  List<TurnPart> _appendAnswer(Turn turn, String delta) {
    final last = turn.parts.isEmpty ? null : turn.parts.last;
    final parts = <TurnPart>[...turn.parts];
    if (last is TextPart) {
      parts[parts.length - 1] = last.appended(delta);
    } else {
      parts.add(TextPart(id: '${turn.id}-text-${parts.length}', text: delta));
    }
    return parts;
  }

  Turn _resolveTool(Turn turn, ToolDoneEvent event) {
    final target = (event.toolCallId.isEmpty ? null : turn.toolByCallId(event.toolCallId)) ??
        turn.lastOpenTool;
    final resolved = (target ??
            ToolPart(
              id: '${turn.id}-tool-${turn.parts.length}',
              toolName: event.toolName,
              toolCallId: event.toolCallId,
              startedAt: DateTime.now(),
            ))
        .resolvedWith(
      success: event.success,
      output: event.output,
      error: event.error,
      executionTimeMs: event.executionTimeMs,
      fallbackDurationMs: DateTime.now().difference(target?.startedAt ?? DateTime.now()).inMilliseconds
          .toDouble(),
    );
    return turn.withPart(resolved).copyWith(thinking: false);
  }

  Turn? _turn(String turnId) {
    for (var i = state.turns.length - 1; i >= 0; i--) {
      if (state.turns[i].id == turnId) return state.turns[i];
    }
    return null;
  }

  void _replaceTurn(String turnId, Turn turn) {
    state = state.copyWith(
      turns: <Turn>[
        for (final existing in state.turns) existing.id == turnId ? turn : existing,
      ],
    );
  }

  static List<TurnPart> _withPart(List<TurnPart> parts, TurnPart part) => <TurnPart>[
        for (final existing in parts) existing.id == part.id ? part : existing,
      ];

  static String _describe(Object error) =>
      error is CortexApiException ? error.message : error.toString();
}
