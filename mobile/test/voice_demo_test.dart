/// The demo of mobile voice input and read-aloud (#269), driven from the
/// Android side only: the real app, the real `cortex/voice/*` channels
/// mocked at the binary messenger, and no feature imports — so it runs
/// against the pre-feature tree and goes red on its assertions.
///
/// Each test names the acceptance criterion it shows so the demo script
/// (`tests/app/demo/mobile-voice.py`) can match them in the output.
library;

import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(
  baseUrl: 'http://10.0.2.2:8000',
  token: 'ctx_test',
);

const String _recognizerChannel = 'cortex/voice/recognizer';
const String _recognizerEvents = 'cortex/voice/recognizer/events';
const String _speakerChannel = 'cortex/voice/speaker';
const String _speakerEvents = 'cortex/voice/speaker/events';

Locale _parseLocale(String tag) {
  final parts = tag.split(RegExp(r'[-_]'));
  return parts.length > 1 ? Locale(parts[0], parts[1]) : Locale(parts[0]);
}

/// The Android side of the four voice channels: records every method call and
/// lets the test configure failures per language or by default.
class _VoiceChannels {
  final List<MethodCall> recognizerCalls = <MethodCall>[];
  final List<MethodCall> speakerCalls = <MethodCall>[];
  final Map<String, String> startErrorByLanguage = <String, String>{};
  final Map<String, String> speakErrorByLanguage = <String, String>{};
  String? defaultStartError;
  String? defaultSpeakerError;

  void install() {
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    const MethodChannel recognizer = MethodChannel(_recognizerChannel);
    const MethodChannel recognizerEvents = MethodChannel(_recognizerEvents);
    const MethodChannel speaker = MethodChannel(_speakerChannel);
    const MethodChannel speakerEvents = MethodChannel(_speakerEvents);

    messenger.setMockMethodCallHandler(recognizer, (call) async {
      recognizerCalls.add(call);
      final args = _arguments(call);
      if (call.method == 'start') {
        final language = '${args['language']}';
        final error = startErrorByLanguage[language] ?? defaultStartError;
        if (error != null) {
          throw PlatformException(code: error, message: 'mock');
        }
        return true;
      }
      if (call.method == 'stop' || call.method == 'cancel') return true;
      return null;
    });
    messenger.setMockMethodCallHandler(recognizerEvents, (call) async => null);

    messenger.setMockMethodCallHandler(speaker, (call) async {
      speakerCalls.add(call);
      final args = _arguments(call);
      if (call.method == 'speak') {
        final language = '${args['language']}';
        final error = speakErrorByLanguage[language] ?? defaultSpeakerError;
        if (error != null) {
          throw PlatformException(code: error, message: 'mock');
        }
        return true;
      }
      if (call.method == 'stop') return true;
      return null;
    });
    messenger.setMockMethodCallHandler(speakerEvents, (call) async => null);

    addTearDown(() {
      messenger.setMockMethodCallHandler(recognizer, null);
      messenger.setMockMethodCallHandler(recognizerEvents, null);
      messenger.setMockMethodCallHandler(speaker, null);
      messenger.setMockMethodCallHandler(speakerEvents, null);
    });
  }

  static Map<String, Object?> _arguments(MethodCall call) {
    final raw = call.arguments;
    if (raw is Map) {
      return <String, Object?>{
        for (final entry in raw.entries) '${entry.key}': entry.value,
      };
    }
    return <String, Object?>{};
  }

  List<Map<String, Object?>> get startArgs => <Map<String, Object?>>[
        for (final call in recognizerCalls)
          if (call.method == 'start') _arguments(call),
      ];

  List<String> get startLanguages => <String>[
        for (final args in startArgs) '${args['language']}',
      ];

  List<Map<String, Object?>> get speakArgs => <Map<String, Object?>>[
        for (final call in speakerCalls)
          if (call.method == 'speak') _arguments(call),
      ];

  int countMethod(List<MethodCall> calls, String method) =>
      calls.where((call) => call.method == method).length;

  int get speakerStops => countMethod(speakerCalls, 'stop');

  int get recognizerCancels => countMethod(recognizerCalls, 'cancel');

  Future<void> emit(
    WidgetTester tester,
    String channel,
    Map<String, Object?> event,
  ) async {
    await TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .handlePlatformMessage(
      channel,
      const StandardMethodCodec().encodeSuccessEnvelope(event),
      (_) {},
    );
    await pumpFrames(tester, frames: 4);
  }
}

/// The chat screen over the real voice providers and mocked Android channels.
class _VoiceDemo {
  _VoiceDemo(this.tester, this.api, this.channels);

  final WidgetTester tester;
  final FakeCortexApi api;
  final _VoiceChannels channels;

  static Future<_VoiceDemo> pump(
    WidgetTester tester, {
    FakeCortexApi? api,
    _VoiceChannels? channels,
    String locale = 'en-US',
    Size size = const Size(420, 880),
    double textScale = 1.0,
  }) async {
    final fakeApi = api ?? FakeCortexApi();
    final voiceChannels = channels ?? _VoiceChannels();
    voiceChannels.install();
    tester.platformDispatcher.localeTestValue = _parseLocale(locale);
    addTearDown(tester.platformDispatcher.clearLocaleTestValue);
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      ProviderScope(
        key: UniqueKey(),
        overrides: <Override>[
          pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
          cortexApiProvider.overrideWithValue(fakeApi),
        ],
        child: MaterialApp(
          theme: CortexTheme.dark(),
          home: MediaQuery(
            data: MediaQueryData(
              size: size,
              textScaler: TextScaler.linear(textScale),
            ),
            child: const ChatScreen(),
          ),
        ),
      ),
    );
    await pumpFrames(tester, frames: 6);
    return _VoiceDemo(tester, fakeApi, voiceChannels);
  }

  Finder get composerField => find.byType(TextField);

  String get composerText =>
      tester.widget<TextField>(composerField).controller!.text;

  Finder get sendButton => find
      .ancestor(
        of: find.byTooltip('Send message'),
        matching: find.byType(IconButton),
      )
      .first;

  bool get sendEnabled =>
      tester.widget<IconButton>(sendButton).onPressed != null;

  Future<void> setLocale(String tag) async {
    tester.platformDispatcher.localeTestValue = _parseLocale(tag);
    await tester.pump();
  }

  Future<void> enterComposer(String text) async {
    await tester.enterText(composerField, text);
    await tester.pump();
  }

  Future<void> tapMic() async {
    await tester.tap(find.byTooltip('Voice input'));
    await pumpFrames(tester);
  }

  Future<void> tapStopDictation() async {
    await tester.tap(find.byTooltip('Stop dictation'));
    await pumpFrames(tester);
  }

  Future<void> tapReadAloud({int index = 0}) async {
    await tester.tap(find.byTooltip('Read aloud').at(index));
    await pumpFrames(tester);
  }

  Future<void> tapStopReading() async {
    await tester.tap(find.byTooltip('Stop reading aloud'));
    await pumpFrames(tester);
  }

  Future<void> send(String text) async {
    await enterComposer(text);
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 4);
  }

  Future<void> emitDictation(Map<String, Object?> event) async {
    await channels.emit(tester, _recognizerEvents, event);
  }

  Future<void> emitReadAloud(Map<String, Object?> event) async {
    await channels.emit(tester, _speakerEvents, event);
  }

  Future<void> emitChat(TurnEvent event) async {
    api.emit(event);
    await pumpFrames(tester, frames: 4);
  }

  Future<void> completeTurn(String question, String answer) async {
    await send(question);
    if (answer.isNotEmpty) {
      await emitChat(TextDeltaEvent(answer));
    }
    await emitChat(
      TurnDoneEvent(
        finalMessage: answer,
        toolCalls: const <String>[],
        iterations: 1,
      ),
    );
  }
}

void main() {
  setUpAll(serveTestAssets);

  testWidgets(
    'AC-1 — dictation flows partial and final text into the composer and '
    'only Send sends once',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);
      await demo.enterComposer('Draft');

      await demo.tapMic();
      expect(
        demo.channels.startArgs,
        hasLength(1),
        reason: 'tapping the mic calls recognizer start once',
      );
      expect(
        demo.channels.startArgs.single['language'],
        'en',
        reason: 'the en-US device locale asks for English',
      );
      expect(find.byTooltip('Stop dictation'), findsOneWidget);

      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'hello'},
      );
      expect(demo.composerText, 'Draft hello');

      await demo.emitDictation(
        const <String, Object?>{'type': 'final', 'text': 'hello world'},
      );
      expect(demo.composerText, 'Draft hello world');

      await demo.emitDictation(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(find.byTooltip('Stop dictation'), findsNothing);
      expect(demo.api.sentMessages, isEmpty);

      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 4);
      expect(demo.api.sentMessages, <String>['Draft hello world']);
      expect(demo.composerText, isEmpty);
      await demo.api.endStream();
      await pumpFrames(tester);
    },
  );

  testWidgets(
    'AC-2 — manual edit cancels dictation, failure restores the draft, '
    'streaming keeps Send gated',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);

      // (a) A manual edit cancels dictation and late events cannot overwrite it.
      await demo.enterComposer('Draft');
      await demo.tapMic();
      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'hi'},
      );
      expect(demo.composerText, 'Draft hi');
      expect(demo.channels.recognizerCancels, 0);

      await tester.enterText(find.byType(TextField), 'Manual edit');
      await pumpFrames(tester);
      expect(
        demo.channels.recognizerCancels,
        1,
        reason: 'a manual edit cancels the active dictation',
      );
      expect(demo.composerText, 'Manual edit');

      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'ignored'},
      );
      expect(demo.composerText, 'Manual edit');

      // (b) A failed dictation restores the prefix and shows the notice.
      await demo.enterComposer('Draft again');
      await demo.tapMic();
      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'x'},
      );
      expect(demo.composerText, 'Draft again x');
      await demo.emitDictation(
        const <String, Object?>{'type': 'failed', 'reason': 'noMatch'},
      );
      expect(demo.composerText, 'Draft again');
      expect(find.textContaining('No speech was recognized'), findsOneWidget);
      expect(find.byTooltip('Voice input'), findsOneWidget);

      // (c) Dictation while streaming works, but Send stays gated until the
      // turn stream ends.
      await demo.send('start');
      expect(demo.api.sentMessages, <String>['start']);
      expect(demo.api.streaming, isTrue);

      await demo.tapMic();
      expect(find.byTooltip('Stop dictation'), findsOneWidget);
      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'next'},
      );
      expect(demo.composerText, 'next');
      expect(
        tester.widget<IconButton>(demo.sendButton).onPressed,
        isNull,
        reason: 'Send is gated while the turn is streaming',
      );

      await demo.emitDictation(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(demo.composerText, 'next');
      expect(
        tester.widget<IconButton>(demo.sendButton).onPressed,
        isNull,
        reason: 'ending dictation does not end the streaming turn',
      );

      await demo.api.endStream();
      await pumpFrames(tester);
      expect(
        tester.widget<IconButton>(demo.sendButton).onPressed,
        isNotNull,
        reason: 'Send re-enables once the turn stream ends',
      );
    },
  );

  testWidgets(
    'AC-3 — denied permission, missing recognizer and unsupported locale '
    'show notices and leave the composer usable',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);
      await demo.enterComposer('Draft');

      demo.channels.defaultStartError = 'permissionDenied';
      await demo.tapMic();
      expect(
        find.textContaining('Microphone permission'),
        findsOneWidget,
        reason: 'denied permission shows the microphone notice',
      );
      expect(demo.composerText, 'Draft');
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await demo.enterComposer('still works');
      expect(demo.sendEnabled, isTrue);
      expect(demo.composerText, 'still works');

      demo.channels.defaultStartError = 'noRecognizer';
      await demo.tapMic();
      expect(
        find.textContaining('speech recognizer'),
        findsOneWidget,
        reason: 'missing recognizer shows the recognizer notice',
      );
      expect(demo.composerText, 'still works');
      expect(find.byTooltip('Voice input'), findsOneWidget);

      demo.channels.defaultStartError = 'localeUnsupported';
      await demo.tapMic();
      expect(
        find.textContaining('not supported for this language'),
        findsOneWidget,
        reason: 'unsupported locale shows the locale notice',
      );
      expect(demo.composerText, 'still works');
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(demo.sendEnabled, isTrue);
    },
  );

  testWidgets(
    'AC-4 — the device locale picks Italian or English and falls back '
    'English then Italian',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester, locale: 'it-IT');

      await demo.tapMic();
      expect(demo.channels.startLanguages, <String>['it']);
      expect(find.byTooltip('Stop dictation'), findsOneWidget);
      await demo.tapStopDictation();
      await demo.emitDictation(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await demo.setLocale('en-GB');
      await demo.tapMic();
      expect(demo.channels.startLanguages, <String>['it', 'en']);
      await demo.tapStopDictation();
      await demo.emitDictation(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await demo.setLocale('fr-FR');
      demo.channels.startErrorByLanguage['en'] = 'localeUnsupported';
      await demo.tapMic();
      expect(demo.channels.startLanguages, <String>['it', 'en', 'en', 'it']);
      expect(find.byTooltip('Stop dictation'), findsOneWidget);
      await demo.tapStopDictation();
      await demo.emitDictation(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Voice input'), findsOneWidget);

      demo.channels.startErrorByLanguage['en'] = 'localeUnsupported';
      demo.channels.startErrorByLanguage['it'] = 'localeUnsupported';
      await demo.tapMic();
      expect(
        demo.channels.startLanguages,
        <String>['it', 'en', 'en', 'it', 'en', 'it'],
      );
      expect(find.textContaining('not supported for this language'), findsOneWidget);
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(find.byTooltip('Stop dictation'), findsNothing);
    },
  );

  testWidgets(
    'AC-5 — read aloud appears only on complete turns with answer text and '
    'never plays on its own',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);

      await demo.send('question');
      await demo.emitChat(const TextDeltaEvent('answer'));
      expect(
        find.byTooltip('Read aloud'),
        findsNothing,
        reason: 'a streaming turn does not offer read aloud',
      );
      expect(demo.channels.speakArgs, isEmpty);

      await demo.emitChat(
        const TurnDoneEvent(
          finalMessage: 'answer',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(
        demo.channels.speakArgs,
        isEmpty,
        reason: 'a completed turn never starts speaking on its own',
      );

      await demo.send('empty?');
      await demo.emitChat(
        const TurnDoneEvent(
          finalMessage: '',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      // Only the earlier complete turn offers Read aloud; the empty-answer turn adds none.
      expect(
        find.byTooltip('Read aloud'),
        findsOneWidget,
        reason: 'the empty-answer turn adds no Read aloud control',
      );
      expect(demo.channels.speakArgs, isEmpty);
    },
  );

  testWidgets(
    'AC-6 — Read aloud speaks plain text, Stop silences it, one at a time, '
    'and voice modes exclude each other',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);
      const String firstRaw = '**Bold** line\n\n- item';
      await demo.completeTurn('first question', firstRaw);

      await demo.tapReadAloud();
      expect(demo.channels.speakArgs, hasLength(1));
      final firstSpeak = demo.channels.speakArgs.single;
      final spoken = '${firstSpeak['text']}';
      expect(spoken.contains('**'), isFalse, reason: 'strong markers stripped: $spoken');
      expect(spoken.contains('- '), isFalse, reason: 'list markers stripped: $spoken');
      expect(spoken.contains('Bold line'), isTrue, reason: spoken);
      expect(spoken.contains('item'), isTrue, reason: spoken);
      expect(firstSpeak['language'], 'en');
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(find.byTooltip('Read aloud'), findsNothing);

      await demo.emitReadAloud(const <String, Object?>{'type': 'done'});
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsOneWidget);

      await demo.tapReadAloud();
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      final stopsBefore = demo.channels.speakerStops;
      await demo.tapStopReading();
      expect(
        demo.channels.speakerStops,
        stopsBefore + 1,
        reason: 'tapping Stop calls speaker.stop',
      );
      expect(find.byTooltip('Read aloud'), findsOneWidget);

      await demo.completeTurn('second question', 'Second answer.');
      expect(find.byTooltip('Read aloud'), findsNWidgets(2));

      await demo.tapReadAloud(index: 0);
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(demo.channels.speakArgs.last['text'], contains('Bold line'));

      final callsBeforeSwitch = demo.channels.speakerCalls.length;
      await demo.tapReadAloud();
      final added = demo.channels.speakerCalls.sublist(callsBeforeSwitch);
      final stopIndex = added.indexWhere((call) => call.method == 'stop');
      final speakIndex = added.indexWhere((call) => call.method == 'speak');
      expect(stopIndex, isNot(-1), reason: 'switching turns stops the first utterance');
      expect(speakIndex, isNot(-1), reason: 'the second turn is spoken');
      expect(stopIndex < speakIndex, isTrue, reason: 'stop precedes the second speak');
      expect(added.where((call) => call.method == 'stop'), hasLength(1));
      expect(added.where((call) => call.method == 'speak'), hasLength(1));
      expect(demo.channels.speakArgs.last['text'], contains('Second answer'));
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);

      final stopsBeforeMic = demo.channels.speakerStops;
      final startsBeforeMic = demo.channels.startLanguages.length;
      await demo.tapMic();
      expect(
        demo.channels.speakerStops,
        stopsBeforeMic + 1,
        reason: 'starting dictation stops read aloud',
      );
      expect(demo.channels.startLanguages.length, startsBeforeMic + 1);
      expect(demo.channels.startLanguages.last, 'en');
      expect(find.byTooltip('Stop dictation'), findsOneWidget);

      await demo.emitDictation(
        const <String, Object?>{'type': 'partial', 'text': 'dictated words'},
      );
      expect(demo.composerText, 'dictated words');
      expect(find.byTooltip('Read aloud'), findsNWidgets(2));

      final cancelsBeforeReading = demo.channels.recognizerCancels;
      final speaksBeforeReading = demo.channels.speakArgs.length;
      await demo.tapReadAloud(index: 0);
      expect(
        demo.channels.recognizerCancels,
        cancelsBeforeReading + 1,
        reason: 'starting read aloud cancels dictation',
      );
      expect(demo.channels.speakArgs.length, speaksBeforeReading + 1);
      expect(demo.channels.speakArgs.last['text'], contains('Bold line'));
      expect(
        demo.composerText,
        'dictated words',
        reason: 'cancelling dictation keeps the dictated text',
      );
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);

      final stopsBeforeSend = demo.channels.speakerStops;
      await demo.send('new message');
      expect(
        demo.channels.speakerStops,
        stopsBeforeSend + 1,
        reason: 'sending a new turn stops read aloud',
      );
      expect(demo.api.sentMessages, contains('new message'));
      await demo.api.endStream();
      await pumpFrames(tester);
    },
  );

  testWidgets(
    'AC-7 — missing TTS engine or unsupported language shows a notice and '
    'never speaks',
    (tester) async {
      final demo = await _VoiceDemo.pump(tester);
      await demo.completeTurn('question', 'Read me.');

      demo.channels.defaultSpeakerError = 'noEngine';
      await demo.tapReadAloud();
      expect(
        find.textContaining('text-to-speech'),
        findsOneWidget,
        reason: 'a missing engine shows the TTS notice',
      );
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsOneWidget);

      await demo.enterComposer('still typing');
      expect(demo.sendEnabled, isTrue);
      expect(demo.composerText, 'still typing');

      await demo.setLocale('it-IT');
      demo.channels.defaultSpeakerError = null;
      demo.channels.speakErrorByLanguage['it'] = 'localeUnsupported';
      final speaksBefore = demo.channels.speakArgs.length;
      await demo.tapReadAloud();
      expect(
        find.textContaining('not supported for this language'),
        findsOneWidget,
        reason: 'an unsupported TTS language shows the locale notice',
      );
      expect(demo.channels.speakArgs.length, speaksBefore + 1);
      expect(
        demo.channels.speakArgs.last['language'],
        'it',
        reason: 'only Italian is attempted for an Italian device locale',
      );
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
    },
  );

  testWidgets(
    'AC-8 — voice controls are 48 dp, labelled and fit at 320 dp text scale 2.0',
    (tester) async {
      final semantics = tester.ensureSemantics();
      final demo = await _VoiceDemo.pump(
        tester,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      await demo.completeTurn(
        'a question long enough to wrap on a small screen at this scale',
        'An answer that is long enough to wrap too.',
      );

      final controls = <String, Finder>{
        'Voice input': find.byTooltip('Voice input'),
        'Read aloud': find.byTooltip('Read aloud'),
      };
      for (final entry in controls.entries) {
        expect(entry.value, findsOneWidget, reason: entry.key);
        final size = tester.getSize(entry.value);
        expect(
          size.width,
          greaterThanOrEqualTo(48),
          reason: '${entry.key} width is ${size.width}',
        );
        expect(
          size.height,
          greaterThanOrEqualTo(48),
          reason: '${entry.key} height is ${size.height}',
        );
        expect(
          find.bySemanticsLabel(entry.key),
          findsWidgets,
          reason: '${entry.key} has a semantics label',
        );
      }
      expect(tester.takeException(), isNull);
      semantics.dispose();
    },
  );
}
