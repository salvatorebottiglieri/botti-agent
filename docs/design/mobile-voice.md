# Program design — mobile voice

> Not a source of truth: the behaviour is specified by issue #253/#269,
> `docs/specs/mobile-voice.md`, the product review mockup
> (`.scratch/product-review/mobile-voice/index.html`) and ADR-0032. This file owns only the shapes
> for the change and expires when the implementation lands.

Feature: `mobile-voice` · Ticket: #269 (sub-issue of #253) · Branch: `feat-253-mobile-voice`

## Why

The Android client is keyboard-only. This ticket adds two device-only features with no server
change: dictation into the composer (partial/final text in the field, review, explicit Send) and
user-initiated read-aloud of a completed answer with Stop. Both must degrade visibly on devices
without a recognizer, microphone permission, supported locale or TTS engine.

## Shape

- **Two protocol-only seams in `mobile/lib/src/platform/voice.dart`.** `VoiceRecognizer` and
  `Speaker` are Dart interfaces with typed results/events; `PlatformVoiceRecognizer` and
  `PlatformSpeaker` implement them over the Android bridge. Pure helpers live beside them:
  `voiceLanguageOrder`, `composeDictationText` and `voiceFailureMessage`.
- **One controller owns the interaction state.** `VoiceController` (`voiceProvider`, Riverpod
  `Notifier`) owns dictation phase, the prefix/transcript, the composer edit revision, the
  speaking turn id and the inline notices. The widget never talks to the platform directly.
  Composer fields stay in `ChatScreen`'s `TextEditingController`; the controller emits a
  `ComposerEdit` with a monotonic revision so the screen applies partial/final/restore edits
  without clobbering a manual edit.
- **Composer and turn wiring.** `ChatScreen` gains the microphone/stop control, the dictation
  notice, a listener that applies `ComposerEdit` and a manual-edit listener that cancels
  dictation keeping the edit. `TurnView` gains the read-aloud/stop control only for
  `TurnStatus.complete` turns with non-empty `answerMarkdown`; it passes
  `markdownToPlainText(turn.answerMarkdown)` to the controller.
- **Android bridge in `VoiceBridge.kt`.** Registered from `MainActivity` beside the haptics
  channel. It wraps Android `SpeechRecognizer` and `TextToSpeech`, handles `RECORD_AUDIO`
  permission on the first mic tap, maps native failures to typed reasons, and never lets a
  platform exception escape. No Dart package is added; no server route, schema or SSE frame
  changes.
- **Locale.** `voiceLanguageOrder(deviceLocale)` returns the preferred `VoiceLanguage` order:
  Italian device → `[italian]`; English device → `[english]`; anything else → `[english, italian]`.
  The controller tries each in order until `start`/`speak` reports a non-locale failure or
  succeeds; when all are `localeUnsupported`, a notice is shown. UI strings stay English.
- **Dictation.** Start snapshots the composer prefix; partial/final events replace only the
  dictated tail (`composeDictationText`). Stop keeps the transcript; empty/failed restores the
  prefix; manual edit cancels and keeps the edit; Send is the only call to `ChatController.send`.
- **Read-aloud.** User-initiated only; no auto-play; one utterance at a time; Stop is immediate;
  a new turn, clear, leave or dispose stops playback; starting dictation stops speech and
  starting read-aloud cancels dictation keeping the field text.
- **Errors are data.** Every seam call returns a typed start result or failure event; missing
  channel, denied permission, no recognizer, unsupported locale, no engine and recognition/TTS
  errors map to `VoiceFailureReason` and a readable inline notice.

## Call stack

```diff
 ChatScreen.build
   _composer listener
+    _onComposerChanged()
+      VoiceController.cancelDictation(keepEditedField: true)
+        VoiceRecognizer.cancel()
   composer Row
+    mic/stop IconButton
+      VoiceController.startDictation(prefix)
+        voiceLanguageOrder(deviceLocale)
+        VoiceRecognizer.start(language)
+          PlatformVoiceRecognizer.start()
+            MethodChannel('cortex/voice/recognizer').invokeMethod('start', ...)
+              VoiceBridge.requestMicrophonePermissionIfNeeded()
+              SpeechRecognizer.startListening()
+        recognizer.events -> DictationPartial/Final/Failed/Done
+          composeDictationText(prefix, transcript)
+          VoiceState.composerEdit
+      VoiceController.stopDictation()
+        VoiceRecognizer.stop()
+  _send()
+    VoiceController.stopDictation()
+    VoiceController.stopReadAloud()
+    ChatController.send(text)
 TurnView.build
   Turn.answerMarkdown
+  markdownToPlainText(answerMarkdown)
+  read-aloud/stop IconButton (complete turn with answer text)
+    VoiceController.toggleReadAloud(turnId, answerText)
+      cancelDictation(keepEditedField: true) when listening
+      Speaker.speak(answerText, language)
+        PlatformSpeaker.speak()
+          MethodChannel('cortex/voice/speaker').invokeMethod('speak', ...)
+            VoiceBridge TextToSpeech.setLanguage() + speak()
+      speaker.events -> ReadAloudDone/Failed
+    VoiceController.stopReadAloud()
+      Speaker.stop()
```

## File tree

```diff
 docs
+  └── design/mobile-voice.md                    # NEW — this program design
 mobile/lib/src/platform
+  └── voice.dart                                # NEW — seams, typed results/events, helpers, platform adapters
 mobile/lib/src/state
~  ├── providers.dart                            # MODIFIED — voiceRecognizerProvider, speakerProvider
~  ├── chat_state.dart                           # MODIFIED — Turn.answerMarkdown getter
+  └── voice_controller.dart                     # NEW — voiceProvider, VoiceState, VoiceController
 mobile/lib/src/ui/chat
~  ├── markdown.dart                            # MODIFIED — markdownToPlainText()
~  ├── chat_screen.dart                         # MODIFIED — mic control, notices, edit listener, Send stops dictation/read-aloud
~  └── turn_view.dart                           # MODIFIED — read-aloud/stop control on complete turns
 mobile/android/app/src/main
~  ├── AndroidManifest.xml                       # MODIFIED — RECORD_AUDIO + speech/TTS queries
~  └── kotlin/com/cortex/cortex_mobile/MainActivity.kt       # MODIFIED — register VoiceBridge
+  └── kotlin/com/cortex/cortex_mobile/VoiceBridge.kt       # NEW — SpeechRecognizer + TextToSpeech + permission bridge
 mobile/test
~  ├── support/fakes.dart                        # MODIFIED — FakeVoiceRecognizer, FakeSpeaker
+  └── voice_test.dart                           # NEW — helpers, dictation, read-aloud, degradation, accessibility
~  └── markdown_test.dart                        # MODIFIED — plain-text extraction cases
```

## Type signatures

Dart (`mobile/lib/src/platform/voice.dart`):

```dart
enum VoiceLanguage { english, italian }

enum VoiceFailureReason {
  noRecognizer,
  permissionDenied,
  localeUnsupported,
  noMatch,
  recognizerError,
  noEngine,
  engineInitFailed,
}

class VoiceFailure {
  const VoiceFailure(this.reason);
  final VoiceFailureReason reason;
}

sealed class DictationEvent {}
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

class DictationStartResult {
  const DictationStartResult.started() : failure = null;
  const DictationStartResult.failed(this.failure);
  final VoiceFailure? failure;
  bool get started => failure == null;
}

abstract interface class VoiceRecognizer {
  Future<DictationStartResult> start(VoiceLanguage language);
  Future<void> stop();
  Future<void> cancel();
  Stream<DictationEvent> get events;
  Future<void> dispose();
}

sealed class ReadAloudEvent {}
final class ReadAloudDone extends ReadAloudEvent {
  const ReadAloudDone();
}
final class ReadAloudFailed extends ReadAloudEvent {
  const ReadAloudFailed(this.failure);
  final VoiceFailure failure;
}

class ReadAloudStartResult {
  const ReadAloudStartResult.started() : failure = null;
  const ReadAloudStartResult.failed(this.failure);
  final VoiceFailure? failure;
  bool get started => failure == null;
}

abstract interface class Speaker {
  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language);
  Future<void> stop();
  Stream<ReadAloudEvent> get events;
  Future<void> dispose();
}

List<VoiceLanguage> voiceLanguageOrder(String? deviceLocale);
String composeDictationText(String prefix, String transcript);
String voiceFailureMessage(VoiceFailureReason reason);

class PlatformVoiceRecognizer implements VoiceRecognizer { ... }
class PlatformSpeaker implements Speaker { ... }
```

Dart (`mobile/lib/src/state/voice_controller.dart`):

```dart
class ComposerEdit {
  const ComposerEdit({required this.text, required this.revision});
  final String text;
  final int revision;
}

enum DictationPhase { idle, checking, listening, stopping }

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
  bool get listening => dictation == DictationPhase.checking ||
      dictation == DictationPhase.listening || dictation == DictationPhase.stopping;
}

final NotifierProvider<VoiceController, VoiceState> voiceProvider =
    NotifierProvider<VoiceController, VoiceState>(VoiceController.new);

class VoiceController extends Notifier<VoiceState> {
  @override
  VoiceState build() { ... }

  Future<void> startDictation(String prefix);
  Future<void> stopDictation();
  Future<void> cancelDictation({bool keepEditedField = false});
  Future<void> toggleReadAloud({required String turnId, required String answerText});
  Future<void> stopReadAloud();
}
```

Dart (`mobile/lib/src/state/providers.dart`, `chat_state.dart`, `markdown.dart`):

```dart
final Provider<VoiceRecognizer> voiceRecognizerProvider =
    Provider<VoiceRecognizer>((ref) { ... });
final Provider<Speaker> speakerProvider = Provider<Speaker>((ref) { ... });

// mobile/lib/src/state/chat_state.dart — Turn
String get answerMarkdown;

// mobile/lib/src/ui/chat/markdown.dart
String markdownToPlainText(String source);
```

Kotlin (`mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt`):

```kotlin
class VoiceBridge(
    private val activity: Activity,
    private val messenger: BinaryMessenger,
) {
    fun register()
    fun dispose()
    private fun startDictation(languageTag: String, result: MethodChannel.Result)
    private fun stopDictation(result: MethodChannel.Result)
    private fun cancelDictation(result: MethodChannel.Result)
    private fun speak(text: String, languageTag: String, result: MethodChannel.Result)
    private fun stopSpeaking(result: MethodChannel.Result)
}
```

## Data flow and contracts

The contracts below declare every dispatchable exit (`returns`, `absent`, `raises`) with where it
is handled, plus the `effect` shape. All Dart/Kotlin targets are outside the Python signature
indexer, so every contract also states the `residual` (un-enumerated platform failures are caught
in the adapter and normalised to typed `VoiceFailure`s). The four exits are the implementer's test
list.

```json design
{
  "feature": "mobile-voice",
  "call_stack": {
    "name": "ChatScreen.build",
    "children": [
      {"name": "VoiceController.startDictation", "children": [
        {"name": "voiceLanguageOrder"},
        {"name": "VoiceRecognizer.start", "children": [
          {"name": "PlatformVoiceRecognizer.start", "children": [
            {"name": "VoiceBridge.startDictation", "children": [
              {"name": "SpeechRecognizer.startListening"}
            ]}
          ]}
        ]}
      ]},
      {"name": "VoiceController.stopDictation", "children": [
        {"name": "VoiceRecognizer.stop"}
      ]},
      {"name": "VoiceController.cancelDictation", "children": [
        {"name": "VoiceRecognizer.cancel"}
      ]}
    ]
  },
  "file_tree": [
    {"kind": "add", "path": "docs/design/mobile-voice.md", "note": "this program design"},
    {"kind": "add", "path": "mobile/lib/src/platform/voice.dart", "note": "seams, typed results/events, helpers, platform adapters"},
    {"kind": "mod", "path": "mobile/lib/src/state/providers.dart", "note": "recognizer and speaker providers"},
    {"kind": "mod", "path": "mobile/lib/src/state/chat_state.dart", "note": "Turn.answerMarkdown"},
    {"kind": "add", "path": "mobile/lib/src/state/voice_controller.dart", "note": "voiceProvider, VoiceState, VoiceController"},
    {"kind": "mod", "path": "mobile/lib/src/ui/chat/markdown.dart", "note": "markdownToPlainText"},
    {"kind": "mod", "path": "mobile/lib/src/ui/chat/chat_screen.dart", "note": "mic control, notices, edit listener, Send wiring"},
    {"kind": "mod", "path": "mobile/lib/src/ui/chat/turn_view.dart", "note": "read-aloud/stop control on complete turns"},
    {"kind": "mod", "path": "mobile/android/app/src/main/AndroidManifest.xml", "note": "RECORD_AUDIO and speech/TTS queries"},
    {"kind": "mod", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt", "note": "register VoiceBridge"},
    {"kind": "add", "path": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt", "note": "SpeechRecognizer/TextToSpeech/permission bridge"},
    {"kind": "mod", "path": "mobile/test/support/fakes.dart", "note": "FakeVoiceRecognizer, FakeSpeaker"},
    {"kind": "add", "path": "mobile/test/voice_test.dart", "note": "dictation, read-aloud, degradation and accessibility tests"},
    {"kind": "mod", "path": "mobile/test/markdown_test.dart", "note": "plain-text extraction cases"}
  ],
  "signatures": [
    {
      "module": "mobile/lib/src/platform/voice.dart",
      "language": "dart",
      "code": "enum VoiceLanguage { english, italian }\nenum VoiceFailureReason { noRecognizer, permissionDenied, localeUnsupported, noMatch, recognizerError, noEngine, engineInitFailed }\nclass VoiceFailure { const VoiceFailure(this.reason); final VoiceFailureReason reason; }\nsealed class DictationEvent {}\nfinal class DictationPartial extends DictationEvent { const DictationPartial(this.text); final String text; }\nfinal class DictationFinal extends DictationEvent { const DictationFinal(this.text); final String text; }\nfinal class DictationDone extends DictationEvent { const DictationDone(); }\nfinal class DictationFailed extends DictationEvent { const DictationFailed(this.failure); final VoiceFailure failure; }\nclass DictationStartResult { const DictationStartResult.started() : failure = null; const DictationStartResult.failed(this.failure); final VoiceFailure? failure; bool get started => failure == null; }\nabstract interface class VoiceRecognizer {\n  Future<DictationStartResult> start(VoiceLanguage language);\n  Future<void> stop();\n  Future<void> cancel();\n  Stream<DictationEvent> get events;\n  Future<void> dispose();\n}\nsealed class ReadAloudEvent {}\nfinal class ReadAloudDone extends ReadAloudEvent { const ReadAloudDone(); }\nfinal class ReadAloudFailed extends ReadAloudEvent { const ReadAloudFailed(this.failure); final VoiceFailure failure; }\nclass ReadAloudStartResult { const ReadAloudStartResult.started() : failure = null; const ReadAloudStartResult.failed(this.failure); final VoiceFailure? failure; bool get started => failure == null; }\nabstract interface class Speaker {\n  Future<ReadAloudStartResult> speak(String text, VoiceLanguage language);\n  Future<void> stop();\n  Stream<ReadAloudEvent> get events;\n  Future<void> dispose();\n}\nList<VoiceLanguage> voiceLanguageOrder(String? deviceLocale);\nString composeDictationText(String prefix, String transcript);\nString voiceFailureMessage(VoiceFailureReason reason);"
    },
    {
      "module": "mobile/lib/src/state/voice_controller.dart",
      "language": "dart",
      "code": "class ComposerEdit { const ComposerEdit({required this.text, required this.revision}); final String text; final int revision; }\nenum DictationPhase { idle, checking, listening, stopping }\nclass VoiceState { const VoiceState({this.dictation = DictationPhase.idle, this.composerEdit, this.dictationNotice, this.speakingTurnId, this.readAloudNotice}); final DictationPhase dictation; final ComposerEdit? composerEdit; final String? dictationNotice; final String? speakingTurnId; final String? readAloudNotice; bool get listening => dictation == DictationPhase.checking || dictation == DictationPhase.listening || dictation == DictationPhase.stopping; }\nfinal NotifierProvider<VoiceController, VoiceState> voiceProvider = NotifierProvider<VoiceController, VoiceState>(VoiceController.new);\nclass VoiceController extends Notifier<VoiceState> {\n  @override\n  VoiceState build() { ... }\n  Future<void> startDictation(String prefix);\n  Future<void> stopDictation();\n  Future<void> cancelDictation({bool keepEditedField = false});\n  Future<void> toggleReadAloud({required String turnId, required String answerText});\n  Future<void> stopReadAloud();\n}"
    },
    {
      "module": "mobile/lib/src/state/providers.dart",
      "language": "dart",
      "code": "final Provider<VoiceRecognizer> voiceRecognizerProvider = Provider<VoiceRecognizer>((ref) { ... });\nfinal Provider<Speaker> speakerProvider = Provider<Speaker>((ref) { ... });"
    },
    {
      "module": "mobile/lib/src/state/chat_state.dart",
      "language": "dart",
      "code": "String get answerMarkdown;"
    },
    {
      "module": "mobile/lib/src/ui/chat/markdown.dart",
      "language": "dart",
      "code": "String markdownToPlainText(String source);"
    },
    {
      "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt",
      "language": "kotlin",
      "code": "class VoiceBridge(\n    private val activity: Activity,\n    private val messenger: BinaryMessenger,\n) {\n    fun register()\n    fun dispose()\n    private fun startDictation(languageTag: String, result: MethodChannel.Result)\n    private fun stopDictation(result: MethodChannel.Result)\n    private fun cancelDictation(result: MethodChannel.Result)\n    private fun speak(text: String, languageTag: String, result: MethodChannel.Result)\n    private fun stopSpeaking(result: MethodChannel.Result)\n}"
    }
  ],
  "data_flow": {
    "nodes": [
      {"id": "Composer voice control", "module": "mobile/lib/src/ui/chat/chat_screen.dart", "kind": "add"},
      {"id": "Dictation controller", "module": "mobile/lib/src/state/voice_controller.dart", "kind": "add"},
      {"id": "Read-aloud control", "module": "mobile/lib/src/ui/chat/turn_view.dart", "kind": "add"},
      {"id": "Recognizer seam", "module": "mobile/lib/src/platform/voice.dart", "kind": "add"},
      {"id": "Speaker seam", "module": "mobile/lib/src/platform/voice.dart", "kind": "add"},
      {"id": "Android voice bridge", "module": "mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt", "kind": "add"},
      {"id": "Markdown plain text", "module": "mobile/lib/src/ui/chat/markdown.dart", "kind": "add"},
      {"id": "Turn answer text", "module": "mobile/lib/src/state/chat_state.dart", "kind": "add"}
    ],
    "edges": [
      {"from": "Composer voice control", "to": "Dictation controller"},
      {"from": "Dictation controller", "to": "Recognizer seam"},
      {"from": "Dictation controller", "to": "Speaker seam"},
      {"from": "Recognizer seam", "to": "Android voice bridge"},
      {"from": "Speaker seam", "to": "Android voice bridge"},
      {"from": "Read-aloud control", "to": "Dictation controller"},
      {"from": "Read-aloud control", "to": "Markdown plain text"},
      {"from": "Read-aloud control", "to": "Turn answer text"}
    ]
  },
  "contracts": [
    {
      "site": "Composer voice control",
      "callee": "Dictation controller",
      "call": "startDictation(prefix) / stopDictation() / cancelDictation(keepEditedField)",
      "exits": [
        {"kind": "returns", "type": "Future<void>", "handled_at": "mobile/lib/src/ui/chat/chat_screen.dart mic onPressed -> VoiceController"},
        {"kind": "absent", "type": "no-op when already busy", "handled_at": "mobile/lib/src/state/voice_controller.dart:startDictation guard on state.dictation"},
        {"kind": "raises", "type": "Object", "handled_at": "mobile/lib/src/state/voice_controller.dart:startDictation catch-all sets dictationNotice"},
        {"kind": "effect", "type": "stops any active read-aloud and updates composer via ComposerEdit", "handled_at": null}
      ],
      "residual": "Every platform/recognizer failure is caught in VoiceController and mapped to VoiceFailureReason; no exception reaches ChatScreen; late events after cancel are ignored by the subscription/revision guard."
    },
    {
      "site": "Dictation controller",
      "callee": "Recognizer seam",
      "call": "start(language) / stop() / cancel() / events",
      "exits": [
        {"kind": "returns", "type": "DictationStartResult / Stream<DictationEvent>", "handled_at": "mobile/lib/src/state/voice_controller.dart:startDictation and onDictationEvent"},
        {"kind": "absent", "type": "DictationStartResult.failed(VoiceFailure)", "handled_at": "mobile/lib/src/state/voice_controller.dart:startDictation failure branch -> dictationNotice"},
        {"kind": "raises", "type": "Object", "handled_at": "mobile/lib/src/platform/voice.dart:PlatformVoiceRecognizer catches MethodChannel/EventChannel errors"},
        {"kind": "effect", "type": "microphone session while listening", "handled_at": null}
      ],
      "residual": "Non-enumerated native errors become DictationFailed(recognizerError) or VoiceFailure(noRecognizer); adapter never throws and controller cancels the stream on dispose."
    },
    {
      "site": "Recognizer seam",
      "callee": "Android voice bridge",
      "call": "MethodChannel('cortex/voice/recognizer') + EventChannel('cortex/voice/recognizer/events')",
      "exits": [
        {"kind": "returns", "type": "DictationPartial/Final/Done events", "handled_at": "mobile/lib/src/platform/voice.dart:PlatformVoiceRecognizer events stream"},
        {"kind": "absent", "type": "DictationFailed for noRecognizer/permissionDenied/localeUnsupported/noMatch/recognizerError", "handled_at": "mobile/lib/src/platform/voice.dart:_reasonFromCode/_mapDictationEvent and PlatformVoiceRecognizer events onError -> VoiceController notice"},
        {"kind": "raises", "type": "MissingPluginException", "handled_at": "mobile/lib/src/platform/voice.dart:PlatformVoiceRecognizer catch -> noRecognizer"},
        {"kind": "effect", "type": "RECORD_AUDIO permission request and SpeechRecognizer session", "handled_at": null}
      ],
      "residual": "Every Kotlin exception and Android SpeechRecognizer error maps to one of the typed VoiceFailureReason values; the bridge answers the pending Result once and ignores unknown channel methods with notImplemented."
    },
    {
      "site": "Speaker seam",
      "callee": "Android voice bridge",
      "call": "MethodChannel('cortex/voice/speaker') + EventChannel('cortex/voice/speaker/events')",
      "exits": [
        {"kind": "returns", "type": "ReadAloudDone event", "handled_at": "mobile/lib/src/state/voice_controller.dart:onReadAloudEvent clears speakingTurnId"},
        {"kind": "absent", "type": "ReadAloudStartResult.failed(VoiceFailure) / ReadAloudFailed", "handled_at": "mobile/lib/src/state/voice_controller.dart:toggleReadAloud -> readAloudNotice"},
        {"kind": "raises", "type": "MissingPluginException", "handled_at": "mobile/lib/src/platform/voice.dart:PlatformSpeaker catch -> noEngine"},
        {"kind": "effect", "type": "TextToSpeech playback", "handled_at": null}
      ],
      "residual": "Unhandled TextToSpeech init and utterance errors map to engineInitFailed or localeUnsupported; the speaker adapter never rethrows and stop silences an in-flight utterance."
    },
    {
      "site": "Dictation controller",
      "callee": "Speaker seam",
      "call": "stop() before starting dictation (mutual exclusion)",
      "exits": [
        {"kind": "returns", "type": "Future<void>", "handled_at": "mobile/lib/src/state/voice_controller.dart:startDictation awaits stopReadAloud"},
        {"kind": "absent", "type": "no-op when nothing is speaking", "handled_at": "mobile/lib/src/state/voice_controller.dart:stopReadAloud checks state.speakingTurnId"},
        {"kind": "raises", "type": "Object", "handled_at": "mobile/lib/src/platform/voice.dart:PlatformSpeaker catch in stop"},
        {"kind": "effect", "type": "silences TTS before microphone opens", "handled_at": null}
      ],
      "residual": "A failed stop is swallowed after clearing speakingTurnId so the microphone still starts; the adapter catches every platform exception."
    },
    {
      "site": "Read-aloud control",
      "callee": "Dictation controller",
      "call": "toggleReadAloud(turnId, answerText) / stopReadAloud()",
      "exits": [
        {"kind": "returns", "type": "Future<void>", "handled_at": "mobile/lib/src/ui/chat/turn_view.dart read-aloud onPressed"},
        {"kind": "absent", "type": "tapping the same speaking turn stops it", "handled_at": "mobile/lib/src/state/voice_controller.dart:toggleReadAloud equality branch -> stopReadAloud"},
        {"kind": "raises", "type": "Object", "handled_at": "mobile/lib/src/state/voice_controller.dart:toggleReadAloud catch-all sets readAloudNotice"},
        {"kind": "effect", "type": "cancels active dictation (keeping field) and speaks the answer", "handled_at": null}
      ],
      "residual": "No exception from the speaker seam reaches the turn widget; the controller stores a notice and clears speakingTurnId on every failure."
    },
    {
      "site": "Read-aloud control",
      "callee": "Markdown plain text",
      "call": "markdownToPlainText(turn.answerMarkdown)",
      "exits": [
        {"kind": "returns", "type": "String", "handled_at": "mobile/lib/src/ui/chat/turn_view.dart read-aloud onPressed passes the string"},
        {"kind": "absent", "type": "empty string -> control hidden", "handled_at": "mobile/lib/src/ui/chat/turn_view.dart condition plainAnswer.trim().isNotEmpty"},
        {"kind": "raises", "type": "never", "handled_at": "mobile/lib/src/ui/chat/markdown.dart markdownToPlainText is total over parseMarkdown, which never throws"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ],
      "residual": "None: pure Dart over the existing total markdown parser; malformed input stays literal text."
    },
    {
      "site": "Read-aloud control",
      "callee": "Turn answer text",
      "call": "turn.answerMarkdown",
      "exits": [
        {"kind": "returns", "type": "String", "handled_at": "mobile/lib/src/ui/chat/turn_view.dart condition and onPressed"},
        {"kind": "absent", "type": "empty string when no TextPart", "handled_at": "mobile/lib/src/ui/chat/turn_view.dart condition hides the control"},
        {"kind": "raises", "type": "never", "handled_at": "mobile/lib/src/state/chat_state.dart getter joins a filtered iterable"},
        {"kind": "effect", "type": "none", "handled_at": null}
      ],
      "residual": "None: pure getter over the immutable turn parts."
    }
  ]
}
```

## Premises

- **Premise**: `mobile/lib` has no microphone/TTS code and the composer is one
  `TextEditingController` plus the send button; the only device-feature precedent is the haptics
  seam.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-voice.md` P3/P4/P8; `mobile/lib/src/platform/haptics.dart:26,76`;
    `mobile/lib/src/ui/chat/chat_screen.dart:25,260`.
- **Premise**: the app has no speech/TTS dependency, no localization framework, and the manifest
  grants only `INTERNET` with a single `PROCESS_TEXT` query.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-voice.md` P1/P2/P5/P6; `mobile/pubspec.yaml:30-40`;
    `mobile/android/app/src/main/AndroidManifest.xml:3,44-49`.
- **Premise**: finished turns, including reopened history turns, are `TurnStatus.complete` with
  `TextPart` answer runs; read-aloud cannot key off the streamed `done` footer alone.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-voice.md` P7; `mobile/lib/src/state/chat_state.dart:19,45,337,353`.
- **Premise**: no server route or TTS/speech code exists; the feature stays client-only.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-voice.md` P11; `src/cortex/**/*.py` no speech/tts word.
- **Premise**: the current Flutter baseline is green (122 tests) and the mobile gates are
  `flutter analyze`, `flutter test`, `flutter build apk --release`.
  - verdict: confirmed
  - evidence: `docs/specs/mobile-voice.md` P9/P13; `.github/workflows/ci.yml:151,154,159`.

## Decision — Android in-tree voice bridge, no new Flutter package

- **Choice**: implement speech recognition and TTS in an in-tree Kotlin bridge
  (`VoiceBridge.kt`, registered from `MainActivity`) over Android `SpeechRecognizer` and
  `TextToSpeech`, behind injected Dart `VoiceRecognizer`/`Speaker` interfaces; add
  `RECORD_AUDIO` and the speech/TTS package-visibility queries to the manifest, and no new Dart
  package.
- **Alternatives rejected**: third-party `speech_to_text` and `flutter_tts` plugins — extra
  dependencies and lock churn, their own permission/lifecycle policies, and the same Dart seam
  would still be needed; Android `RecognizerIntent` through an activity result — no partial
  streaming into the field and no in-place stop control.
- **Consequences**: the manifest gains one runtime permission and two queries; the app gains one
  Kotlin file and two platform channels; tests use injected fakes and never touch a channel;
  live Android behaviour remains verified by the APK build and a device check, not by
  instrumentation tests; no server route, schema or SSE frame changes.
- **Owner sign-off**: 2026-12-28 — "Approva piani, review suggerito (Recommended)" (approved
  phase plan; issue #253 names Android speech recognition as the seam and the injected
  recogniser/speaker seam following `Haptics`).

## External fixtures

No external fixtures: recognition and synthesis are device platform calls behind injected fakes;
no captured, contract or synthetic external sample is committed. The platform bridge is compiled
by `flutter build apk --release`; live behaviour on a device is a declared residual risk.
