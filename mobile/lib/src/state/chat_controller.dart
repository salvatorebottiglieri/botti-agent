/// The chat controller: one session, turns built from the SSE stream, the
/// cache-first open, and reconnect-to-resume with reconcile from server truth.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../api/cortex_api.dart';
import '../api/models.dart';
import '../api/think.dart';
import '../api/turn_event.dart';
import '../storage/history_cache.dart';
import '../storage/pairing_store.dart';
import 'chat_state.dart';
import 'providers.dart';

/// The chat screen's state, driven by the stream.
final NotifierProvider<ChatController, ChatState> chatProvider =
    NotifierProvider<ChatController, ChatState>(ChatController.new);

const String _disconnectedNote =
    'The connection dropped mid-turn. The turn is kept; reconnect to continue where it stopped.';
const String _interruptedNote = 'Interrupted — the server no longer holds this turn';
const String _incompleteNote = 'The stream ended without a done frame. The session is still usable.';

/// Consumes `POST /chat/stream` and `GET /chat/stream/resume`, and keeps the
/// turn list plus the device-side history cache.
///
/// A turn is a user message plus the parts the stream builds for the answer:
/// text runs, tool cards, the frozen ask/consent cards and error frames.
class ChatController extends Notifier<ChatState> {
  StreamSubscription<TurnFrame>? _subscription;
  String? _streamingTurnId;
  int _sequence = 0;

  /// Splits reasoning out of the text of the turn being streamed. Reset per
  /// turn: its state is the tail of a tag cut across two deltas.
  ThinkSplitter _splitter = ThinkSplitter();

  Timer? _persistTimer;
  Future<void> _persistQueue = Future<void>.value();
  int _cacheEpoch = 0;
  Session? _openSessionRow;

  final Set<String> _resumedTurnIds = <String>{};
  final Set<String> _resumeEndHandled = <String>{};
  bool _resumeInFlight = false;

  @override
  ChatState build() {
    ref.onDispose(() {
      _subscription?.cancel();
      _subscription = null;
      _persistTimer?.cancel();
      _persistTimer = null;
      _cacheEpoch++;
    });
    return const ChatState();
  }

  CortexApi get _api => ref.read(cortexApiProvider);

  /// Create a session up front, so the turn has an id to continue on.
  Future<void> startNewSession() async {
    if (state.streaming || state.resuming) return;
    try {
      final session = await _api.createSession();
      if (!ref.mounted) return;
      _openSessionRow = session;
      _cancelPersistTimer();
      state = ChatState(sessionId: session.id, sessionState: session.state);
      ref.invalidate(sessionsProvider);
    } catch (e) {
      if (!ref.mounted) return;
      final unauthorized = _isUnauthorized(e);
      state = const ChatState().copyWith(
        error: unauthorized ? null : _describe(e),
        unauthorized: unauthorized,
      );
    }
  }

  /// Render the cached turns first (marked stale), then replace them with
  /// server truth. A cached turn that was cut reconnects once.
  Future<void> openSession(String sessionId) async {
    if (state.streaming || state.resuming) return;
    _cancelSubscription();
    _streamingTurnId = null;
    _cancelPersistTimer();

    final cached = await _loadCacheForPairing();
    final cachedTurns = cached?.turns[sessionId];
    final hasCached = cached != null && cachedTurns != null && cachedTurns.isNotEmpty;

    if (hasCached) {
      final turns = cachedTurns.map((turn) => turn.toTurn()).toList(growable: false);
      final row = _findSession(cached.sessions, sessionId);
      _openSessionRow = row;
      state = ChatState(
        sessionId: sessionId,
        sessionState: row?.state ?? 'active',
        turns: turns,
        stale: true,
        cachedAt: cached.cachedAt,
      );
      final last = state.lastTurn;
      if (last != null &&
          (last.status == TurnStatus.disconnected || last.status == TurnStatus.streaming)) {
        await resumeTurn();
        return;
      }
    } else {
      state = state.copyWith(
        historyLoading: true,
        clearError: true,
        stale: false,
        clearCachedAt: true,
        unauthorized: false,
      );
    }

    try {
      final conversation = await _api.getSession(sessionId);
      if (!ref.mounted) return;
      _openSessionRow = conversation.session;
      state = ChatState.fromConversation(conversation).copyWith(
        clearError: true,
        unauthorized: false,
      );
      await _flushPersist();
    } catch (e) {
      if (!ref.mounted) return;
      final unauthorized = _isUnauthorized(e);
      if (hasCached) {
        // Keep the cached view under the saved banner; a 401 is named, never
        // a reason to wipe saved history.
        state = state.copyWith(
          historyLoading: false,
          clearError: true,
          unauthorized: unauthorized,
        );
      } else {
        state = state.copyWith(
          historyLoading: false,
          error: unauthorized ? null : _describe(e),
          unauthorized: unauthorized,
        );
      }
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
        if (!ref.mounted) return;
        sessionId = session.id;
        _openSessionRow = session;
        state = state.copyWith(
          sessionId: session.id,
          sessionState: session.state,
          clearError: true,
          unauthorized: false,
          stale: false,
          clearCachedAt: true,
        );
        ref.invalidate(sessionsProvider);
      } catch (e) {
        if (!ref.mounted) return;
        final unauthorized = _isUnauthorized(e);
        state = state.copyWith(
          error: unauthorized ? null : _describe(e),
          unauthorized: unauthorized,
        );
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
    unawaited(_flushPersist());
    await send(label);
  }

  /// Resend the last user message after an `incomplete` or `failed` turn (a
  /// genuine new turn). Never wired to the disconnected banner.
  Future<void> retryLast() async {
    final status = state.lastTurn?.status;
    if (status != TurnStatus.incomplete && status != TurnStatus.failed) return;
    final message = state.lastUserMessage;
    if (message == null || message.isEmpty || state.streaming || state.resuming) return;
    await send(message);
  }

  /// Reconnect the cut last turn through the resume route.
  ///
  /// Sets the turn `resuming` until the first replayed frame moves it to
  /// `streaming` or a terminal state. Never calls `streamChat` or
  /// `createSession`; without a server turn id it reconciles from history.
  Future<void> resumeTurn() async {
    final turn = state.lastTurn;
    final sessionId = state.sessionId;
    if (turn == null || sessionId == null) return;
    if (_resumeInFlight) return;
    if (turn.status != TurnStatus.disconnected && turn.status != TurnStatus.streaming) return;
    if (_subscription != null && _streamingTurnId == turn.id) return;

    final serverTurnId = turn.serverTurnId;
    if (serverTurnId == null || serverTurnId.isEmpty) {
      _resumeInFlight = true;
      await _reconcileAfterNoResume(turn.id);
      return;
    }

    _resumeInFlight = true;
    _resumedTurnIds.add(turn.id);
    _resumeEndHandled.remove(turn.id);
    _replaceTurn(
      turn.id,
      turn.copyWith(status: TurnStatus.resuming, thinking: false, clearNote: true),
    );
    _schedulePersist();

    _cancelSubscription();
    _streamingTurnId = turn.id;
    _subscription = _api
        .resumeTurn(
          sessionId: sessionId,
          turnId: serverTurnId,
          after: turn.lastSeq,
        )
        .listen(
          (frame) => _onFrame(turn.id, frame),
          onError: (Object error) => _onError(turn.id, error),
          onDone: () => _onDone(turn.id),
          cancelOnError: true,
        );
  }

  /// `POST /sessions/{id}/end`.
  Future<void> endSession() async {
    final sessionId = state.sessionId;
    if (sessionId == null || state.streaming || state.resuming) return;
    try {
      final session = await _api.endSession(sessionId);
      if (!ref.mounted) return;
      _openSessionRow = session;
      state = state.copyWith(sessionState: session.state);
      ref.invalidate(sessionsProvider);
      unawaited(_flushPersist());
    } catch (e) {
      if (!ref.mounted) return;
      state = state.copyWith(error: _describe(e));
    }
  }

  /// `POST /sessions/{id}/resume`, for an idle session.
  Future<void> resumeSession() async {
    final sessionId = state.sessionId;
    if (sessionId == null || state.streaming || state.resuming) return;
    try {
      final session = await _api.resumeSession(sessionId);
      if (!ref.mounted) return;
      _openSessionRow = session;
      state = state.copyWith(sessionState: session.state);
      ref.invalidate(sessionsProvider);
      unawaited(_flushPersist());
    } catch (e) {
      if (!ref.mounted) return;
      state = state.copyWith(error: _describe(e));
    }
  }

  /// Forget the open conversation on screen (the session itself is untouched).
  void clear() {
    _cancelPersistTimer();
    _cacheEpoch++;
    _cancelSubscription();
    _streamingTurnId = null;
    _resumedTurnIds.clear();
    _resumeEndHandled.clear();
    _resumeInFlight = false;
    _openSessionRow = null;
    state = const ChatState();
  }

  void _runTurn(String sessionId, String message) {
    final turn = Turn(id: _nextTurnId(), userMessage: message);
    _splitter = ThinkSplitter();
    state = state.copyWith(
      turns: <Turn>[...state.turns, turn],
      clearError: true,
      unauthorized: false,
    );

    _cancelSubscription();
    _streamingTurnId = turn.id;
    _subscription = _api.streamChat(sessionId: sessionId, message: message).listen(
      (frame) => _onFrame(turn.id, frame),
      onError: (Object error) => _onError(turn.id, error),
      onDone: () => _onDone(turn.id),
      cancelOnError: true,
    );
    _schedulePersist();
  }

  void _onFrame(String turnId, TurnFrame frame) {
    var turn = _turn(turnId);
    if (turn == null) return;

    final seq = frame.seq;
    if (seq != null && seq > turn.lastSeq) {
      turn = turn.copyWith(lastSeq: seq);
    }
    final event = frame.event;
    if (event is TurnOpenedEvent && event.turnId.isNotEmpty) {
      turn = turn.copyWith(serverTurnId: event.turnId);
    }
    if (turn.status == TurnStatus.resuming &&
        event is! TurnDoneEvent &&
        event is! TurnErrorEvent) {
      turn = turn.copyWith(status: TurnStatus.streaming, thinking: false);
    }
    _replaceTurn(turnId, turn);
    _onEvent(turnId, event);

    final updated = _turn(turnId);
    if (updated == null) return;
    if (updated.status == TurnStatus.streaming || updated.status == TurnStatus.resuming) {
      _schedulePersist();
    } else {
      unawaited(_flushPersist());
    }
  }

  void _onEvent(String turnId, TurnEvent event) {
    final turn = _turn(turnId);
    if (turn == null) return;

    switch (event) {
      case TurnOpenedEvent():
        break;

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
        if (_resumedTurnIds.contains(turnId)) _afterResumeTerminal(turnId);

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
        _cancelSubscription();
        if (_streamingTurnId == turnId) _streamingTurnId = null;
        if (_resumedTurnIds.contains(turnId)) _afterResumeTerminal(turnId);
    }
  }

  void _onError(String turnId, Object error) {
    if (_streamingTurnId == turnId) {
      _streamingTurnId = null;
      _subscription = null;
    }
    final turn = _turn(turnId);
    if (turn == null) return;
    final apiError = error is CortexApiException ? error : null;
    final transport = apiError == null || apiError.statusCode == null;

    if (_resumedTurnIds.contains(turnId)) {
      if (transport) {
        _finishResumeAttempt(turnId);
        _replaceTurn(
          turnId,
          turn.copyWith(
            status: TurnStatus.disconnected,
            thinking: false,
            note: _disconnectedNote,
            parts: turn.parts,
          ),
        );
        unawaited(_flushPersist());
        return;
      }
      if (apiError.isUnauthorized) {
        // A 401 is a pairing problem; saved history is kept, never wiped.
        _finishResumeAttempt(turnId);
        _replaceTurn(
          turnId,
          turn.copyWith(
            status: TurnStatus.disconnected,
            thinking: false,
            note: _disconnectedNote,
            parts: turn.parts,
          ),
        );
        state = state.copyWith(unauthorized: true);
        unawaited(_flushPersist());
        return;
      }
      unawaited(_reconcileAfterNoResume(turnId));
      return;
    }

    final status = transport ? TurnStatus.disconnected : TurnStatus.failed;
    _replaceTurn(
      turnId,
      turn.copyWith(
        status: status,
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
        note: transport ? _disconnectedNote : null,
      ),
    );
    if (apiError != null && apiError.isUnauthorized) {
      state = state.copyWith(unauthorized: true);
    }
    unawaited(_flushPersist());
  }

  void _onDone(String turnId) {
    if (_streamingTurnId == turnId) {
      _streamingTurnId = null;
      _subscription = null;
    }
    final turn = _turn(turnId);
    if (turn == null) return;
    final resumed = _resumedTurnIds.contains(turnId);
    if (turn.status == TurnStatus.streaming || turn.status == TurnStatus.resuming) {
      _replaceTurn(
        turnId,
        _absorb(turn, _splitter.flush()).copyWith(
          status: TurnStatus.incomplete,
          thinking: false,
          note: _incompleteNote,
        ),
      );
    }
    if (resumed) {
      _afterResumeTerminal(turnId);
    } else {
      unawaited(_flushPersist());
    }
  }

  void _afterResumeTerminal(String turnId) {
    if (!_resumedTurnIds.contains(turnId)) return;
    if (!_resumeEndHandled.add(turnId)) return;
    unawaited(_refetchAfterResume(turnId));
  }

  Future<void> _refetchAfterResume(String turnId) async {
    try {
      await _reconcileFromServer(turnId: turnId, markIncomplete: false);
    } finally {
      _resumedTurnIds.remove(turnId);
      _resumeEndHandled.remove(turnId);
      _resumeInFlight = false;
    }
  }

  Future<void> _reconcileAfterNoResume(String turnId) async {
    try {
      await _reconcileFromServer(turnId: turnId, markIncomplete: true);
    } finally {
      _resumedTurnIds.remove(turnId);
      _resumeEndHandled.remove(turnId);
      _resumeInFlight = false;
    }
  }

  void _finishResumeAttempt(String turnId) {
    _resumedTurnIds.remove(turnId);
    _resumeEndHandled.remove(turnId);
    _resumeInFlight = false;
  }

  /// Reload `GET /sessions/{id}` and replace the open turns with server truth,
  /// preserving the local ask/consent cards the server history cannot carry.
  Future<bool> _reconcileFromServer({
    required String turnId,
    required bool markIncomplete,
  }) async {
    final sessionId = state.sessionId;
    if (sessionId == null) return false;
    final localTurns = state.turns;
    try {
      final conversation = await _api.getSession(sessionId);
      if (!ref.mounted) return false;
      _openSessionRow = conversation.session;
      final base = ChatState.fromConversation(conversation);
      final List<Turn> merged;
      if (markIncomplete) {
        merged = _mergeReconciledTurns(
          base.turns,
          localTurns,
          cutTurnId: turnId,
          markIncomplete: true,
        );
      } else if (conversation.messages.isEmpty && localTurns.isNotEmpty) {
        merged = localTurns;
      } else {
        merged = _mergeReconciledTurns(
          base.turns,
          localTurns,
          cutTurnId: turnId,
          markIncomplete: false,
        );
      }
      state = base.copyWith(
        sessionId: base.sessionId == null || base.sessionId!.isEmpty ? sessionId : base.sessionId,
        turns: merged,
        clearError: true,
        unauthorized: false,
      );
      await _flushPersist();
      return true;
    } catch (e) {
      if (!ref.mounted) return false;
      final apiError = e is CortexApiException ? e : null;
      final transport = apiError == null || apiError.statusCode == null;
      final unauthorized = _isUnauthorized(e);
      if (transport) {
        // A transport failure keeps the saved turn and leaves Reconnect
        // instead of reconciling: nothing observed locally is dropped.
        if (markIncomplete) {
          final cut = _turn(turnId);
          if (cut != null) {
            _replaceTurn(
              turnId,
              cut.copyWith(
                status: TurnStatus.disconnected,
                thinking: false,
                note: _disconnectedNote,
              ),
            );
          }
          await _flushPersist();
        }
        return false;
      }
      if (markIncomplete) {
        final cut = _turn(turnId);
        if (cut != null) {
          final kept = cut.parts
              .where((part) => part is AskUserPart || part is ConsentPart)
              .toList(growable: false);
          _replaceTurn(
            turnId,
            cut.copyWith(
              parts: kept,
              status: TurnStatus.incomplete,
              thinking: false,
              note: _interruptedNote,
            ),
          );
        }
        state = state.copyWith(
          unauthorized: unauthorized,
          error: unauthorized ? null : state.error,
        );
        await _flushPersist();
      } else if (unauthorized) {
        state = state.copyWith(unauthorized: true);
      }
      return false;
    }
  }

  /// Server truth turns plus the local ask/consent cards, and on a refused
  /// resume the cut turn marked incomplete with the exact note.
  List<Turn> _mergeReconciledTurns(
    List<Turn> serverTurns,
    List<Turn> localTurns, {
    required String cutTurnId,
    required bool markIncomplete,
  }) {
    final result = List<Turn>.from(serverTurns);

    for (final local in localTurns) {
      final cards = local.parts
          .where((part) => part is AskUserPart || part is ConsentPart)
          .toList(growable: false);
      if (cards.isEmpty) continue;
      var target = -1;
      if (local.userMessage.isNotEmpty) {
        for (var i = result.length - 1; i >= 0; i--) {
          if (result[i].userMessage == local.userMessage) {
            target = i;
            break;
          }
        }
      }
      if (target >= 0 &&
          result[target].parts.isEmpty &&
          target + 1 < result.length &&
          result[target + 1].userMessage.isEmpty) {
        target = target + 1;
      }
      if (target < 0 && result.isNotEmpty) target = result.length - 1;
      if (target < 0) continue;
      final existingIds = result[target].parts.map((part) => part.id).toSet();
      final add = cards.where((part) => !existingIds.contains(part.id)).toList(growable: false);
      if (add.isNotEmpty) {
        result[target] = result[target].copyWith(
          parts: <TurnPart>[...result[target].parts, ...add],
        );
      }
    }

    if (!markIncomplete) return result;

    final cut = _turnIn(localTurns, cutTurnId);
    var markIndex = -1;
    if (cut != null && cut.userMessage.isNotEmpty) {
      for (var i = result.length - 1; i >= 0; i--) {
        if (result[i].userMessage == cut.userMessage) {
          markIndex = i;
          break;
        }
      }
      if (markIndex >= 0 &&
          markIndex + 1 < result.length &&
          result[markIndex + 1].userMessage.isEmpty) {
        markIndex = markIndex + 1;
      }
    }
    if (markIndex < 0 && result.isNotEmpty) markIndex = result.length - 1;
    if (markIndex >= 0) {
      result[markIndex] = result[markIndex].copyWith(
        status: TurnStatus.incomplete,
        thinking: false,
        note: _interruptedNote,
      );
    } else if (cut != null) {
      final kept = cut.parts
          .where((part) => part is AskUserPart || part is ConsentPart)
          .toList(growable: false);
      result.add(
        Turn(
          id: cut.id,
          userMessage: cut.userMessage,
          parts: kept,
          status: TurnStatus.incomplete,
          note: _interruptedNote,
        ),
      );
    }
    return result;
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

  static Turn? _turnIn(List<Turn> turns, String? turnId) {
    if (turnId != null) {
      for (var i = turns.length - 1; i >= 0; i--) {
        if (turns[i].id == turnId) return turns[i];
      }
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

  String _nextTurnId() => 'turn-${DateTime.now().microsecondsSinceEpoch}-${_sequence++}';

  static Session? _findSession(List<Session> sessions, String id) {
    for (final session in sessions) {
      if (session.id == id) return session;
    }
    return null;
  }

  Future<Pairing?> _currentPairing() async {
    final value = ref.read(pairingProvider);
    if (value.hasValue) return value.value;
    try {
      return await ref.read(pairingProvider.future);
    } catch (_) {
      return null;
    }
  }

  Future<CachedHistory?> _loadCacheForPairing() async {
    final pairing = await _currentPairing();
    if (pairing == null) return null;
    try {
      final cached = await ref.read(historyCacheProvider).load();
      if (cached == null || cached.baseUrl != pairing.baseUrl) return null;
      return cached;
    } catch (_) {
      return null;
    }
  }

  void _schedulePersist() {
    _persistTimer?.cancel();
    _persistTimer = Timer(CortexCache.writeDebounce, () {
      _persistTimer = null;
      unawaited(_enqueuePersist());
    });
  }

  void _cancelSubscription() {
    final subscription = _subscription;
    _subscription = null;
    if (subscription != null) unawaited(subscription.cancel());
  }

  void _cancelPersistTimer() {
    _persistTimer?.cancel();
    _persistTimer = null;
  }

  Future<void> _flushPersist() {
    _cancelPersistTimer();
    return _enqueuePersist();
  }

  Future<void> _enqueuePersist() {
    final completer = Completer<void>();
    _persistQueue = _persistQueue.then<void>((_) async {
      try {
        await _persistNow();
      } catch (_) {
        // Best effort: a cache write never breaks the turn.
      } finally {
        if (!completer.isCompleted) completer.complete();
      }
    });
    return completer.future;
  }

  Future<void> _persistNow() async {
    final epoch = _cacheEpoch;
    final pairing = await _currentPairing();
    if (epoch != _cacheEpoch) return;
    if (pairing == null) return;
    final sessionId = state.sessionId;
    if (sessionId == null) return;
    final cache = ref.read(historyCacheProvider);

    CachedHistory? existing;
    try {
      existing = await cache.load();
    } catch (_) {
      existing = null;
    }
    if (epoch != _cacheEpoch) return;
    if (existing != null && existing.baseUrl != pairing.baseUrl) existing = null;

    final now = DateTime.now().toUtc();
    final sessions = <Session>[...?existing?.sessions];
    final row = _sessionRow(sessionId, now);
    final index = sessions.indexWhere((session) => session.id == sessionId);
    if (index >= 0) {
      sessions[index] = row;
    } else {
      sessions.insert(0, row);
    }

    final otherEntries = <MapEntry<String, List<CachedTurn>>>[];
    if (existing != null) {
      for (final entry in existing.turns.entries) {
        if (entry.key != sessionId) otherEntries.add(entry);
      }
    }
    final turns = <String, List<CachedTurn>>{};
    final keep = CortexCache.maxSessions - 1;
    final start = otherEntries.length > keep ? otherEntries.length - keep : 0;
    for (var i = start; i < otherEntries.length; i++) {
      turns[otherEntries[i].key] = otherEntries[i].value;
    }
    final cachedTurns = <CachedTurn>[
      for (final turn in state.turns) CachedTurn.fromTurn(turn),
    ];
    if (cachedTurns.isNotEmpty) turns[sessionId] = cachedTurns;

    final history = CachedHistory(
      version: CortexCache.schemaVersion,
      baseUrl: pairing.baseUrl,
      cachedAt: now,
      sessions: sessions,
      turns: turns,
    );
    if (epoch != _cacheEpoch) return;
    try {
      await cache.save(history);
    } catch (_) {
      // Best effort: storage unavailable leaves no cache, never a crash.
    }
  }

  Session _sessionRow(String sessionId, DateTime now) {
    final existing = _openSessionRow;
    final rowState = state.sessionState ?? existing?.state ?? 'active';
    if (existing != null && existing.id == sessionId) {
      return Session(
        id: sessionId,
        state: rowState,
        createdAt: existing.createdAt,
        lastActivityAt: existing.lastActivityAt ?? now,
        endedAt: existing.endedAt,
        traceEnabled: existing.traceEnabled,
      );
    }
    return Session(id: sessionId, state: rowState, lastActivityAt: now);
  }

  static bool _isUnauthorized(Object error) =>
      error is CortexApiException && error.isUnauthorized;

  static String _describe(Object error) =>
      error is CortexApiException ? error.message : error.toString();
}
