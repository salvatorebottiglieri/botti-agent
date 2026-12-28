/// The voice interaction state: dictation phases, composer edits, read-aloud
/// state and inline notices, over the injected recognizer and speaker seams.
library;

import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../platform/voice.dart';
import 'providers.dart';

/// One programmatic replacement of the composer text.
class ComposerEdit {
  const ComposerEdit({required this.text, required this.revision});

  final String text;
  final int revision;
}

/// Where one dictation session stands.
enum DictationPhase { idle, checking, listening, stopping }

/// The voice state the chat screen watches.
class VoiceState {
  const VoiceState({
    this.dictation = DictationPhase.idle,
    this.composerEdit,
    this.dictationNotice,
    this.speakingTurnId,
    this.readAloudNotice,
  });

  final DictationPhase dictation;
  final ComposerEdit? composerEdit;
  final String? dictationNotice;
  final String? speakingTurnId;
  final String? readAloudNotice;

  bool get listening =>
      dictation == DictationPhase.checking ||
      dictation == DictationPhase.listening ||
      dictation == DictationPhase.stopping;
}

/// The controller owns one dictation session and one read-aloud utterance.
final NotifierProvider<VoiceController, VoiceState> voiceProvider =
    NotifierProvider<VoiceController, VoiceState>(VoiceController.new);

class VoiceController extends Notifier<VoiceState> {
  late VoiceRecognizer _recognizer;
  late Speaker _speaker;

  StreamSubscription<DictationEvent>? _dictationSub;
  StreamSubscription<ReadAloudEvent>? _readAloudSub;
  int _generation = 0;
  int _speakGeneration = 0;
  int _revision = 0;
  String _prefix = '';
  String _transcript = '';
  bool _disposed = false;

  @override
  VoiceState build() {
    _disposed = false;
    _recognizer = ref.read(voiceRecognizerProvider);
    _speaker = ref.read(speakerProvider);
    ref.onDispose(() {
      _disposed = true;
      _generation++;
      _speakGeneration++;
      final dictationSub = _dictationSub;
      _dictationSub = null;
      if (dictationSub != null) {
        try {
          unawaited(dictationSub.cancel());
        } catch (_) {}
      }
      final speakSub = _readAloudSub;
      _readAloudSub = null;
      if (speakSub != null) {
        try {
          unawaited(speakSub.cancel());
        } catch (_) {}
      }
      _ignore(_recognizer.cancel);
      _ignore(_speaker.stop);
    });
    return const VoiceState();
  }

  Future<void> startDictation(String prefix) async {
    if (_disposed) return;
    if (state.listening) return;
    await stopReadAloud();
    if (_disposed || state.listening) return;

    final generation = ++_generation;
    _prefix = prefix;
    _transcript = '';
    _set(
      _copyVoice(
        state,
        dictation: DictationPhase.checking,
        clearDictationNotice: true,
      ),
    );

    _cancelSub(_dictationSub);
    _dictationSub = null;
    try {
      _dictationSub = _recognizer.events.listen(
        (event) => _onDictationEvent(generation, event),
        onError: (Object error, StackTrace stackTrace) {
          _onDictationEvent(
            generation,
            const DictationFailed(
              VoiceFailure(VoiceFailureReason.recognizerError),
            ),
          );
        },
      );
    } catch (_) {
      _failDictationStart(generation, VoiceFailureReason.recognizerError);
      return;
    }

    VoiceFailureReason? failure;
    for (final language in voiceLanguageOrder(_deviceLocaleTag())) {
      if (_disposed || generation != _generation) return;
      DictationStartResult result;
      try {
        result = await _recognizer.start(language);
      } catch (_) {
        failure = VoiceFailureReason.recognizerError;
        break;
      }
      if (_disposed || generation != _generation) return;
      if (result.started) {
        _set(_copyVoice(state, dictation: DictationPhase.listening));
        return;
      }
      final reason =
          result.failure?.reason ?? VoiceFailureReason.recognizerError;
      failure = reason;
      if (reason != VoiceFailureReason.localeUnsupported) break;
    }
    if (_disposed || generation != _generation) return;
    _failDictationStart(
      generation,
      failure ?? VoiceFailureReason.localeUnsupported,
    );
  }

  Future<void> stopDictation() async {
    if (_disposed) return;
    if (!state.listening) return;
    final phase = state.dictation;
    if (phase == DictationPhase.checking) {
      await cancelDictation();
      return;
    }
    if (phase == DictationPhase.stopping) return;
    _set(_copyVoice(state, dictation: DictationPhase.stopping));
    try {
      await _recognizer.stop();
    } catch (_) {
      if (_disposed || !state.listening) return;
      _endDictation();
    }
  }

  Future<void> cancelDictation({bool keepEditedField = false}) async {
    if (_disposed) return;
    if (!state.listening) return;
    _generation++;
    _cancelSub(_dictationSub);
    _dictationSub = null;
    _ignore(_recognizer.cancel);
    _transcript = '';
    if (_disposed) return;
    if (!keepEditedField) {
      _emitComposerEdit(_prefix);
    }
    _set(
      _copyVoice(
        state,
        dictation: DictationPhase.idle,
        clearDictationNotice: true,
      ),
    );
  }

  Future<void> toggleReadAloud({
    required String turnId,
    required String answerText,
  }) async {
    if (_disposed) return;
    if (state.speakingTurnId == turnId) {
      await stopReadAloud();
      return;
    }
    try {
      await stopReadAloud();
      if (_disposed) return;
      if (state.listening) {
        await cancelDictation(keepEditedField: true);
        if (_disposed) return;
      }
      _set(
        _copyVoice(
          state,
          clearReadAloudNotice: true,
          clearSpeakingTurnId: true,
        ),
      );
      final generation = ++_speakGeneration;
      _cancelSub(_readAloudSub);
      _readAloudSub = null;
      try {
        _readAloudSub = _speaker.events.listen(
          (event) => _onReadAloudEvent(generation, event),
          onError: (Object error, StackTrace stackTrace) {
            _onReadAloudEvent(
              generation,
              const ReadAloudFailed(
                VoiceFailure(VoiceFailureReason.engineInitFailed),
              ),
            );
          },
        );
      } catch (_) {
        _finishReadAloudFailure(
          generation,
          VoiceFailureReason.engineInitFailed,
        );
        return;
      }
      VoiceFailureReason? failure;
      for (final language in voiceLanguageOrder(_deviceLocaleTag())) {
        if (_disposed || generation != _speakGeneration) return;
        ReadAloudStartResult result;
        try {
          result = await _speaker.speak(answerText, language);
        } catch (_) {
          failure = VoiceFailureReason.engineInitFailed;
          break;
        }
        if (_disposed || generation != _speakGeneration) return;
        if (result.started) {
          _set(
            _copyVoice(
              state,
              speakingTurnId: turnId,
              clearReadAloudNotice: true,
            ),
          );
          return;
        }
        final reason =
            result.failure?.reason ?? VoiceFailureReason.engineInitFailed;
        failure = reason;
        if (reason != VoiceFailureReason.localeUnsupported) break;
      }
      if (_disposed || generation != _speakGeneration) return;
      _finishReadAloudFailure(
        generation,
        failure ?? VoiceFailureReason.localeUnsupported,
      );
    } catch (_) {
      if (_disposed) return;
      _speakGeneration++;
      _cancelSub(_readAloudSub);
      _readAloudSub = null;
      _set(
        _copyVoice(
          state,
          clearSpeakingTurnId: true,
          readAloudNotice:
              voiceFailureMessage(VoiceFailureReason.engineInitFailed),
        ),
      );
    }
  }

  Future<void> stopReadAloud() async {
    if (_disposed) return;
    if (state.speakingTurnId == null) return;
    _speakGeneration++;
    _cancelSub(_readAloudSub);
    _readAloudSub = null;
    _set(_copyVoice(state, clearSpeakingTurnId: true));
    _ignore(_speaker.stop);
  }

  void _finishReadAloudFailure(int generation, VoiceFailureReason reason) {
    if (_disposed || generation != _speakGeneration) return;
    _speakGeneration++;
    _cancelSub(_readAloudSub);
    _readAloudSub = null;
    _set(
      _copyVoice(
        state,
        clearSpeakingTurnId: true,
        readAloudNotice: voiceFailureMessage(reason),
      ),
    );
  }

  void _onReadAloudEvent(int generation, ReadAloudEvent event) {
    if (_disposed || generation != _speakGeneration) return;
    if (state.speakingTurnId == null) return;
    switch (event) {
      case ReadAloudDone():
        _speakGeneration++;
        _cancelSub(_readAloudSub);
        _readAloudSub = null;
        _set(_copyVoice(state, clearSpeakingTurnId: true));
      case ReadAloudFailed(:final failure):
        _speakGeneration++;
        _cancelSub(_readAloudSub);
        _readAloudSub = null;
        _set(
          _copyVoice(
            state,
            clearSpeakingTurnId: true,
            readAloudNotice: voiceFailureMessage(failure.reason),
          ),
        );
    }
  }

  void _failDictationStart(int generation, VoiceFailureReason reason) {
    if (_disposed || generation != _generation) return;
    _cancelSub(_dictationSub);
    _dictationSub = null;
    _ignore(_recognizer.cancel);
    _transcript = '';
    _emitComposerEdit(_prefix);
    if (_disposed || generation != _generation) return;
    _set(
      _copyVoice(
        state,
        dictation: DictationPhase.idle,
        dictationNotice: voiceFailureMessage(reason),
      ),
    );
  }

  void _onDictationEvent(int generation, DictationEvent event) {
    if (_disposed || generation != _generation) return;
    if (!state.listening) return;
    switch (event) {
      case DictationPartial(:final text):
        if (state.dictation != DictationPhase.listening) return;
        _transcript = text;
        _emitComposerEdit(composeDictationText(_prefix, _transcript));
      case DictationFinal(:final text):
        _transcript = text;
        _emitComposerEdit(composeDictationText(_prefix, _transcript));
      case DictationDone():
        _endDictation();
      case DictationFailed(:final failure):
        _endDictationWithFailure(failure.reason);
    }
  }

  void _endDictation() {
    _generation++;
    _cancelSub(_dictationSub);
    _dictationSub = null;
    if (_transcript.trim().isEmpty) {
      _transcript = '';
      _emitComposerEdit(_prefix);
    } else {
      final text = composeDictationText(_prefix, _transcript);
      if (state.composerEdit?.text != text) {
        _emitComposerEdit(text);
      }
    }
    _set(_copyVoice(state, dictation: DictationPhase.idle));
  }

  void _endDictationWithFailure(VoiceFailureReason reason) {
    _generation++;
    _cancelSub(_dictationSub);
    _dictationSub = null;
    _transcript = '';
    _emitComposerEdit(_prefix);
    _set(
      _copyVoice(
        state,
        dictation: DictationPhase.idle,
        dictationNotice: voiceFailureMessage(reason),
      ),
    );
  }

  void _set(VoiceState next) {
    if (_disposed) return;
    state = next;
  }

  VoiceState _copyVoice(
    VoiceState current, {
    DictationPhase? dictation,
    ComposerEdit? composerEdit,
    String? dictationNotice,
    bool clearDictationNotice = false,
    String? speakingTurnId,
    bool clearSpeakingTurnId = false,
    String? readAloudNotice,
    bool clearReadAloudNotice = false,
  }) {
    return VoiceState(
      dictation: dictation ?? current.dictation,
      composerEdit: composerEdit ?? current.composerEdit,
      dictationNotice: clearDictationNotice
          ? null
          : (dictationNotice ?? current.dictationNotice),
      speakingTurnId: clearSpeakingTurnId
          ? null
          : (speakingTurnId ?? current.speakingTurnId),
      readAloudNotice: clearReadAloudNotice
          ? null
          : (readAloudNotice ?? current.readAloudNotice),
    );
  }

  void _emitComposerEdit(String text) {
    if (_disposed) return;
    final edit = ComposerEdit(text: text, revision: ++_revision);
    state = _copyVoice(state, composerEdit: edit);
  }

  String? _deviceLocaleTag() {
    try {
      return WidgetsBinding.instance.platformDispatcher.locale.toLanguageTag();
    } catch (_) {
      return null;
    }
  }

  void _cancelSub(StreamSubscription<dynamic>? sub) {
    if (sub == null) return;
    try {
      unawaited(sub.cancel());
    } catch (_) {}
  }

  void _ignore(Future<void> Function() action) {
    try {
      final future = action();
      future.then<void>((_) {}, onError: (Object error, StackTrace stackTrace) {});
    } catch (_) {}
  }
}
