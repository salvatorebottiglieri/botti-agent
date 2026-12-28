---
feature: mobile-voice
area: mobile
entities: [Dictation, ReadAloud]
issue: https://github.com/salvatorebottiglieri/botti-agent/issues/253
---

# Model: mobile-voice

Voice input in the composer and read-aloud of a completed assistant answer (#253, ticket #269),
device-only and with no server change. The as-built snapshot of the design model in
[`docs/specs/mobile-voice.md`](../specs/mobile-voice.md) § `## Model`. Spec:
[`docs/specs/mobile-voice.md`](../specs/mobile-voice.md); design:
[`docs/design/mobile-voice.md`](../design/mobile-voice.md); decision:
[ADR-0032](../adr/0032-flutter-mobile-client.md).

## Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Dictation` | yes — one recognizer session from the mic tap to final/stop/failure/unavailable | required, see [Dictation](#dictation) |
| `ReadAloud` | yes — one utterance from Read aloud to stop/completion/failure/unavailable | required, see [Read-aloud](#read-aloud) |
| `Turn` | no — existing chat statuses (`streaming`, `awaitingAnswer`, `complete`, `incomplete`, `failed`, `disconnected`) are unchanged; this feature only reads `complete` to show the read-aloud control | — |

## Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatScreen` | external | `mobile/lib/src/ui/chat/chat_screen.dart` | `mobile/lib/src/ui/chat/chat_screen.dart:22` |
| `TurnView` | external | `mobile/lib/src/ui/chat/turn_view.dart` | `mobile/lib/src/ui/chat/turn_view.dart:18` |
| `ChatController` | external | `mobile/lib/src/state/chat_controller.dart` | `mobile/lib/src/state/chat_controller.dart:23` |
| `Turn` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:184` |
| `TextPart` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:45` |
| `VoiceRecognizer` | external | `mobile/lib/src/platform/voice.dart` | `mobile/lib/src/platform/voice.dart:72` |
| `Speaker` | external | `mobile/lib/src/platform/voice.dart` | `mobile/lib/src/platform/voice.dart:106` |
| `VoiceController` | external | `mobile/lib/src/state/voice_controller.dart` | `mobile/lib/src/state/voice_controller.dart:50` |
| `VoiceBridge` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt:27` |
| `MainActivity` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:8` |
| `AndroidManifest` | external | `mobile/android/app/src/main/AndroidManifest.xml` | `mobile/android/app/src/main/AndroidManifest.xml:1` |
| `markdownToPlainText` | external | `mobile/lib/src/ui/chat/markdown.dart` | `mobile/lib/src/ui/chat/markdown.dart:126` |
| `SpeechRecognizer` | external | `android.speech.SpeechRecognizer` | Android platform |
| `TextToSpeech` | external | `android.speech.TextToSpeech` | Android platform |

The rows carry kind `external` on purpose: the vendored model checkers read the **Python** facts
adapter (`guards/model_facts_python.py`), and the repository keeps no `docs/models/facts.json`
(`docs/specs/guards-ci.md` § "Facts source"). `Code` names the real file so
`guards/check_model.py --gate` verifies it exists; `guards/system_map.py` therefore lists this
feature with no server module, which is the truth — the Android client is not a module of the
server's import graph (`docs/specs/mobile-app.md`: a separate client, consumer only).

## Flow

Voice input:

```mermaid
flowchart LR
  User -->|tap mic| ChatScreen
  ChatScreen -->|startDictation(prefix)| VoiceController
  VoiceController -->|voiceLanguageOrder| VoiceRecognizer
  VoiceRecognizer --> VoiceBridge
  AndroidManifest -->|RECORD_AUDIO + speech query| SpeechRecognizer
  VoiceBridge -->|check RECORD_AUDIO, startListening| SpeechRecognizer
  SpeechRecognizer -->|partial / final / done / failed| VoiceBridge
  VoiceBridge -->|cortex/voice/recognizer/events| VoiceRecognizer
  VoiceRecognizer --> VoiceController
  VoiceController -->|ComposerEdit revision| ChatScreen
  ChatScreen -->|tap Send only| ChatController
  ChatController --> Turn
```

Read-aloud:

```mermaid
flowchart LR
  User -->|tap Read aloud| TurnView
  TurnView -->|complete turn only| Turn
  Turn -->|TextPart texts in order| TextPart
  TurnView -->|turn.answerMarkdown| markdownToPlainText
  TurnView -->|toggleReadAloud| VoiceController
  VoiceController -->|speak plain text, language| Speaker
  Speaker --> VoiceBridge
  AndroidManifest -->|TTS_SERVICE query| TextToSpeech
  VoiceBridge -->|setLanguage + speak| TextToSpeech
  TextToSpeech -->|done / failed| VoiceBridge
  VoiceBridge -->|cortex/voice/speaker/events| Speaker
  Speaker --> VoiceController
  ChatScreen -->|new turn or clear stops| VoiceController
  MainActivity -->|register and dispose| VoiceBridge
```

## Sequence

Dictation and explicit send:

```mermaid
sequenceDiagram
  participant User
  participant ChatScreen
  participant VoiceController
  participant VoiceRecognizer
  participant VoiceBridge
  participant SpeechRecognizer

  User->>ChatScreen: tap mic
  ChatScreen->>VoiceController: startDictation(prefix)
  VoiceController->>VoiceController: stop any read-aloud
  VoiceController->>VoiceRecognizer: start(language)
  VoiceRecognizer->>VoiceBridge: cortex/voice/recognizer start
  VoiceBridge->>SpeechRecognizer: request RECORD_AUDIO if needed, startListening
  alt started
    SpeechRecognizer-->>VoiceBridge: partial / final / done
    VoiceBridge-->>VoiceRecognizer: events
    VoiceRecognizer-->>VoiceController: DictationPartial / Final / Done
    VoiceController-->>ChatScreen: ComposerEdit(text, revision)
    User->>ChatScreen: tap Send
    ChatScreen->>VoiceController: stopDictation / stopReadAloud
    ChatScreen->>ChatController: send(composer text) once
  else unavailable, denied or unsupported locale
    VoiceBridge-->>VoiceRecognizer: PlatformException(reason)
    VoiceRecognizer-->>VoiceController: DictationStartResult.failed
    VoiceController-->>ChatScreen: ComposerEdit(prefix) + inline notice
  end
```

Read-aloud of a finished answer:

```mermaid
sequenceDiagram
  participant User
  participant TurnView
  participant VoiceController
  participant Speaker
  participant VoiceBridge
  participant TextToSpeech

  MainActivity->>VoiceBridge: register()
  User->>TurnView: tap Read aloud on a complete turn
  TurnView->>TurnView: markdownToPlainText(turn.answerMarkdown)
  TurnView->>VoiceController: toggleReadAloud(turnId, answerText)
  VoiceController->>VoiceController: cancel dictation keeping field text
  VoiceController->>Speaker: speak(answerText, language)
  Speaker->>VoiceBridge: cortex/voice/speaker speak
  VoiceBridge->>TextToSpeech: setLanguage + speak
  alt started
    TextToSpeech-->>VoiceBridge: onDone or onError
    VoiceBridge-->>Speaker: done or failed
    Speaker-->>VoiceController: ReadAloudDone or ReadAloudFailed
    VoiceController-->>TurnView: speakingTurnId / notice
  else missing engine or unsupported language
    VoiceBridge-->>Speaker: PlatformException(reason)
    Speaker-->>VoiceController: ReadAloudStartResult.failed
    VoiceController-->>TurnView: inline notice, no playback
  end
  User->>TurnView: tap Stop reading aloud
  TurnView->>VoiceController: stopReadAloud()
  VoiceController->>Speaker: stop()
```

## State machines

### Dictation

```mermaid
stateDiagram-v2
  %% Dictation
  [*] --> Idle
  Idle --> Checking : startDictation(prefix)
  Checking --> Listening : start -> started
  Checking --> Idle : start failed or all locales unsupported / restore prefix + notice
  Listening --> Listening : partial(transcript) / field = prefix + transcript
  Listening --> Listening : final(transcript) / field = prefix + transcript
  Stopping --> Stopping : final(transcript) / field = prefix + transcript
  Listening --> Stopping : stopDictation()
  Stopping --> Idle : done or stopTimeout / keep transcript or restore prefix
  Listening --> Idle : done / keep transcript or restore prefix
  Listening --> Idle : failed / restore prefix + notice
  Stopping --> Idle : failed / restore prefix + notice
  Listening --> Idle : manual edit or cancelDictation / keep edit or restore prefix
  Stopping --> Idle : cancelDictation / keep edit or restore prefix
  Checking --> Idle : cancelDictation / restore prefix
```

The spec model's `Finished`, `Failed` and `Unavailable` are outcome labels, not phases: the
shipped controller realises each as `Idle` with the transcript kept or the prefix restored and,
for a failure, an inline notice.

### Read-aloud

```mermaid
stateDiagram-v2
  %% Read-aloud
  [*] --> Idle
  Idle --> Speaking : readAloud(answerText)
  Idle --> Unavailable : readAloud() when engine or locale unavailable
  Speaking --> Speaking : readAloud(other) / stop current then speak other
  Speaking --> Idle : stop() or completed()
  Speaking --> Idle : newTurn() or leaveScreen() or dispose()
  Speaking --> Failed : error()
  Failed --> Idle : dismiss() or nextTap()
  Unavailable --> Idle : dismiss()
```

The spec model's `Unavailable` and `Failed` are outcome labels, not states: the shipped
controller realises both as `speakingTurnId == null` plus an inline `readAloudNotice`.

## Model changes

| # | Element | Change | Why | Approval |
|---|---|---|---|---|

No semantic delta from the design snapshot: every transition, flow step and element above
matches `docs/specs/mobile-voice.md` § `## Model` (now the as-built map, with every row filled by
shipped code) and the implemented code. The mechanical differences are the model's home (this as-built
file), the Elements kind (`external` with real file paths and line numbers, forced by the
Python-only facts adapter), and `voiceProvider` living in `state/voice_controller.dart` as the
design's file tree and type signatures fix it. No approval is needed for those because the
behaviour and transitions are unchanged; the Dictation diagram uses the shipped `DictationPhase`
values and notes the design's conceptual outcome labels below it.

## Notes

- **Errors are data.** Every seam call returns a typed `DictationStartResult` /
  `ReadAloudStartResult` or emits a typed failure event; the platform adapters catch every
  `MissingPluginException`, `PlatformException` and unknown error and the controller never lets an
  exception reach `ChatScreen` or `TurnView`.
- **Never auto-sent, never auto-played.** Dictation writes the composer through `ComposerEdit`
  revisions only; `ChatController.send` is reached only from Send. Read-aloud starts only from an
  explicit tap on a `TurnStatus.complete` turn with non-empty answer text, and only the
  concatenated `TextPart` answer (markdown stripped) is spoken — never reasoning, tool output,
  error text or done metadata.
- **One writer for the composer.** The field stays `ChatScreen`'s `TextEditingController`; the
  controller emits edits with a monotonic revision, and a manual edit cancels dictation keeping
  the edit so a late partial/final cannot overwrite it.
- **Device-unverified parts.** The Kotlin bridge (`VoiceBridge.kt`, registered from
  `MainActivity`) has no Android instrumentation test in this environment; it is compiled by
  `flutter build apk --release` and its channel/permission/manifest contract is pinned from the
  repository files by `tests/unit/test_mobile_voice_contract.py`. Live speech recognition and TTS
  on a device remain unverified and are recorded in the spec's *Out of scope*.
