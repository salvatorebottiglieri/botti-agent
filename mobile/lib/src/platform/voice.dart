/// Voice input and read-aloud seams, their typed results and events, pure
/// helpers, and the Android method/event channel adapters.
///
/// The interfaces are the contract the controller and widgets depend on; the
/// platform adapters normalise every channel failure into a typed
/// [VoiceFailure] and never throw.
library;

import 'dart:async';

import 'package:flutter/services.dart';

/// One dictation language the app can ask a recognizer for.
enum VoiceLanguage { english, italian }

/// Why voice input or read-aloud did not start (or stopped early).
enum VoiceFailureReason {
  noRecognizer,
  permissionDenied,
  localeUnsupported,
  noMatch,
  recognizerError,
  noEngine,
  engineInitFailed,
}

/// A typed failure from either voice seam.
class VoiceFailure {
  const VoiceFailure(this.reason);

  final VoiceFailureReason reason;
}

/// One event from a dictation session.
sealed class DictationEvent {
  const DictationEvent();
}

final class DictationPartial extends DictationEvent {
  const DictationPartial(this.text);

  final String text;
}

final class DictationFinal extends DictationEvent {
  const DictationFinal(this.text);

  final String text;
}

final class DictationDone extends DictationEvent {
  const DictationDone();
}

final class DictationFailed extends DictationEvent {
  const DictationFailed(this.failure);

  final VoiceFailure failure;
}

/// The outcome of asking a recognizer to start.
class DictationStartResult {
  const DictationStartResult.started() : failure = null;
  const DictationStartResult.failed(this.failure);

  final VoiceFailure? failure;

  bool get started => failure == null;
}

/// Speech recognition, behind an injectable seam.
abstract interface class VoiceRecognizer {
  Future<DictationStartResult> start(VoiceLanguage language);
  Future<void> stop();
  Future<void> cancel();
  Stream<DictationEvent> get events;
  Future<void> dispose();
}

/// One event from a spoken answer.
sealed class ReadAloudEvent {
  const ReadAloudEvent();
}

final class ReadAloudDone extends ReadAloudEvent {
  const ReadAloudDone();
}

final class ReadAloudFailed extends ReadAloudEvent {
  const ReadAloudFailed(this.failure);

  final VoiceFailure failure;
}

/// The outcome of asking the speaker to start reading.
class ReadAloudStartResult {
  const ReadAloudStartResult.started() : failure = null;
  const ReadAloudStartResult.failed(this.failure);

  final VoiceFailure? failure;

  bool get started => failure == null;
}

/// Text-to-speech, behind an injectable seam.
abstract interface class Speaker {
  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language);
  Future<void> stop();
  Stream<ReadAloudEvent> get events;
  Future<void> dispose();
}

/// The languages to try, in order, for a device locale tag.
List<VoiceLanguage> voiceLanguageOrder(String? deviceLocale) {
  if (deviceLocale == null || deviceLocale.isEmpty) {
    return const <VoiceLanguage>[VoiceLanguage.english, VoiceLanguage.italian];
  }
  final primary = deviceLocale.split(RegExp(r'[-_]')).first.toLowerCase();
  switch (primary) {
    case 'it':
      return const <VoiceLanguage>[VoiceLanguage.italian];
    case 'en':
      return const <VoiceLanguage>[VoiceLanguage.english];
    default:
      return const <VoiceLanguage>[VoiceLanguage.english, VoiceLanguage.italian];
  }
}

/// Splice a recognizable transcript after the composer's existing prefix.
String composeDictationText(String prefix, String transcript) {
  if (prefix.isEmpty) return transcript;
  if (transcript.isEmpty) return prefix;
  if (RegExp(r'\s$').hasMatch(prefix)) return '$prefix$transcript';
  return '$prefix $transcript';
}

/// The user-facing English message for a voice failure.
String voiceFailureMessage(VoiceFailureReason reason) {
  return switch (reason) {
    VoiceFailureReason.noRecognizer =>
      'No speech recognizer is available on this device.',
    VoiceFailureReason.permissionDenied =>
      'Microphone permission is needed for voice input.',
    VoiceFailureReason.localeUnsupported =>
      'Speech recognition is not supported for this language on this device.',
    VoiceFailureReason.noMatch => 'No speech was recognized. Try again.',
    VoiceFailureReason.recognizerError =>
      'Voice input stopped because of a recognition error.',
    VoiceFailureReason.noEngine =>
      'No text-to-speech engine is available on this device.',
    VoiceFailureReason.engineInitFailed =>
      'Read aloud could not start on this device.',
  };
}

/// The wire value a language is sent as over the channels.
String _languageCode(VoiceLanguage language) =>
    language == VoiceLanguage.italian ? 'it' : 'en';

/// Map a channel/wire failure code to a typed reason when it is one of ours.
VoiceFailureReason? _reasonFromCode(String? code) {
  for (final reason in VoiceFailureReason.values) {
    if (reason.name == code) return reason;
  }
  return null;
}

DictationEvent? _mapDictationEvent(Object? raw) {
  if (raw is! Map) return null;
  final type = raw['type'];
  switch (type) {
    case 'partial':
      final text = raw['text'];
      return DictationPartial(text is String ? text : '');
    case 'final':
      final text = raw['text'];
      return DictationFinal(text is String ? text : '');
    case 'done':
      return const DictationDone();
    case 'failed':
      final rawReason = raw['reason'];
      final reason = _reasonFromCode(rawReason is String ? rawReason : null) ??
          VoiceFailureReason.recognizerError;
      return DictationFailed(VoiceFailure(reason));
    default:
      return null;
  }
}

ReadAloudEvent? _mapReadAloudEvent(Object? raw) {
  if (raw is! Map) return null;
  final type = raw['type'];
  switch (type) {
    case 'done':
      return const ReadAloudDone();
    case 'failed':
      final rawReason = raw['reason'];
      final reason = _reasonFromCode(rawReason is String ? rawReason : null) ??
          VoiceFailureReason.engineInitFailed;
      return ReadAloudFailed(VoiceFailure(reason));
    default:
      return null;
  }
}

/// The real Android recognizer over `cortex/voice/recognizer`.
class PlatformVoiceRecognizer implements VoiceRecognizer {
  PlatformVoiceRecognizer();

  static const MethodChannel _channel = MethodChannel('cortex/voice/recognizer');
  static const EventChannel _eventChannel =
      EventChannel('cortex/voice/recognizer/events');

  StreamController<DictationEvent>? _eventsController;
  StreamSubscription<dynamic>? _eventsSubscription;

  @override
  Stream<DictationEvent> get events {
    return _eventsController?.stream ?? _openEvents().stream;
  }

  StreamController<DictationEvent> _openEvents() {
    final controller = StreamController<DictationEvent>.broadcast();
    _eventsController = controller;
    try {
      _eventsSubscription = _eventChannel.receiveBroadcastStream().listen(
        (Object? event) {
          final mapped = _mapDictationEvent(event);
          if (mapped != null && !controller.isClosed) controller.add(mapped);
        },
        onError: (Object error, StackTrace stackTrace) {
          if (controller.isClosed) return;
          final reason = error is MissingPluginException
              ? VoiceFailureReason.noRecognizer
              : (_reasonFromCode(error is PlatformException ? error.code : null) ??
                  VoiceFailureReason.recognizerError);
          controller.add(DictationFailed(VoiceFailure(reason)));
        },
      );
    } catch (_) {
      scheduleMicrotask(() {
        if (!controller.isClosed) {
          controller.add(
            const DictationFailed(VoiceFailure(VoiceFailureReason.noRecognizer)),
          );
        }
      });
    }
    return controller;
  }

  @override
  Future<DictationStartResult> start(VoiceLanguage language) async {
    try {
      final started = await _channel.invokeMethod<bool>(
        'start',
        <String, Object?>{'language': _languageCode(language)},
      );
      if (started ?? true) return const DictationStartResult.started();
      return const DictationStartResult.failed(
        VoiceFailure(VoiceFailureReason.recognizerError),
      );
    } on MissingPluginException {
      return const DictationStartResult.failed(
        VoiceFailure(VoiceFailureReason.noRecognizer),
      );
    } on PlatformException catch (error) {
      final reason = _reasonFromCode(error.code) ??
          VoiceFailureReason.recognizerError;
      return DictationStartResult.failed(VoiceFailure(reason));
    } catch (_) {
      return const DictationStartResult.failed(
        VoiceFailure(VoiceFailureReason.recognizerError),
      );
    }
  }

  @override
  Future<void> stop() async {
    try {
      await _channel.invokeMethod<void>('stop');
    } catch (_) {
      // Stopping a missing session is not an error worth surfacing.
    }
  }

  @override
  Future<void> cancel() async {
    try {
      await _channel.invokeMethod<void>('cancel');
    } catch (_) {
      // Cancelling a missing session is not an error worth surfacing.
    }
  }

  @override
  Future<void> dispose() async {
    try {
      await cancel();
    } catch (_) {}
    try {
      await _eventsSubscription?.cancel();
    } catch (_) {}
    _eventsSubscription = null;
    final controller = _eventsController;
    _eventsController = null;
    if (controller != null) {
      try {
        await controller.close();
      } catch (_) {}
    }
  }
}

/// The real Android speaker over `cortex/voice/speaker`.
class PlatformSpeaker implements Speaker {
  PlatformSpeaker();

  static const MethodChannel _channel = MethodChannel('cortex/voice/speaker');
  static const EventChannel _eventChannel =
      EventChannel('cortex/voice/speaker/events');

  StreamController<ReadAloudEvent>? _eventsController;
  StreamSubscription<dynamic>? _eventsSubscription;

  @override
  Stream<ReadAloudEvent> get events {
    return _eventsController?.stream ?? _openEvents().stream;
  }

  StreamController<ReadAloudEvent> _openEvents() {
    final controller = StreamController<ReadAloudEvent>.broadcast();
    _eventsController = controller;
    try {
      _eventsSubscription = _eventChannel.receiveBroadcastStream().listen(
        (Object? event) {
          final mapped = _mapReadAloudEvent(event);
          if (mapped != null && !controller.isClosed) controller.add(mapped);
        },
        onError: (Object error, StackTrace stackTrace) {
          if (controller.isClosed) return;
          final reason = error is MissingPluginException
              ? VoiceFailureReason.noEngine
              : (_reasonFromCode(error is PlatformException ? error.code : null) ??
                  VoiceFailureReason.engineInitFailed);
          controller.add(ReadAloudFailed(VoiceFailure(reason)));
        },
      );
    } catch (_) {
      scheduleMicrotask(() {
        if (!controller.isClosed) {
          controller.add(
            const ReadAloudFailed(VoiceFailure(VoiceFailureReason.noEngine)),
          );
        }
      });
    }
    return controller;
  }

  @override
  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language) async {
    try {
      final started = await _channel.invokeMethod<bool>(
        'speak',
        <String, Object?>{
          'text': text,
          'language': _languageCode(language),
        },
      );
      if (started ?? true) return const ReadAloudStartResult.started();
      return const ReadAloudStartResult.failed(
        VoiceFailure(VoiceFailureReason.engineInitFailed),
      );
    } on MissingPluginException {
      return const ReadAloudStartResult.failed(
        VoiceFailure(VoiceFailureReason.noEngine),
      );
    } on PlatformException catch (error) {
      final reason = _reasonFromCode(error.code) ??
          VoiceFailureReason.engineInitFailed;
      return ReadAloudStartResult.failed(VoiceFailure(reason));
    } catch (_) {
      return const ReadAloudStartResult.failed(
        VoiceFailure(VoiceFailureReason.engineInitFailed),
      );
    }
  }

  @override
  Future<void> stop() async {
    try {
      await _channel.invokeMethod<void>('stop');
    } catch (_) {
      // Stopping a missing engine is not an error worth surfacing.
    }
  }

  @override
  Future<void> dispose() async {
    try {
      await stop();
    } catch (_) {}
    try {
      await _eventsSubscription?.cancel();
    } catch (_) {}
    _eventsSubscription = null;
    final controller = _eventsController;
    _eventsController = null;
    if (controller != null) {
      try {
        await controller.close();
      } catch (_) {}
    }
  }
}
