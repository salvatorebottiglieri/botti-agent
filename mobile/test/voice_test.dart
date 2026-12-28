/// Voice input and read-aloud: pure helpers, dictation, read-aloud,
/// degradation, and the accessibility of the controls.
library;

import 'dart:async';

import 'package:cortex_mobile/design/components.dart';
import 'package:cortex_mobile/design/theme.dart';
import 'package:cortex_mobile/src/api/models.dart';
import 'package:cortex_mobile/src/api/turn_event.dart';
import 'package:cortex_mobile/src/platform/voice.dart';
import 'package:cortex_mobile/src/state/chat_controller.dart';
import 'package:cortex_mobile/src/state/chat_state.dart';
import 'package:cortex_mobile/src/state/providers.dart';
import 'package:cortex_mobile/src/state/voice_controller.dart';
import 'package:cortex_mobile/src/storage/pairing_store.dart';
import 'package:cortex_mobile/src/ui/chat/chat_screen.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/fakes.dart';

const Pairing _pairing = Pairing(baseUrl: 'http://10.0.2.2:8000', token: 'ctx_test');

Locale _parseLocale(String tag) {
  final parts = tag.split(RegExp(r'[-_]'));
  return parts.length > 1 ? Locale(parts[0], parts[1]) : Locale(parts[0]);
}

/// The chat screen over fakes for the API, recognizer and speaker.
class VoiceHarness {
  VoiceHarness(
    this.tester,
    this.api,
    this.recognizer,
    this.speaker,
    this.container,
  );

  final WidgetTester tester;
  final FakeCortexApi api;
  final FakeVoiceRecognizer recognizer;
  final FakeSpeaker speaker;
  final ProviderContainer container;

  static Future<VoiceHarness> pump(
    WidgetTester tester, {
    FakeCortexApi? api,
    FakeVoiceRecognizer? recognizer,
    FakeSpeaker? speaker,
    String locale = 'en-US',
    Size size = const Size(420, 880),
    double textScale = 1.0,
  }) async {
    final fakeApi = api ?? FakeCortexApi();
    final fakeRecognizer = recognizer ?? FakeVoiceRecognizer();
    final fakeSpeaker = speaker ?? FakeSpeaker();
    final container = ProviderContainer(
      overrides: <Override>[
        pairingStoreProvider.overrideWithValue(MemoryPairingStore(_pairing)),
        cortexApiProvider.overrideWithValue(fakeApi),
        voiceRecognizerProvider.overrideWithValue(fakeRecognizer),
        speakerProvider.overrideWithValue(fakeSpeaker),
      ],
    );
    addTearDown(container.dispose);
    tester.platformDispatcher.localeTestValue = _parseLocale(locale);
    addTearDown(tester.platformDispatcher.clearLocaleTestValue);
    tester.view.physicalSize = size;
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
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
    await pumpFrames(tester);
    return VoiceHarness(tester, fakeApi, fakeRecognizer, fakeSpeaker, container);
  }

  String get composerText =>
      tester.widget<TextField>(find.byType(TextField)).controller!.text;

  VoiceState get voice => container.read(voiceProvider);

  Future<void> enterComposer(String text) async {
    await tester.enterText(find.byType(TextField), text);
    await tester.pump();
  }

  Future<void> send(String text) async {
    await enterComposer(text);
    await tester.tap(find.byTooltip('Send message'));
    await pumpFrames(tester, frames: 3);
  }

  Future<void> tapMic() async {
    await tester.tap(find.byTooltip('Voice input'));
    await pumpFrames(tester);
  }

  Future<void> tapStopDictation() async {
    await tester.tap(find.byTooltip('Stop dictation'));
    await pumpFrames(tester);
  }

  Future<void> emitDictation(DictationEvent event) async {
    recognizer.emit(event);
    await pumpFrames(tester);
  }

  Future<void> emitChat(TurnEvent event) async {
    api.emit(event);
    await pumpFrames(tester);
  }

  Future<void> completeTurn(String question, String answer) async {
    await send(question);
    await emitChat(TextDeltaEvent(answer));
    await emitChat(
      TurnDoneEvent(
        finalMessage: answer,
        toolCalls: const <String>[],
        iterations: 1,
      ),
    );
    await pumpFrames(tester, frames: 3);
  }

  Future<void> tapReadAloud({int index = 0}) async {
    await tester.tap(find.byTooltip('Read aloud').at(index));
    await pumpFrames(tester);
  }

  Future<void> tapStopReading() async {
    await tester.tap(find.byTooltip('Stop reading aloud'));
    await pumpFrames(tester);
  }

  Future<void> clearConversation() async {
    container.read(chatProvider.notifier).clear();
    await pumpFrames(tester);
  }
}

/// A speaker whose `stop` waits on the test's gate.
class _GatedStopSpeaker extends FakeSpeaker {
  Completer<void>? stopGate;

  @override
  Future<void> stop() async {
    stopCount++;
    final gate = stopGate;
    if (gate != null) await gate.future;
  }
}

Finder sendButtonFinder() => find
    .ancestor(
      of: find.byTooltip('Send message'),
      matching: find.byType(IconButton),
    )
    .first;

void main() {
  setUpAll(serveTestAssets);
  group('voice helpers', () {
    test('voiceLanguageOrder follows Italian, English and fallback order', () {
      expect(
        voiceLanguageOrder('it-IT'),
        <VoiceLanguage>[VoiceLanguage.italian],
      );
      expect(
        voiceLanguageOrder('it'),
        <VoiceLanguage>[VoiceLanguage.italian],
      );
      expect(
        voiceLanguageOrder('IT_it'),
        <VoiceLanguage>[VoiceLanguage.italian],
      );
      expect(
        voiceLanguageOrder('en-US'),
        <VoiceLanguage>[VoiceLanguage.english],
      );
      expect(
        voiceLanguageOrder('en'),
        <VoiceLanguage>[VoiceLanguage.english],
      );
      expect(
        voiceLanguageOrder('EN_GB'),
        <VoiceLanguage>[VoiceLanguage.english],
      );
      const fallback = <VoiceLanguage>[
        VoiceLanguage.english,
        VoiceLanguage.italian,
      ];
      expect(voiceLanguageOrder('fr-FR'), fallback);
      expect(voiceLanguageOrder('de'), fallback);
      expect(voiceLanguageOrder(''), fallback);
      expect(voiceLanguageOrder(null), fallback);
    });

    test('composeDictationText keeps the prefix and joins with one space', () {
      expect(composeDictationText('Hello', 'world'), 'Hello world');
      expect(composeDictationText('Hello ', 'world'), 'Hello world');
      expect(composeDictationText('Hello  ', 'world'), 'Hello  world');
      expect(composeDictationText('Hello\n', 'world'), 'Hello\nworld');
      expect(composeDictationText('', 'world'), 'world');
      expect(composeDictationText('Hello', ''), 'Hello');
      expect(composeDictationText('', ''), '');
    });

    test('voiceFailureMessage names every failure reason', () {
      const expected = <VoiceFailureReason, String>{
        VoiceFailureReason.noRecognizer:
            'No speech recognizer is available on this device.',
        VoiceFailureReason.permissionDenied:
            'Microphone permission is needed for voice input.',
        VoiceFailureReason.localeUnsupported:
            'Speech recognition is not supported for this language on this device.',
        VoiceFailureReason.noMatch: 'No speech was recognized. Try again.',
        VoiceFailureReason.recognizerError:
            'Voice input stopped because of a recognition error.',
        VoiceFailureReason.noEngine:
            'No text-to-speech engine is available on this device.',
        VoiceFailureReason.engineInitFailed:
            'Read aloud could not start on this device.',
      };
      for (final entry in expected.entries) {
        expect(voiceFailureMessage(entry.key), entry.value, reason: '${entry.key}');
      }
      expect(
        expected.values.toSet(),
        hasLength(VoiceFailureReason.values.length),
      );
      expect(
        voiceFailureMessage(VoiceFailureReason.permissionDenied),
        'Microphone permission is needed for voice input.',
      );
    });

    test('Turn.answerMarkdown joins text parts and excludes reasoning, tools and errors', () {
      final turn = Turn(
        id: 'turn-1',
        userMessage: 'question',
        reasoning: 'private reasoning',
        parts: <TurnPart>[
          const TextPart(id: 'p1', text: 'First answer.'),
          ToolPart(
            id: 't1',
            toolName: 'file_read',
            toolCallId: 'c1',
            startedAt: DateTime(2026),
            output: 'tool output that must not be read',
          ),
          const TextPart(id: 'p2', text: 'Second answer.'),
          const AskUserPart(
            id: 'a1',
            question: 'Which one?',
            options: <String>['this', 'that'],
          ),
          const ConsentPart(
            id: 'c2',
            toolName: 'shell',
            toolCallId: 'c2',
            question: 'Run it?',
            options: <String>['approve', 'deny'],
          ),
          const ErrorPart(id: 'e1', message: 'an error', code: 'max_iterations'),
        ],
        done: const DoneInfo(
          finalMessage: 'First answer.\nSecond answer.',
          toolCalls: <String>['file_read'],
          iterations: 2,
        ),
      );
      expect(turn.answerMarkdown, 'First answer.\nSecond answer.');

      const empty = Turn(id: 'turn-2', userMessage: 'question');
      expect(empty.answerMarkdown, isEmpty);

      final onlyTool = Turn(
        id: 'turn-3',
        userMessage: 'question',
        parts: <TurnPart>[
          ToolPart(
            id: 't1',
            toolName: 'file_read',
            toolCallId: 'c1',
            startedAt: DateTime(2026),
          ),
        ],
      );
      expect(onlyTool.answerMarkdown, isEmpty);
    });
  });

  group('dictation', () {
    testWidgets(
      'the mic starts dictation and partial text updates the field preserving the prefix',
      (tester) async {
        final h = await VoiceHarness.pump(tester);
        await h.enterComposer('Hello');

        await h.tapMic();
        expect(h.recognizer.startCalls, <VoiceLanguage>[VoiceLanguage.english]);
        expect(find.byTooltip('Stop dictation'), findsOneWidget);

        await h.emitDictation(const DictationPartial('wor'));
        expect(h.composerText, 'Hello wor');
        await h.emitDictation(const DictationPartial('world'));
        expect(h.composerText, 'Hello world');
        expect(h.voice.dictation, DictationPhase.listening);
        expect(h.api.sentMessages, isEmpty);
      },
    );

    testWidgets(
      'a final transcript stays in the field until Send and Send sends once',
      (tester) async {
        final h = await VoiceHarness.pump(tester);
        await h.tapMic();
        await h.emitDictation(const DictationFinal('send this message'));

        expect(h.composerText, 'send this message');
        expect(h.api.sentMessages, isEmpty);
        // Still listening after a final result: only Send sends.
        expect(h.voice.dictation, DictationPhase.listening);
        expect(find.byTooltip('Stop dictation'), findsOneWidget);
        expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);

        await tester.tap(find.byTooltip('Send message'));
        await pumpFrames(tester, frames: 4);

        expect(h.api.sentMessages, <String>['send this message']);
        expect(h.composerText, isEmpty);
        expect(h.recognizer.stopCount, 1);
        expect(find.byTooltip('Voice input'), findsOneWidget);
      },
    );

    testWidgets('tapping Stop keeps the transcript', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.tapMic();
      await h.emitDictation(const DictationPartial('keep this'));
      expect(h.composerText, 'keep this');

      await h.tapStopDictation();
      expect(h.recognizer.stopCount, 1);
      expect(h.composerText, 'keep this');
      expect(h.voice.dictation, DictationPhase.stopping);

      await h.emitDictation(const DictationDone());
      expect(h.composerText, 'keep this');
      expect(h.voice.dictation, DictationPhase.idle);
      expect(find.byTooltip('Voice input'), findsOneWidget);
    });

    testWidgets(
      'stopping dictation finishes on the timeout when the recognizer never emits',
      (tester) async {
        final h = await VoiceHarness.pump(tester);
        await h.enterComposer('Draft');
        await h.tapMic();
        await h.emitDictation(const DictationPartial('half'));
        expect(h.composerText, 'Draft half');

        await h.tapStopDictation();
        expect(h.voice.dictation, DictationPhase.stopping);
        expect(h.composerText, 'Draft half');

        await tester.pump(
          VoiceController.stopTimeout + const Duration(milliseconds: 1),
        );
        await pumpFrames(tester);

        expect(h.voice.dictation, DictationPhase.idle);
        expect(h.composerText, 'Draft half');
        expect(find.byTooltip('Voice input'), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('a manual edit cancels dictation and keeps the edit', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.enterComposer('Hi');
      await h.tapMic();
      await h.emitDictation(const DictationPartial('there'));
      expect(h.composerText, 'Hi there');

      await tester.enterText(find.byType(TextField), 'Hi there, edited');
      await tester.pump();
      await pumpFrames(tester);

      expect(h.composerText, 'Hi there, edited');
      expect(h.recognizer.cancelCount, 1);
      expect(h.voice.dictation, DictationPhase.idle);
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await h.emitDictation(const DictationPartial('stale'));
      await h.emitDictation(const DictationFinal('stale'));
      await h.emitDictation(const DictationDone());
      expect(h.composerText, 'Hi there, edited');
      expect(h.api.sentMessages, isEmpty);
    });

    testWidgets('an empty or failed dictation restores the prefix', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.enterComposer('Draft');

      await h.tapMic();
      await h.emitDictation(const DictationDone());
      expect(h.composerText, 'Draft');
      expect(h.voice.dictation, DictationPhase.idle);
      expect(h.voice.dictationNotice, isNull);

      await h.tapMic();
      await h.emitDictation(const DictationPartial('half'));
      expect(h.composerText, 'Draft half');
      await h.emitDictation(
        const DictationFailed(VoiceFailure(VoiceFailureReason.noMatch)),
      );

      expect(h.composerText, 'Draft');
      expect(h.voice.dictation, DictationPhase.idle);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.noMatch)),
        findsOneWidget,
      );
      expect(find.byTooltip('Voice input'), findsOneWidget);
    });

    testWidgets('no recognizer shows a notice and leaves the composer usable',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      h.recognizer.defaultStartFailure = VoiceFailureReason.noRecognizer;
      await h.enterComposer('Draft');

      await h.tapMic();

      expect(h.recognizer.startCalls, <VoiceLanguage>[VoiceLanguage.english]);
      expect(h.composerText, 'Draft');
      final banner = tester.widget<CortexBanner>(find.byType(CortexBanner).first);
      expect(banner.tone, BannerTone.info);
      expect(banner.message, voiceFailureMessage(VoiceFailureReason.noRecognizer));
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await h.enterComposer('Still usable');
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);
      await tester.tap(find.byTooltip('Send message'));
      await pumpFrames(tester, frames: 4);
      expect(h.api.sentMessages, <String>['Still usable']);
    });

    testWidgets(
      'permission denied shows a notice and leaves the composer usable',
      (tester) async {
        final h = await VoiceHarness.pump(tester);
        h.recognizer.startFailures[VoiceLanguage.english] =
            VoiceFailureReason.permissionDenied;
        await h.enterComposer('Draft');

        await h.tapMic();

        expect(
          find.text('Microphone permission is needed for voice input.'),
          findsOneWidget,
        );
        expect(
          find.text(voiceFailureMessage(VoiceFailureReason.permissionDenied)),
          findsOneWidget,
        );
        expect(h.composerText, 'Draft');
        expect(find.byTooltip('Voice input'), findsOneWidget);

        await h.enterComposer('Draft, still typing');
        expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);
      },
    );

    testWidgets('unsupported locale shows a notice after trying fallbacks',
        (tester) async {
      final h = await VoiceHarness.pump(tester, locale: 'fr-FR');
      h.recognizer.startFailures[VoiceLanguage.english] =
          VoiceFailureReason.localeUnsupported;
      h.recognizer.startFailures[VoiceLanguage.italian] =
          VoiceFailureReason.localeUnsupported;
      await h.enterComposer('Draft');

      await h.tapMic();

      expect(
        h.recognizer.startCalls,
        <VoiceLanguage>[VoiceLanguage.english, VoiceLanguage.italian],
      );
      expect(h.composerText, 'Draft');
      expect(h.voice.dictation, DictationPhase.idle);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.localeUnsupported)),
        findsOneWidget,
      );
      expect(find.byTooltip('Voice input'), findsOneWidget);
    });

    testWidgets('a non-locale start failure stops trying further languages',
        (tester) async {
      final h = await VoiceHarness.pump(tester, locale: 'fr-FR');
      h.recognizer.startFailures[VoiceLanguage.english] =
          VoiceFailureReason.permissionDenied;

      await h.tapMic();

      expect(h.recognizer.startCalls, <VoiceLanguage>[VoiceLanguage.english]);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.permissionDenied)),
        findsOneWidget,
      );
    });

    testWidgets('a thrown recognizer start becomes a notice, never an error',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      h.recognizer.throwOnStart = true;

      await h.tapMic();

      expect(tester.takeException(), isNull);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.recognizerError)),
        findsOneWidget,
      );
      expect(h.voice.dictation, DictationPhase.idle);
    });

    testWidgets(
      'Italian device locale recognizes Italian and English recognizes English',
      (tester) async {
        final h = await VoiceHarness.pump(tester, locale: 'it-IT');
        await h.tapMic();
        expect(h.recognizer.startCalls, <VoiceLanguage>[VoiceLanguage.italian]);
        expect(find.byTooltip('Stop dictation'), findsOneWidget);

        await h.tapStopDictation();
        await h.emitDictation(const DictationDone());
        expect(find.byTooltip('Voice input'), findsOneWidget);

        tester.platformDispatcher.localeTestValue = const Locale('en', 'US');
        await tester.pump();
        await h.tapMic();
        expect(
          h.recognizer.startCalls,
          <VoiceLanguage>[VoiceLanguage.italian, VoiceLanguage.english],
        );
      },
    );

    testWidgets('other device locales fall back English then Italian',
        (tester) async {
      final h = await VoiceHarness.pump(tester, locale: 'fr-FR');
      h.recognizer.startFailures[VoiceLanguage.english] =
          VoiceFailureReason.localeUnsupported;

      await h.tapMic();

      expect(
        h.recognizer.startCalls,
        <VoiceLanguage>[VoiceLanguage.english, VoiceLanguage.italian],
      );
      expect(h.voice.dictation, DictationPhase.listening);
      expect(find.byTooltip('Stop dictation'), findsOneWidget);
    });

    testWidgets('dictation works while streaming and Send stays gated',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.send('first');
      expect(h.api.sentMessages, <String>['first']);
      expect(h.api.streaming, isTrue);

      await h.tapMic();
      await h.emitDictation(const DictationPartial('next question'));

      expect(h.composerText, 'next question');
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNull);
      expect(h.api.sentMessages, <String>['first']);

      await h.emitChat(
        const TurnDoneEvent(
          finalMessage: 'Answer',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      expect(tester.widget<IconButton>(sendButtonFinder()).onPressed, isNotNull);
      expect(h.composerText, 'next question');
    });

    testWidgets('late partial events after cancellation are ignored',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.enterComposer('Hi');
      await h.tapMic();
      await h.emitDictation(const DictationPartial('there'));
      expect(h.composerText, 'Hi there');

      await h.enterComposer('My own edit');
      await pumpFrames(tester);
      expect(h.voice.dictation, DictationPhase.idle);

      await h.emitDictation(const DictationPartial('late partial'));
      await h.emitDictation(const DictationFinal('late final'));
      await h.emitDictation(const DictationDone());
      await h.emitDictation(
        const DictationFailed(VoiceFailure(VoiceFailureReason.recognizerError)),
      );

      expect(h.composerText, 'My own edit');
      expect(h.voice.dictation, DictationPhase.idle);
      expect(h.voice.dictationNotice, isNull);
    });
  });

  group('read aloud', () {
    testWidgets(
      'read aloud appears only on complete turns with answer text including history',
      (tester) async {
        final h = await VoiceHarness.pump(tester);

        // Streaming with text: hidden.
        await h.send('first');
        await h.emitChat(const TextDeltaEvent('Working on the answer'));
        expect(find.byTooltip('Read aloud'), findsNothing);
        expect(find.byTooltip('Stop reading aloud'), findsNothing);

        // Complete with answer text: shown.
        await h.emitChat(
          const TurnDoneEvent(
            finalMessage: 'Working on the answer',
            toolCalls: <String>[],
            iterations: 1,
          ),
        );
        expect(find.byTooltip('Read aloud'), findsOneWidget);
        await h.clearConversation();

        // Failed turn: hidden even with text.
        await h.send('fails');
        await h.emitChat(const TextDeltaEvent('Partial answer'));
        await h.emitChat(const TurnErrorEvent(error: 'boom'));
        expect(find.byTooltip('Read aloud'), findsNothing);
        await h.clearConversation();

        // Incomplete turn: hidden.
        await h.send('incomplete');
        await h.emitChat(const TextDeltaEvent('Half an answer'));
        await h.api.endStream();
        await pumpFrames(tester);
        expect(find.byTooltip('Read aloud'), findsNothing);
        await h.clearConversation();

        // Awaiting an answer: hidden.
        await h.send('question');
        await h.emitChat(const TextDeltaEvent('Let me ask first'));
        await h.emitChat(
          const AskUserEvent(question: 'Which?', options: <String>['a', 'b']),
        );
        expect(find.byTooltip('Read aloud'), findsNothing);
        await h.clearConversation();

        // Complete with no answer text: hidden.
        await h.send('empty');
        await h.emitChat(
          const TurnDoneEvent(
            finalMessage: '',
            toolCalls: <String>[],
            iterations: 1,
          ),
        );
        expect(find.byTooltip('Read aloud'), findsNothing);
        await h.clearConversation();

        // Reopened history turns are complete and offer read aloud.
        h.api.storedMessages = <ChatMessage>[
          const ChatMessage(id: 'm1', role: 'user', content: 'old question'),
          const ChatMessage(
            id: 'm2',
            role: 'assistant',
            content: 'Old **plainer** answer.',
          ),
        ];
        await h.container.read(chatProvider.notifier).openSession('session-1');
        await pumpFrames(tester, frames: 6);
        expect(find.byTooltip('Read aloud'), findsOneWidget);
      },
    );

    testWidgets('read aloud never plays on its own when a turn completes',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('question', 'First answer.');

      expect(h.speaker.speakCalls, isEmpty);
      expect(h.speaker.spokenTexts, isEmpty);
      expect(h.voice.speakingTurnId, isNull);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);

      // Loading history is silent too.
      h.api.storedMessages = <ChatMessage>[
        const ChatMessage(id: 'm1', role: 'user', content: 'old question'),
        const ChatMessage(id: 'm2', role: 'assistant', content: 'Old answer.'),
      ];
      await h.clearConversation();
      await h.container.read(chatProvider.notifier).openSession('session-1');
      await pumpFrames(tester, frames: 6);
      expect(h.speaker.speakCalls, isEmpty);
      expect(h.voice.speakingTurnId, isNull);
    });

    testWidgets('tapping read aloud speaks only the plain answer text',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      const raw = '<think>hidden reasoning that must not be spoken</think>'
          '# Heading\n\n'
          'A **bold** line with `code` and [a link](https://example.com/x).\n\n'
          '- one\n'
          '- two';
      await h.completeTurn('explain', raw);

      await h.tapReadAloud();

      expect(h.speaker.speakCalls, <VoiceLanguage>[VoiceLanguage.english]);
      expect(h.speaker.spokenTexts, hasLength(1));
      final spoken = h.speaker.spokenTexts.single;
      expect(
        spoken,
        'Heading\n\n'
        'A bold line with code and a link.\n\n'
        'one\n'
        'two',
      );
      expect(spoken.contains('hidden reasoning'), isFalse);
      expect(spoken.contains('https://'), isFalse);
      expect(spoken.contains('**'), isFalse);
      expect(spoken.contains('`'), isFalse);
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(h.voice.speakingTurnId, isNotNull);
    });

    testWidgets('Stop silences read aloud and returns the control',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('question', 'Read me.');
      await h.tapReadAloud();
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(h.speaker.stopCount, 0);

      await h.tapStopReading();

      expect(h.speaker.stopCount, 1);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(h.voice.speakingTurnId, isNull);

      // A late completion after Stop does not bring speaking back.
      h.speaker.emitDone();
      await pumpFrames(tester);
      expect(h.voice.speakingTurnId, isNull);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
    });

    testWidgets('only one utterance plays at a time', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('first question', 'First answer.');
      await h.completeTurn('second question', 'Second answer.');
      expect(find.byTooltip('Read aloud'), findsNWidgets(2));

      await h.tapReadAloud(index: 0);
      expect(h.speaker.spokenTexts, <String>['First answer.']);
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(find.byTooltip('Read aloud'), findsOneWidget);

      await h.tapReadAloud();
      expect(h.speaker.stopCount, 1);
      expect(
        h.speaker.spokenTexts,
        <String>['First answer.', 'Second answer.'],
      );
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(h.voice.speakingTurnId, isNotNull);
    });

    testWidgets('a new turn or clear stops read aloud', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('first', 'First answer.');
      await h.tapReadAloud();
      expect(h.speaker.spokenTexts, <String>['First answer.']);

      // A new turn stops the current utterance.
      await h.send('second');
      await pumpFrames(tester, frames: 4);
      expect(h.speaker.stopCount, 1);
      expect(h.voice.speakingTurnId, isNull);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);

      await h.emitChat(const TextDeltaEvent('Second answer.'));
      await h.emitChat(
        const TurnDoneEvent(
          finalMessage: 'Second answer.',
          toolCalls: <String>[],
          iterations: 1,
        ),
      );
      await pumpFrames(tester, frames: 4);
      await h.tapReadAloud(index: 1);
      expect(
        h.speaker.spokenTexts,
        <String>['First answer.', 'Second answer.'],
      );
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);

      // Closing the conversation from the session menu stops it.
      await tester.tap(find.byTooltip('Session actions'));
      await pumpTransition(tester);
      await tester.tap(find.text('Close conversation'));
      await pumpTransition(tester);
      await pumpFrames(tester);

      expect(h.speaker.stopCount, 2);
      expect(h.voice.speakingTurnId, isNull);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsNothing);
    });

    testWidgets('leaving or disposing the chat stops read aloud',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('question', 'Read me.');
      await h.tapReadAloud();
      expect(h.speaker.spokenTexts, <String>['Read me.']);
      expect(h.voice.speakingTurnId, isNotNull);

      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: MaterialApp(
            key: UniqueKey(),
            theme: CortexTheme.dark(),
            home: const Scaffold(body: Center(child: Text('elsewhere'))),
          ),
        ),
      );
      await pumpTransition(tester);
      await pumpFrames(tester);

      expect(h.speaker.stopCount, 1);
      expect(h.voice.speakingTurnId, isNull);
    });

    testWidgets('disposing the chat cancels dictation', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.tapMic();
      await h.emitDictation(const DictationPartial('half'));
      expect(h.voice.dictation, DictationPhase.listening);

      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: h.container,
          child: MaterialApp(
            key: UniqueKey(),
            theme: CortexTheme.dark(),
            home: const Scaffold(body: Center(child: Text('elsewhere'))),
          ),
        ),
      );
      await pumpTransition(tester);
      await pumpFrames(tester);

      expect(h.recognizer.cancelCount, greaterThanOrEqualTo(1));
      expect(h.voice.dictation, DictationPhase.idle);
    });

    testWidgets('missing TTS engine shows a notice and does not speak',
        (tester) async {
      final h = await VoiceHarness.pump(tester);
      h.speaker.defaultSpeakFailure = VoiceFailureReason.noEngine;
      await h.completeTurn('question', 'Read me.');

      await h.tapReadAloud();

      expect(h.speaker.speakCalls, <VoiceLanguage>[VoiceLanguage.english]);
      expect(h.speaker.spokenTexts, isEmpty);
      final banner = tester.widget<CortexBanner>(find.byType(CortexBanner).first);
      expect(banner.tone, BannerTone.info);
      expect(banner.message, voiceFailureMessage(VoiceFailureReason.noEngine));
      expect(find.text(voiceFailureMessage(VoiceFailureReason.noEngine)), findsOneWidget);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(h.voice.speakingTurnId, isNull);
    });

    testWidgets('unsupported TTS language shows a notice and does not speak',
        (tester) async {
      final h = await VoiceHarness.pump(tester, locale: 'fr-FR');
      h.speaker.speakFailures[VoiceLanguage.english] =
          VoiceFailureReason.localeUnsupported;
      h.speaker.speakFailures[VoiceLanguage.italian] =
          VoiceFailureReason.localeUnsupported;
      await h.completeTurn('question', 'Read me.');

      await h.tapReadAloud();

      expect(
        h.speaker.speakCalls,
        <VoiceLanguage>[VoiceLanguage.english, VoiceLanguage.italian],
      );
      expect(h.speaker.spokenTexts, isEmpty);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.localeUnsupported)),
        findsOneWidget,
      );
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
      expect(h.voice.speakingTurnId, isNull);
    });

    testWidgets('a non-locale TTS failure stops trying further languages',
        (tester) async {
      final h = await VoiceHarness.pump(tester, locale: 'fr-FR');
      h.speaker.speakFailures[VoiceLanguage.english] = VoiceFailureReason.noEngine;
      await h.completeTurn('question', 'Read me.');

      await h.tapReadAloud();

      expect(h.speaker.speakCalls, <VoiceLanguage>[VoiceLanguage.english]);
      expect(
        find.text(voiceFailureMessage(VoiceFailureReason.noEngine)),
        findsOneWidget,
      );
    });

    testWidgets(
      'starting dictation waits for read aloud stop before the microphone opens',
      (tester) async {
        final speaker = _GatedStopSpeaker();
        final h = await VoiceHarness.pump(tester, speaker: speaker);
        await h.completeTurn('question', 'Answer text.');
        await h.tapReadAloud();
        expect(h.voice.speakingTurnId, isNotNull);

        final gate = Completer<void>();
        speaker.stopGate = gate;
        await tester.tap(find.byTooltip('Voice input'));
        await pumpFrames(tester);
        expect(h.recognizer.startCalls, isEmpty);
        expect(speaker.stopCount, 1);

        gate.complete();
        await pumpFrames(tester);

        expect(h.recognizer.startCalls, <VoiceLanguage>[VoiceLanguage.english]);
        expect(h.voice.dictation, DictationPhase.listening);
        expect(find.byTooltip('Stop dictation'), findsOneWidget);
      },
    );

    testWidgets('dictation and read aloud stop each other', (tester) async {
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('question', 'Answer text.');
      await h.tapReadAloud();
      expect(h.voice.speakingTurnId, isNotNull);

      // Starting dictation stops read aloud.
      await h.tapMic();
      await pumpFrames(tester);
      expect(h.speaker.stopCount, 1);
      expect(h.voice.speakingTurnId, isNull);
      expect(find.byTooltip('Stop reading aloud'), findsNothing);
      expect(h.voice.dictation, DictationPhase.listening);
      expect(find.byTooltip('Stop dictation'), findsOneWidget);

      // Starting read aloud cancels dictation keeping the dictated text.
      await h.emitDictation(const DictationPartial('spoken words'));
      expect(h.composerText, 'spoken words');

      await h.tapReadAloud();
      expect(h.recognizer.cancelCount, 1);
      expect(h.voice.dictation, DictationPhase.idle);
      expect(find.byTooltip('Stop dictation'), findsNothing);
      expect(find.byTooltip('Voice input'), findsOneWidget);
      expect(h.composerText, 'spoken words');
      expect(
        h.speaker.spokenTexts,
        <String>['Answer text.', 'Answer text.'],
      );
      expect(h.voice.speakingTurnId, isNotNull);
      expect(find.byTooltip('Stop reading aloud'), findsOneWidget);
    });
  });

  group('voice accessibility', () {
    testWidgets('voice controls are at least 48 dp with semantics labels',
        (tester) async {
      final semantics = tester.ensureSemantics();
      final h = await VoiceHarness.pump(tester);
      await h.completeTurn('question', 'Answer text.');

      void checkControl(String label) {
        final finder = find.byTooltip(label);
        expect(finder, findsOneWidget, reason: label);
        final size = tester.getSize(finder);
        expect(size.width, greaterThanOrEqualTo(48), reason: '$label width');
        expect(size.height, greaterThanOrEqualTo(48), reason: '$label height');
        expect(find.bySemanticsLabel(label), findsOneWidget, reason: label);
      }

      checkControl('Voice input');
      checkControl('Read aloud');

      await tester.tap(find.byTooltip('Voice input'));
      await pumpFrames(tester);
      checkControl('Stop dictation');

      await tester.tap(find.byTooltip('Stop dictation'));
      await h.emitDictation(const DictationDone());
      expect(find.byTooltip('Voice input'), findsOneWidget);

      await h.tapReadAloud();
      checkControl('Stop reading aloud');
      await h.tapStopReading();
      checkControl('Read aloud');

      semantics.dispose();
    });

    testWidgets('voice controls fit at 320 dp and text scale 2.0',
        (tester) async {
      final h = await VoiceHarness.pump(
        tester,
        size: const Size(320, 640),
        textScale: 2.0,
      );
      await h.completeTurn(
        'a question long enough to wrap on a small screen at this scale',
        'An answer that is long enough to wrap too.',
      );
      expect(tester.takeException(), isNull);
      expect(find.byTooltip('Read aloud'), findsOneWidget);

      await tester.tap(find.byTooltip('Voice input'));
      await pumpFrames(tester);
      await h.emitDictation(const DictationPartial('some dictated words that wrap'));
      await pumpFrames(tester, frames: 6);
      expect(tester.takeException(), isNull);
      expect(find.byTooltip('Stop dictation'), findsOneWidget);
      expect(find.byTooltip('Read aloud'), findsOneWidget);
    });
  });
}
