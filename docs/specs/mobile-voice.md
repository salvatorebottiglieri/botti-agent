---
feature: mobile-voice
repo: salvatorebottiglieri/botti-agent
branch: feat-253-mobile-voice
tracker: #253
---

# Mobile voice input and read-aloud answers

> Tracker: issue #253. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | microphone affordance, permission and read-aloud controls | — | — |
| 3 · System architecture | skip | client-only platform seam for speech recognition and TTS; no new server contract | — | — |
| 4 · Tickets | run | voice input, TTS control, tests | — | — |
| 5 · Program design | run | recognizer/speaker seam and composer wiring | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-voice.md`, `mobile/lib/`, `mobile/test/`, `mobile/android/app/src/main/AndroidManifest.xml` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-voice.md, mobile/android/app/src/main/AndroidManifest.xml, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/android/app/src/main/AndroidManifest.xml is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Product review

Decision: **run** — the feature changes the composer and adds read-aloud controls on completed
answers, so the user-facing states need a visual review before tickets and program design.

Mockup: `.scratch/product-review/mobile-voice/index.html` — standalone HTML with inline CSS,
no JavaScript and no external assets. Palette derived from `mobile/lib/design/tokens.dart`
(`CortexColors.dark`, the app default); layout follows the existing chat screen and 375 dp
phone width, with a 320 dp / text-scale-2.0 panel for the small-viewport case.

The mockup carries the problem card, success criteria grouped for every persona in the user
stories (phone user dictating, phone user reading aloud, locale/permission/missing-device user,
edge-case/accessibility user and developer) and wireframes for: the idle composer with a
completed-turn Read aloud control; listening with live partial text and a Stop dictation
control preserving an existing prefix; stopped transcript ready for explicit Send; speaking
with Stop reading aloud; unavailable/no-recognizer/permission-denied/unsupported-locale/TTS-
unavailable/loading notices; the empty session and a streaming turn with no read-aloud control;
and long content at 320 dp with text scale 2.0. The success-criteria checklist also covers the
empty, loading, error, long-content and small-viewport states explicitly.

## Problem Statement

The Android client is keyboard-only. On a phone, dictating a message and hearing an answer
read back are among the main reasons to have the app in a pocket: short questions are faster
spoken, and reading a long answer while walking or driving is awkward. The first mobile ticket
explicitly left voice out of scope (`docs/specs/mobile-app.md`, *Not done*); this feature closes
that gap for the composer and finished answers only.

The risk is not the happy path but the many Android devices where speech recognition is missing,
the microphone permission is denied, the recognizer does not know the device language, or no TTS
engine is installed. Those cases must say so instead of failing silently, and must never lose
the text the user already typed or send a message on the user's behalf.

## Solution

Two device-only additions to the existing chat screen, with no server change:

- **Voice input in the composer.** A microphone control turns speech into text in the message
  field. Partial results update the field while the user speaks; a final result stays in the
  field; the existing Send button is the only thing that sends. Any text already in the field is
  preserved, and a manual edit stops dictation without overwriting the edit. If no recognizer is
  installed, the locale has no match, or the microphone permission is denied, the app shows an
  inline notice and leaves the composer untouched.
- **Read-aloud of finished answers.** A completed assistant turn offers a read-aloud control.
  Playback is always user-initiated (no auto-play), reads only the answer text, and offers a Stop
  control while speaking. Starting another utterance, sending a new turn, or leaving the chat
  stops the current one. A missing TTS engine or unsupported language shows a notice instead of
  failing silently.

Both sit behind injected Dart seams (`VoiceRecognizer` and `Speaker`), as `Haptics` already does:
the Android bridge is the real implementation, and widget tests inject fakes through Riverpod.
English and Italian are supported at minimum for recognition and synthesis, resolved from the
device locale; the app's own strings stay English, matching the rest of the client.

## User Stories

1. As a phone user, I want a microphone control in the composer, so that I can dictate a message
   instead of typing it.
2. As a phone user, I want partial recognition results to appear in the message field as I speak,
   so that I can see that the app is hearing me before I send.
3. As a phone user, I want dictation to keep any text I already typed, so that I can mix typing
   and speaking in one message.
4. As a phone user, I want the transcript to stay in the field for review, so that I can correct
   it before sending.
5. As a phone user, I want voice input never to send a message automatically, so that I stay in
   control of what Cortex receives.
6. As a phone user, I want to stop listening with a visible control, so that I can end dictation
   and keep what was heard.
7. As a phone user, I want editing the field while listening to stop dictation and keep my edit,
   so that a late partial result cannot overwrite what I typed.
8. As a phone user, I want dictation to work in English and Italian, using the device language,
   so that I can speak my own language rather than the app's English UI.
9. As a phone user with another device language, I want a sensible English fallback, so that
   recognition still works when neither English nor Italian is selected.
10. As a phone user without a speech recognizer or with an unsupported language, I want a clear
    message, so that the microphone does not appear broken or fail silently.
11. As a phone user who denies microphone permission, I want to be told why voice input did not
    start, so that I can grant it later or keep typing.
12. As a phone user, I want an empty or failed dictation to leave my draft as it was, so that a
    recognition error never destroys text.
13. As a phone user, I want to be able to prepare my next message by voice while an answer is
    streaming, while Send remains disabled until the session allows it.
14. As a phone user, I want read-aloud to be offered only on a finished assistant response, so
    that I never hear an answer while it is still arriving.
15. As a phone user, I want no audio to play automatically by default, so that opening or
    receiving an answer does not start speaking in public.
16. As a phone user, I want a Read aloud control on a finished response, so that I can choose
    which answer to hear.
17. As a phone user, I want a Stop control while an answer is being spoken, so that I can silence
    it immediately.
18. As a phone user, I want only one answer spoken at a time, so that starting another read-aloud
    or a new turn does not overlap voices.
19. As a phone user, I want read-aloud to read only the answer text, not reasoning, tool output,
    error text or markdown markers, so that the spoken response matches what I would want to hear.
20. As a phone user, I want read-aloud on reopened history turns too, so that old completed
    answers can be heard, not only freshly streamed ones.
21. As a phone user without a TTS engine or with an unsupported language, I want a clear message,
    so that the read-aloud control does not look broken.
22. As a phone user, I want starting dictation to stop read-aloud and starting read-aloud to stop
    dictation, so that the microphone and speaker do not interfere with each other.
23. As a phone user, I want the new controls to be at least 48 dp, labelled for accessibility,
    and to fit at text scale 2.0 on a 320 dp screen, so that they are usable like the rest of the
    app.
24. As a developer, I want the recognizer and speaker behind injected seams with fakes, so that
    tests run without a device or platform channel.
25. As a developer, I want no server endpoint or wire-contract change, so that the server and the
    web client stay untouched.

## Premises

Measured on 2026-12-28 against `feat-253-mobile-voice` at `c4c43a4`; every command is read-only
and runs from the worktree root unless it changes directory explicitly.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The app declares no speech, TTS or voice package or plugin. | `grep -nE 'speech\|tts\|voice\|text_to_speech' mobile/pubspec.yaml` | `NO MATCH: speech/tts/voice/text_to_speech in mobile/pubspec.yaml` | Confirmed |
| P2 | The manifest grants only INTERNET and has no RECORD_AUDIO permission or speech/TTS package-visibility query. | `grep -nE 'uses-permission\|queries\|RECORD_AUDIO\|RecognitionService\|TTS_SERVICE\|PROCESS_TEXT' mobile/android/app/src/main/AndroidManifest.xml` | `3:    <uses-permission android:name="android.permission.INTERNET"/><br>41:         https://developer.android.com/reference/android/content/Intent#ACTION_PROCESS_TEXT.<br>44:    <queries><br>46:            <action android:name="android.intent.action.PROCESS_TEXT"/><br>49:    </queries>` | Confirmed |
| P3 | `mobile/lib` contains no microphone/stop icon, speech recognizer, TTS or speak call. | `grep -rnE 'Icons\.mic\|Icons\.stop\|SpeechRecognizer\|TextToSpeech\|flutter_tts\|speech_to_text\|\.speak\(' mobile/lib` | `NO MATCH: mic/stop icons, SpeechRecognizer, TextToSpeech, speech_to_text, flutter_tts, .speak() in mobile/lib` | Confirmed |
| P4 | The existing device-feature pattern is an injected Dart interface over a `cortex/haptics` MethodChannel answered by MainActivity, wired through Riverpod and faked in `test/support/fakes.dart`. | `grep -nE 'abstract interface class\|MethodChannel\|class Haptics\|hapticsProvider\|FakeHapticsPlatform\|RecordingHapticSink' mobile/lib/src/platform/haptics.dart mobile/lib/src/state/providers.dart mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt mobile/test/support/fakes.dart` | `mobile/lib/src/platform/haptics.dart:26:abstract interface class HapticsPlatform {<br>mobile/lib/src/platform/haptics.dart:36:  static const MethodChannel channel = MethodChannel('cortex/haptics');<br>mobile/lib/src/platform/haptics.dart:51:abstract interface class HapticSink {<br>mobile/lib/src/platform/haptics.dart:76:class Haptics {<br>mobile/lib/src/state/providers.dart:51:final Provider<Haptics> hapticsProvider = Provider<Haptics>((ref) => Haptics());<br>mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:5:import io.flutter.plugin.common.MethodChannel<br>mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:13:        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/haptics")<br>mobile/test/support/fakes.dart:161:class FakeHapticsPlatform implements HapticsPlatform {<br>mobile/test/support/fakes.dart:162:  FakeHapticsPlatform({this.enabled = true});<br>mobile/test/support/fakes.dart:175:class RecordingHapticSink implements HapticSink {` | Confirmed |
| P5 | The app has no localization/i18n framework and no `Locale(` usage; UI strings are hard-coded English. | `grep -rnE 'flutter_localizations\|intl:\|l10n\|Locale\(' mobile/lib mobile/test mobile/pubspec.yaml` | `NO MATCH: flutter_localizations/intl/l10n/Locale( in mobile/lib, mobile/test, mobile/pubspec.yaml` | Confirmed |
| P6 | There is an existing in-app share path whose review-before-send rule voice input mirrors (the issue's "same rule as share"). | `grep -rnE 'ACTION_SEND\|SharePlus\|share_plus\|Share\.' mobile/lib mobile/test mobile/android/app/src/main docs/specs/mobile-app.md` | `NO MATCH: share/ACTION_SEND/SharePlus/share_plus/Share. in mobile and mobile-app spec` | Falsified |
| P7 | A finished turn is `TurnStatus.complete` with `TextPart` answer runs, and reopened history turns also carry `complete`, so read-aloud cannot depend only on the streamed `done` footer. | `grep -nE 'enum TurnStatus\|complete,\|final class TextPart\|status: TurnStatus.complete' mobile/lib/src/state/chat_state.dart` | `10:enum TurnStatus {<br>19:  complete,<br>23:  incomplete,<br>45:final class TextPart extends TurnPart {<br>337:            status: TurnStatus.complete,<br>353:          status: TurnStatus.complete,` | Confirmed |
| P8 | The composer is one `TextEditingController` plus one send `IconButton.filled`; there is no microphone affordance. | `grep -nE 'TextEditingController\|IconButton\.filled\|tooltip: .Send message.' mobile/lib/src/ui/chat/chat_screen.dart` | `25:  final TextEditingController _composer = TextEditingController();<br>260:                child: IconButton.filled(<br>262:                  tooltip: 'Send message',` | Confirmed |
| P9 | The mobile CI gate is exactly `flutter analyze`, `flutter test`, `flutter build apk --release`. | `grep -nE 'run: flutter (analyze\|test\|build)' .github/workflows/ci.yml` | `151:        run: flutter analyze<br>154:        run: flutter test<br>159:        run: flutter build apk --release` | Confirmed |
| P10 | The design-system test scans non-design lib files for raw construction numbers, and the chat test already pins 48 dp targets/labels and 320 dp text scale 2.0. | `grep -nE 'magicNumberPatterns\|no widget file carries a raw construction number\|every interactive target\|text scale 2\.0' mobile/test/design_system_test.dart mobile/test/chat_turn_test.dart` | `mobile/test/design_system_test.dart:42:final List<RegExp> magicNumberPatterns = <RegExp>[<br>mobile/test/design_system_test.dart:135:    test('no widget file carries a raw construction number', () {<br>mobile/test/design_system_test.dart:146:          for (final pattern in magicNumberPatterns) {<br>mobile/test/design_system_test.dart:159:      expect(magicNumberPatterns.any((pattern) => pattern.hasMatch(probe)), isTrue);<br>mobile/test/chat_turn_test.dart:385:    testWidgets('text scale 2.0 on a 320 dp screen does not overflow', (tester) async {<br>mobile/test/chat_turn_test.dart:419:    testWidgets('every interactive target here is at least 48 dp and labelled',` | Confirmed |
| P11 | There is no server-side speech or TTS code; both features can stay client-only. | `grep -rniE '\bspeech\b\|text_to_speech\|\btts\b' src/cortex --include='*.py'` | `NO MATCH: speech/text_to_speech/tts words in src/cortex/**/*.py` | Confirmed |
| P12 | Voice was explicitly out of scope for the first mobile ticket. | `grep -n 'voice' docs/specs/mobile-app.md` | `346:- iOS, push notifications, voice, local caching of history, the minions admin surface — out of` | Confirmed |
| P13 | The pre-change mobile baseline is green with 122 tests. | `cd mobile && flutter test --reporter compact 2>&1 \| tr '\r' '\n' \| tail -1` | `00:21 +122: All tests passed!` | Confirmed |

## Implementation decisions

### Platform shape (L-010)

Three shapes were compared for the Android side:

1. **In-tree Android bridge behind Dart interfaces (chosen).** `VoiceRecognizer` and `Speaker` are
   narrow Dart interfaces in `mobile/lib/src/platform/voice.dart`; the real adapter calls a
   dedicated Kotlin bridge (registered from `MainActivity`, beside the haptics channel) wrapping
   Android's `SpeechRecognizer` and `TextToSpeech`. No new Dart package is added. This follows
   the existing `Haptics` precedent (P4), keeps the dependency list in ADR-0032 intact and gives
   full control over availability, locale checks, partial results, permission denial and stop.
2. **Two third-party Flutter plugins (`speech_to_text`, `flutter_tts`).** Rejected: it adds two
   dependencies and lock-file churn for a narrow device surface, brings their own permission and
   lifecycle policies, and still needs the same Dart seam for tests. The app's own precedent for
   a missing platform answer is a small in-tree channel, not a plugin.
3. **Android `RecognizerIntent` via an activity result.** Rejected: it cannot stream partial
   results into the field or offer an in-place stop control, which the issue asks for.

The bridge returns typed results/events and never lets a `PlatformException`, missing plugin or
native failure escape the seam; every failure maps to a user-visible notice. The Dart seam and
providers are the contract phase 5 designs; tests replace them with fakes exactly as
`hapticsProvider` is overridden in `mascot_test.dart`.

### Android permissions and manifest

- Add `<uses-permission android:name="android.permission.RECORD_AUDIO"/>`.
- Add package-visibility `<queries>` for `android.speech.RecognitionService` and
  `android.intent.action.TTS_SERVICE` (Android 11+ visibility for recognition and TTS engines).
- Ask for the microphone permission only when the user taps the microphone; denial produces a
  notice ("Microphone permission is needed for voice input") and no start. Never request at app
  launch or while pairing. TTS needs no runtime permission.
- `INTERNET` and the existing `PROCESS_TEXT` query stay unchanged; no other permission is added.

### Locale

- Resolve the voice language from the **device locale**, not the app UI strings (P5; the issue
  notes the UI is English today while the owner speaks Italian). Accepted languages: Italian
  (`it`, matched to the engine's `it-IT`/`it-*` supported locale) and English (`en`, matched to
  `en-US`/`en-GB`/`en-*`).
- If the device language is neither, prefer English then Italian. If no locale in the chosen
  language is supported, treat it as unavailable and show a notice; never silently recognize in
  a different language.
- The same English/Italian resolver is used for TTS; if the engine lacks a matching language,
  read-aloud reports unavailable rather than speaking with a wrong-language voice.
- UI strings added by this feature are English, matching the existing app; translating the UI is
  not part of this ticket. English and Italian cover speech recognition and TTS locales.

### Dictation behaviour

- Starting takes a snapshot `prefix` of the composer text and inserts the transcript after it,
  with one separating space when `prefix` is non-empty and does not already end in whitespace.
  Partial results replace only the dictated tail; a final result stays in the field.
- A stopped or completed dictation keeps the transcript for review and editing. An empty or
  failed dictation restores the field exactly as it was before dictation started.
- A manual edit during listening stops dictation and keeps the edited text; no later partial or
  final result overwrites it.
- **Never auto-sent.** Only the existing Send action calls `ChatController.send`; dictation
  updates the `TextEditingController` only. Tapping Send while listening stops dictation and
  sends the composer text as the user's explicit action.
- One dictation at a time. Leaving the chat, clearing the conversation or disposing the screen
  cancels listening and restores the pre-dictation text if nothing was committed.
- While a turn is streaming the composer stays usable for composing/dictating, while Send keeps
  its existing `chat.canSend` gate.
- Unavailable/error notices are inline (composer area / existing banner components), do not
  block typing and never throw.

### Read-aloud behaviour

- Show the read-aloud control on every assistant turn whose status is `complete` and whose answer
  text is non-empty, including reopened history turns (P7); never on `streaming`,
  `awaitingAnswer`, `incomplete`, `failed` or `disconnected` turns.
- Speak only the answer text: concatenate the turn's `TextPart`s in order and strip markdown
  markers through the existing parser to plain text. Never speak reasoning (`Turn.reasoning`),
  tool output, error text, notes or the `done` footer metadata.
- **No auto-play** on turn completion, history load, app resume or screen open; playback starts
  only on an explicit tap. No auto-read preference is stored or added by this ticket.
- While speaking, the same control becomes Stop; stopping is immediate. Only one utterance plays
  at a time: starting another stops the current one, and a new turn, clearing the conversation,
  leaving the chat or disposing stops playback.
- Starting dictation stops read-aloud; starting read-aloud stops dictation (keeping any transcript
  already in the field), so the microphone does not hear the speaker.
- Missing engine, failed initialisation or unsupported language shows an inline notice and does
  not attempt playback; failures never throw into the widget tree.

### UI and design-system rules

- Controls live in the existing Composer and TurnView surfaces; no new screen, route, navigation
  destination or modal. Phase 2 refines the mockup; phase 5 wires the widgets.
- Every control meets the 48 dp touch target, has a semantics label/tooltip (e.g. "Voice input",
  "Stop dictation", "Read aloud", "Stop reading aloud") and uses `CortexSpace`/`CortexSize`/
  `CortexColors` tokens, with no raw construction numbers (P10).
- No stored data, no new preference, no persistent voice history; the transcript exists only in
  the composer and is sent only as an ordinary chat message on Send.
- No server change: no endpoint, route, schema or SSE frame is added; `CortexApi` is untouched
  (P11). Audio is handled by the device's installed Android recognizer/TTS; the app neither
  records audio to disk nor uploads audio to Cortex.

## Testing decisions

Good tests assert user-visible behaviour through the injected seams, not private methods or
platform channels: widget tests override the recognizer/speaker providers with fakes, and pure
helpers are unit-tested.

- **Pure unit tests:** device-locale resolution (Italian, English, fallback, unsupported),
  transcript splicing with/without existing text and whitespace, and plain-answer extraction
  (multiple text parts, markdown stripped, reasoning excluded).
- **Widget tests with fakes (new `VoiceRecognizer`/`Speaker` doubles in `test/support/fakes.dart`):**
  mic appears and starts dictation; partial results update the field preserving existing text;
  final text stays and `FakeCortexApi.sentMessages` stays empty until Send; Send stops dictation
  and sends the composed text once; stop keeps the transcript; manual edit stops dictation and is
  kept; empty/failed dictation restores the prefix; unavailable locale/recognizer and denied
  permission show notices and leave the composer usable; dictation works while streaming with
  Send disabled as before; read-aloud control appears only on complete turns with answer text,
  including history turns, and not on streaming/awaiting/failed/incomplete turns; tapping speaks
  plain answer text; no playback on turn completion; Stop stops; one utterance at a time; a new
  turn/leave/dispose stops playback; TTS unavailable shows a notice; dictation and read-aloud
  stop each other.
- **Design/accessibility tests:** new controls are 48 dp or larger, carry semantics labels, and
  the chat screen at text scale 2.0 on 320 dp does not overflow; the existing no-magic-numbers
  scan covers new widget files automatically. Prior art: `chat_turn_test.dart`,
  `mascot_test.dart` (Haptics seam/provider override), `design_system_test.dart`, and
  `test/support/fakes.dart`.
- **Gates:** unchanged — `flutter analyze`, `flutter test`, `flutter build apk --release` (P9).
  The Kotlin bridge is compiled by the APK build; no device instrumentation test is added in
  this environment, so live Android behaviour is a declared residual risk.

## Out of scope

- iOS, wake-word/hotword, background listening and voice commands.
- Any server-side speech recognition or TTS service, new API route, stream frame or server
  storage of audio/transcripts.
- Streaming TTS while an answer is still arriving; auto-play/auto-read preference; choosing a
  voice, speed or pitch; downloading TTS voice data.
- Localising the app UI strings beyond English, and speech/TTS languages beyond English and
  Italian (with the defined fallback).
- Recording, saving or exporting audio, dictation history, or transcript editing commands
  beyond the normal text field.
- Instrumentation/emulator tests on a physical Android device.

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Dictation` | yes — one recognizer session from tap to final/stop/failure/unavailable | required, see [Dictation](#dictation) |
| `Read-aloud` | yes — one utterance from tap to stop/completion/failure/unavailable | required, see [Read-aloud](#read-aloud) |
| `Turn` | no — existing chat statuses (`streaming`, `awaitingAnswer`, `complete`, `incomplete`, `failed`, `disconnected`) are unchanged; this feature only reads `complete` to show the read-aloud control | — |

### Elements

As-built map; mirrors [`docs/models/mobile-voice.md`](../models/mobile-voice.md) § `Elements`.
All rows are `external` because the model checks read only the Python facts adapter; `Source`
points at the shipped file and line.

| ID | Kind | Code | Source |
|---|---|---|---|
| `ChatScreen` | external | `mobile/lib/src/ui/chat/chat_screen.dart` | `mobile/lib/src/ui/chat/chat_screen.dart:22` |
| `TurnView` | external | `mobile/lib/src/ui/chat/turn_view.dart` | `mobile/lib/src/ui/chat/turn_view.dart:18` |
| `ChatController` | external | `mobile/lib/src/state/chat_controller.dart` | `mobile/lib/src/state/chat_controller.dart:23` |
| `Turn` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:184` |
| `TextPart` | external | `mobile/lib/src/state/chat_state.dart` | `mobile/lib/src/state/chat_state.dart:45` |
| `Haptics` | external | `mobile/lib/src/platform/haptics.dart` | `mobile/lib/src/platform/haptics.dart:76` |
| `VoiceRecognizer` | external | `mobile/lib/src/platform/voice.dart` | `mobile/lib/src/platform/voice.dart:72` |
| `Speaker` | external | `mobile/lib/src/platform/voice.dart` | `mobile/lib/src/platform/voice.dart:106` |
| `VoiceController` | external | `mobile/lib/src/state/voice_controller.dart` | `mobile/lib/src/state/voice_controller.dart:50` |
| `voiceProvider` | external | `mobile/lib/src/state/voice_controller.dart` | `mobile/lib/src/state/voice_controller.dart:47` (declared beside the controller per design) |
| `markdownToPlainText` | external | `mobile/lib/src/ui/chat/markdown.dart` | `mobile/lib/src/ui/chat/markdown.dart:126` |
| `VoiceBridge` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/VoiceBridge.kt:27` |
| `MainActivity` | external | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:8` |
| `AndroidManifest` | external | `mobile/android/app/src/main/AndroidManifest.xml` | `mobile/android/app/src/main/AndroidManifest.xml:1` |
| `SpeechRecognizer` | external | `android.speech.SpeechRecognizer` | Android platform |
| `TextToSpeech` | external | `android.speech.TextToSpeech` | Android platform |

### Flow

Voice input:

```mermaid
flowchart LR
  User -->|tap mic| Composer[ChatScreen composer]
  Composer -->|resolve device locale it/en| Recognizer[VoiceRecognizer seam]
  Recognizer -->|no recognizer, denied permission or unsupported locale| Notice[Inline notice, composer unchanged]
  Recognizer -->|available| Listening[Listening]
  Listening -->|partial result| Field[Composer field = prefix + transcript]
  Listening -->|final result| Field
  Listening -->|tap mic to stop| Stop[Stop listening, keep transcript]
  Field -->|manual edit| Edit[Stop listening, keep edit]
  Stop --> Review[User reviews and edits]
  Field --> Review
  Review -->|tap Send only| Send[ChatController.send]
  Notice --> Review
```

Read-aloud:

```mermaid
flowchart LR
  Turn[Assistant turn status complete with answer text] -->|tap Read aloud| Speaker[Speaker seam]
  Speaker -->|engine missing, init failed or locale unsupported| Notice[Inline notice, no playback]
  Speaker -->|available| Speaking[Speaking plain answer text]
  Speaking -->|tap Stop| Stopped[Stopped, control back to Read aloud]
  Speaking -->|utterance completes| Done[Idle]
  Turn -->|streaming, awaitingAnswer, incomplete, failed or disconnected| Hidden[No read-aloud control]
```

### Sequence

Voice input, partial streaming and explicit send:

```mermaid
sequenceDiagram
  participant U as User
  participant C as Composer (ChatScreen)
  participant V as VoiceRecognizer seam
  participant A as Android SpeechRecognizer
  U->>C: tap mic
  C->>V: start(locale)
  V->>A: check permission, availability and supported locales
  alt unavailable / denied / locale unsupported
    A-->>V: reason
    V-->>C: failure(reason)
    C-->>U: inline notice, field unchanged
  else available
    V->>A: listen with partial results
    A-->>V: partial transcript
    V-->>C: partial(text)
    C-->>U: field = prefix + transcript (no send)
    A-->>V: final transcript
    V-->>C: final(text)
    U->>C: tap Send
    C->>C: stop dictation, send composer text
  end
```

Read-aloud of a finished answer:

```mermaid
sequenceDiagram
  participant U as User
  participant T as TurnView read-aloud control
  participant S as Speaker seam
  participant A as Android TextToSpeech
  U->>T: tap Read aloud on a complete turn
  T->>S: speak(plain answer text, locale)
  S->>A: setLanguage and speak
  alt engine or language unavailable
    A-->>S: unavailable
    S-->>T: failure(reason)
    T-->>U: inline notice, no playback
  else available
    A-->>S: utterance progress / completion
    S-->>T: speaking / done
    T-->>U: Stop control while speaking
    U->>T: tap Stop or utterance completes
    T->>S: stop()
    S->>A: stop()
    A-->>S: stopped
    S-->>T: idle
  end
```

### State machines

### Dictation

```mermaid
stateDiagram-v2
  %% Dictation
  [*] --> Idle
  Idle --> Checking : tapMic()
  Checking --> Listening : available and permission granted
  Checking --> Unavailable : no recognizer or locale unsupported or permission denied
  Listening --> Listening : partial(transcript) / field shows prefix + transcript
  Listening --> Stopping : stopRequested()
  Stopping --> Finished : final(transcript)
  Listening --> Finished : final(transcript)
  Listening --> Failed : error()
  Stopping --> Failed : error()
  Listening --> Idle : manualEdit() or cancel() / keep edit or restore prefix
  Finished --> Idle : dismiss() or nextAction() / transcript stays in field
  Failed --> Idle : dismiss() or nextTap() / restore prefix
  Unavailable --> Idle : dismiss()
```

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

## Tickets

One ticket, matching the approved review level (`Tickets: 1`): voice input and read-aloud share the
same Android voice bridge and injected Dart seam, and one feature demo exercises both sides
(dictate/review/send, then tap Read aloud and stop). Published as sub-issue #269 of #253, labelled
`ready-for-agent`.

- #269 — Android: voice input in the composer and read-aloud answers. Blocked by: none. Covers the
  composer microphone with partial/final transcript and explicit Send, Android permission and
  manifest queries, English/Italian device locale resolution with graceful notices, read-aloud on
  complete turns with Stop and no auto-play, the injected `VoiceRecognizer`/`Speaker` seam with
  fakes, and unit/widget/design tests; no server change.

## Design answers

nessuna domanda aperta — l'issue #253 e il piano approvato fissano ambito e vincoli; tutte le
scelte di design restano dentro il piano approvato e sono registrate in questa spec (L-007).
## Traceability

The acceptance criteria are pinned at the app seam by the Dart suite
(`mobile/test/voice_test.dart`, `mobile/test/markdown_test.dart`), which the `mobile` CI job
runs with `flutter test`. The workflow harness's `check_traceability.py` guard (not vendored in
this repository) resolves Python test nodeids only, so the resolvable check named in each row is
the Python contract test in `tests/unit/test_mobile_voice_contract.py`: it reads this table and
asserts that every Dart test named here exists as a `testWidgets(...)`/`test(...)` in the file
named beside it, and that CI runs `flutter test` on the mobile suite. AC-3, AC-9 and AC-10 are
also verified directly in Python, where the Android manifest, the Kotlin/Dart channel and
permission contract, the dependency set and the absence of server voice code can be read from
the repository files (no Dart test can read the Kotlin source or the server tree).

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-1]` | `mobile/test/voice_test.dart` — "the mic starts dictation and partial text updates the field preserving the prefix"; `mobile/test/voice_test.dart` — "a final transcript stays in the field until Send and Send sends once"; `mobile/test/voice_test.dart` — "tapping Stop keeps the transcript" | — |
| AC-2 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-2]` | `mobile/test/voice_test.dart` — "a manual edit cancels dictation and keeps the edit"; `mobile/test/voice_test.dart` — "an empty or failed dictation restores the prefix"; `mobile/test/voice_test.dart` — "dictation works while streaming and Send stays gated" | — |
| AC-3 | `tests/unit/test_mobile_voice_contract.py::test_manifest_declares_record_audio_and_voice_queries`, `tests/unit/test_mobile_voice_contract.py::test_permission_is_requested_only_from_the_mic_start_path`, `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-3]` | `mobile/test/voice_test.dart` — "no recognizer shows a notice and leaves the composer usable"; `mobile/test/voice_test.dart` — "permission denied shows a notice and leaves the composer usable"; `mobile/test/voice_test.dart` — "unsupported locale shows a notice after trying fallbacks" | — |
| AC-4 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-4]` | `mobile/test/voice_test.dart` — "Italian device locale recognizes Italian and English recognizes English"; `mobile/test/voice_test.dart` — "other device locales fall back English then Italian"; `mobile/test/voice_test.dart` — "voiceLanguageOrder follows Italian, English and fallback order" | — |
| AC-5 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-5]` | `mobile/test/voice_test.dart` — "read aloud appears only on complete turns with answer text including history"; `mobile/test/voice_test.dart` — "read aloud never plays on its own when a turn completes" | — |
| AC-6 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-6]` | `mobile/test/voice_test.dart` — "tapping read aloud speaks only the plain answer text"; `mobile/test/voice_test.dart` — "Stop silences read aloud and returns the control"; `mobile/test/voice_test.dart` — "only one utterance plays at a time"; `mobile/test/voice_test.dart` — "a new turn or clear stops read aloud"; `mobile/test/voice_test.dart` — "leaving or disposing the chat stops read aloud"; `mobile/test/voice_test.dart` — "dictation and read aloud stop each other"; `mobile/test/markdown_test.dart` — "markdownToPlainText strips markers and keeps the words" | — |
| AC-7 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-7]` | `mobile/test/voice_test.dart` — "missing TTS engine shows a notice and does not speak"; `mobile/test/voice_test.dart` — "unsupported TTS language shows a notice and does not speak" | — |
| AC-8 | `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-8]` | `mobile/test/voice_test.dart` — "voice controls are at least 48 dp with semantics labels"; `mobile/test/voice_test.dart` — "voice controls fit at 320 dp and text scale 2.0" | — |
| AC-9 | `tests/unit/test_mobile_voice_contract.py::test_voice_channel_contract_agrees_between_kotlin_and_dart`, `tests/unit/test_mobile_voice_contract.py::test_mobile_ci_runs_analyze_test_and_build_apk`, `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-9]` | `mobile/test/voice_test.dart` — "voiceLanguageOrder follows Italian, English and fallback order"; `mobile/test/voice_test.dart` — "composeDictationText keeps the prefix and joins with one space"; `mobile/test/voice_test.dart` — "voiceFailureMessage names every failure reason" | — |
| AC-10 | `tests/unit/test_mobile_voice_contract.py::test_no_server_voice_route_or_new_dart_dependency`, `tests/unit/test_mobile_voice_contract.py::test_manifest_declares_record_audio_and_voice_queries`, `tests/unit/test_mobile_voice_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-10]` | - | — |

No `N-n` row is referenced: phase 3 is skipped by the approved plan, so the spec carries no
`### System invariants` table; the design's contracts and their exits are the phase-5 artefact
(`docs/design/mobile-voice.md`).

## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" | sha256:fb661954575badf1ada0efa17fc140693bfe5ddf31501c7ecdf745ab4f731dda | sig:agjclDEHL+eFB4O40AvdrNtu3JDJNEl5pfSWzpq1ms1Ie2J9ZnEHmxiuHRaUXtwJW6+pejWrMt9oHagoOHqKAg== |

## Delivery

- #269 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/276 · Model: docs/models/mobile-voice.md · Mutation: n/a — waived at review level med
