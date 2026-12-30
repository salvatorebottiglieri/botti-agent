---
feature: mobile-app
repo: salvatorebottiglieri/botti-agent
branch: feat-236-mobile-app
tracker: #236
---

# The Android client: the agent's events, made visible

> Tracker: issue #236. Decision: [ADR-0032](../adr/0032-flutter-mobile-client.md).

## Problem Statement

Cortex has one client shape: the CLI and the static page under
`src/cortex/api/static/`. Neither can be in a pocket, and the interesting part of a turn —
the `thinking` placeholder, the tool calls between text runs, the consent request that halts
the loop — is either absent or flattened. The API already carries all of it:
`POST /chat/stream` speaks the loop's own event names, and `/sessions`, `/goals`, `/health`
are enough for a real client.

## Solution

A Flutter app in `mobile/` (package `cortex_mobile`), Android only, that consumes the shipped API.
It adds no route of its own and owns no server state; since #251 it consumes the server's
`GET /chat/stream/resume` contract and the `id:` / opening `turn` frame added by ADR-0035. One
turn of the loop is rendered as a sequence of parts, and the three halting interactions
(`ask_user`, `consent_requested`, `error`) are frozen cards inside the conversation whose answers
are sent as the next message on the same session. Sessions and the opened conversations are also
kept on the device as a read model for offline viewing.

## Sources of truth

| Fact | Home |
|---|---|
| The wire contract (event names, field renames, ordering) | [`agentic-loop.md`](agentic-loop.md) § "The event stream", "Stream vs drain", "Flows" |
| The resume wire contract (`id: <seq>`, the `turn` frame, `GET /chat/stream/resume`) | [ADR-0035](../adr/0035-turn-resume-contract.md) and `src/cortex/execution/turns.py` |
| The consent labels and the parser that reads them | `src/cortex/shared/access.py` (`CONSENT_OPTIONS`, `parse_consent_reply`) |
| The API shapes | `src/cortex/api/routes/*.py` and `src/cortex/api/schemas.py` |
| The design system's values | `mobile/lib/design/tokens.dart` (this document names the rules, not the numbers) |
| What an answer's markdown renders to | `src/cortex/api/static/index.html` (`renderMarkdown`) for the web's subset; `mobile/lib/src/ui/chat/markdown.dart` for the app's |
| The token in device storage | `mobile/lib/src/storage/pairing_store.dart` |
| The device history cache | `mobile/lib/src/state/history_cache.dart` |

## What the app is

- Flutter stable, Dart 3, `minSdk 24`, `compileSdk`/`targetSdk` 36, Android only.
- Dependencies: `http`, `flutter_riverpod`, `flutter_secure_storage`, `shared_preferences`,
  `url_launcher` (links out to the system browser).
  No code generation, no third-party UI kit.
- Four surfaces behind one navigation bar: Chat, Sessions, Goals, Status.
- Dark is the default theme; light is composed from the same token roles and is reachable
  from the Status screen. The choice is persisted on the phone (`cortex.theme_mode`) and
  restored before the first frame (see *Status, appearance and health history*).
- Edge-to-edge (`SystemUiMode.edgeToEdge`, every screen inside a `SafeArea`), predictive back
  (`android:enableOnBackInvokedCallback="true"`), and the only permissions are `INTERNET`,
  `RECORD_AUDIO` (microphone permission, requested only on a mic tap; see *Voice input and
  read-aloud*) and `POST_NOTIFICATIONS` (needed on Android 13+ for local notifications; see
  [`mobile-notifications.md`](mobile-notifications.md)).
- Two ways in: the launcher, and Android's share sheet for `text/plain` (see *Share entry*).
- No host and no token in the build. Every network call is a consequence of something the
  user did, except `GET /health` (see *Presence*).

## Pairing

First launch shows one screen: base URL and token.

| Step | Behaviour |
|---|---|
| URL validation | A scheme is optional; only `http` and `https` are accepted; a host is required. Stored without a trailing slash. |
| Token validation | Non-empty. The app does not inspect the `ctx_` prefix. |
| Test connection | `GET /health` with the entered values through a throwaway client; each component is listed with its status and latency, plus the server version. A failed test shows the error and pairs nothing. |
| Save | The URL goes to shared preferences (`cortex.base_url`), the token to `flutter_secure_storage` (`cortex.token`, keystore-backed by the plugin on Android). |
| Unpair | Status → Unpair (confirmed) removes both keys and every `cortex.cache.*` key (the `cortex.theme_mode` preference is kept), clears the open conversation and the component health history. |

The health route takes no token; the client sends it anyway, so one header rule covers every
call. Testing a candidate pairing never mutates the paired one.

Cleartext traffic is allowed (`android:usesCleartextTraffic="true"`) because a Cortex on a home
network is usually `http`. The token therefore travels unencrypted on that network; the app does
not hide this, and `https` is the recommendation for anything but a loopback/LAN setup.

## API client

`HttpCortexApi` implements the `CortexApi` interface; `http.Client` is injected, so tests run
the client against `MockClient` and widget tests against a fake. Base URL normalisation:
a missing scheme becomes `https`, `http://host:8000/` and `http://host:8000` are the same URI,
and a path prefix (`https://host/cortex`) is preserved.

| Call | Route | Used by |
|---|---|---|
| health | `GET /health` | pairing test, Status, app resume |
| create session | `POST /sessions` | first send, New session |
| list sessions | `GET /sessions?limit=20` | Sessions |
| open session | `GET /sessions/{id}?limit=50` | Sessions → Chat |
| end session | `POST /sessions/{id}/end` | Chat menu, Sessions |
| resume session | `POST /sessions/{id}/resume` | Chat menu, Sessions (idle only) |
| list goals | `GET /goals` | Goals |
| get goal | `GET /goals/{id}` | Goal detail, polled |
| create goal | `POST /goals` | New goal sheet |
| turn | `POST /chat/stream` | Chat |
| resume turn | `GET /chat/stream/resume?session_id=&turn_id=&after=` | Reconnect, app resume, opening a cached cut session |
| list minions | `GET /admin/minions` | Minions list |
| get minion | `GET /admin/minions/{id}` | Minion detail |

`GET /goals/{id}` answers `GoalResponse` while the goal runs and `GoalResultResponse` once it
ends. The route returns a union; the client tells the shapes apart by the presence of
`goal_id` and maps both to one `Goal` type.

The app creates its session explicitly (`POST /sessions`) before the first message. The `done`
frame carries `final_message`, `tool_calls` and `iterations` — not the session id — so a client
that lets the server create the session on the fly could not continue it or link it to
`/sessions`. This is a consequence of the shipped contract, not a request for a new endpoint.

A non-2xx answer is a `CortexApiException` carrying the HTTP status, the server's `code` and
its `detail` text (FastAPI nests both under `detail`). A transport failure has no status.
Session-not-found is an HTTP 404 *before* the stream starts, and the app surfaces it as an
error part on the turn.

## SSE parsing rules

`SseParser` (`mobile/lib/src/api/sse.dart`) is pure Dart with no Flutter import, fed one text
chunk at a time:

- `\n`, `\r\n` and a bare `\r` all end a line. A `\r` at the end of a chunk is held until the
  next chunk, because it may be the first half of a `\r\n`.
- A blank line dispatches the pending frame. `event:`, `data:` and `id:` are the only fields
  read; `retry:` and unknown fields are ignored; a line starting with `:` is a comment.
- Multi-line `data:` values are joined with `\n` before dispatch.
- A frame with no `data:` line is not dispatched — which is also how a chunk cut mid-field-name
  ends silently.
- `close()`, at end of body, flushes a complete trailing line and a trailing frame that arrived
  without its blank line, and drops half a line. This is what makes "a stream that ends without
  `done`" observable instead of invisible.
- Unknown `event:` names and frames whose `data` is not a JSON object are ignored, not fatal:
  a newer server must not break an older app, and one malformed frame must not end a turn.

`decodeTurnEvent` maps the nine wire names (including the opening `turn` frame) to typed events. `done`'s two renamed fields
(`final_message`, `tool_calls`) are the only field translation in the app; every other field
keeps its wire name (`tool_name`, `tool_call_id`, `execution_time_ms`, `success`, `output`,
`error`, `code`, `options`, `question`, `iterations`).

## Turning events into a turn

A `Turn` is a user message plus a list of parts, in arrival order.

| Event | Effect on the turn |
|---|---|
| `turn` | Records the server's `turn_id` on the turn (needed to resume) and the session it belongs to. |
| `thinking` | `thinking = true`; the thinking state is shown where the answer will be. No part is added, so no empty bubble. |
| `text` | Appends to the last part when it is a text run, else starts a new run. Clears `thinking`. |
| `tool_start` | Appends an unresolved tool card (name, call id, start time). |
| `tool_done` | Resolves the card with the matching call id — else the last unresolved card — with success, output/error and the server's `execution_time_ms`, falling back to the app's own stopwatch. |
| `ask_user` | Appends a frozen question card with its options; status becomes `awaitingAnswer`. |
| `consent_requested` | Appends a frozen consent card (tool name, call id, question); status becomes `awaitingAnswer`. |
| `done` | Records `iterations`, `tool_calls` and the final message. Status becomes `complete`, except for a turn that halted on a question, which stays `awaitingAnswer`. A non-streaming answer (`stream: false`) arrives only here, so a `done` with text and no text run is rendered as one. |
| `error` | Appends an error card with the code and the text; status becomes `failed`; the subscription is cancelled. |

| Status | Reached by | Composer |
|---|---|---|
| `streaming` | the turn started | disabled |
| `awaitingAnswer` | `ask_user`, `consent_requested` | enabled |
| `complete` | `done` | enabled |
| `incomplete` | the stream ended without `done` | enabled, with the note |
| `failed` | an `error` frame, or a non-2xx answer before the stream | enabled, with Retry |
| `disconnected` | a transport failure mid-stream | enabled, with the banner's Reconnect |
| `resuming` | Reconnect / app resume / opening a cached cut session, before the first replayed frame | disabled, with the resuming banner |

The model's reasoning arrives inline as one `thinking…answer` block inside the text — the
server normalises a provider's out-of-band reasoning into the content, in the deltas and in
done's `final_message` alike. `ThinkSplitter` (`mobile/lib/src/api/think.dart`) splits it out
one delta at a time, holding back a tail that could still complete a tag so no markup reaches
the answer; `Turn.reasoning` holds the result behind a per-turn `ReasoningBlock`, closed by
default, breathing while it still arrives and still under reduced motion. A reopened session
reconstructs the same turn shape from the stored rows: `ChatState.fromConversation` groups every
stored message between one user message and the next into that user's `Turn`, creates one
`ToolPart` per assistant `tool_calls` entry in stored order (tool name, call id, arguments and
start time) and matches each `tool_result` to its card by `tool_call_id` (legacy rows without an
id pair in stored order), resolving `success` + output or, when the stored content starts with
the loop's `Error: ` prefix, failure + error; a `tool_result` never renders as a plain text bubble, an
orphan result is dropped and a call with no result stays an unresolved card. The
final assistant text is split by the same `ThinkText` rule into the turn's reasoning and its
answer `TextPart` on the same user turn, and a block in `final_message` replaces the streamed
reasoning — the stream may have been cut short.

`ToolPart`, `AskUserPart`, `ConsentPart` and `ErrorPart` are immutable and replaced by id, so
each row keeps its widget and its `State`: a `tool_done` resolves that card and does not
recreate the others. Each card is wrapped in a `RepaintBoundary` and enters once with a spring
(`CortexEnterOnce`), never again on update.

## The answer, rendered

The model writes markdown, so every text run draws as markdown — the same subset the web client
renders (`renderMarkdown` in `src/cortex/api/static/index.html`), so the two clients agree on what
an answer looks like.

Two files, one seam: `mobile/lib/src/ui/chat/markdown.dart` turns text into blocks of inline spans
and never throws (`parseMarkdown` is pure — a stream's every prefix is valid input);
`mobile/lib/src/ui/chat/markdown_view.dart` draws them with the design system's type, colour and
spacing. `TextRun` is just `MarkdownText(text: part.text, caret: streaming)`.

| Block | Written as | Drawn as |
|---|---|---|
| paragraph | plain lines, blank line between | body text; the author's single newline is a line break |
| heading | `#` to `###` | `titleLarge`, `titleMedium`, `labelLarge`; `####` stays a paragraph, as on the web |
| list | `- `/`* ` or `1. ` | a marker column (`•` or the number) and the item text |
| quote | `> ` | a `bodyMedium` block behind a quote-bar rule |
| code | ```` ```lang ```` … ```` ``` ```` | its own `surfaceRaised` surface, `mono` type, verbatim content |

| Inline | Written as | Drawn as |
|---|---|---|
| code | `` `code` `` | `mono`, on `surfaceRaised`; never parsed for emphasis or links inside |
| strong / emphasis | `**x**` / `*x*` | `semibold` / italic |
| link | `[label](url)` | `accentStrong`, underlined, tap opens the system browser |

Code blocks scroll horizontally and are selectable: a long line is never wrapped mid-token, and
the block does not drag the page's scroll with it. A long word in prose wraps inside the bubble.

Links go through `url_launcher` in `LaunchMode.externalApplication` — the app opens a browser, it
never puts one inside itself. Only `http`, `https` and `mailto` become targets; any other scheme
(or a malformed URL) is drawn as the label alone, so a `javascript:` URL in a model's answer
cannot become something tappable. An inline link is the one interactive target below 48 dp: it is
text inside a paragraph, and the alternative — a full-height row per link — would break the
paragraph.

There is no markdown package. The subset is ~150 lines of pure Dart, while a renderer would bring
its own style sheet, its own inline rules and a tree of dependencies, and the app would then fight
it to stay inside the tokens; `test/design_system_test.dart` already scans the widget for raw
numbers. `url_launcher` is the one addition, and it is a platform plugin, not a UI kit.

Streaming is the awkward case, and it is handled rather than avoided:

- The parse is memoised against the text it came from, per run, so a delta that lands in the open
  run does not re-parse the earlier runs of the turn.
- An unterminated fence is code to the end of the text; an unterminated `**`, `*` or backtick stays
  literal text. Neither throws, and neither makes markers flash in and out.
- The caret is the last thing drawn: inline after a paragraph's last line, under a code block.
- Each part keeps its key, state and `RepaintBoundary`, so the growing run is the only thing that
  repaints.

## The answer-label rule

`consent_requested` halts the loop, and the answer is the **next chat message**, parsed by
`cortex.shared.access.parse_consent_reply`. The app therefore sends the label the card shows,
verbatim: `consentOptions` mirrors `CONSENT_OPTIONS` in `src/cortex/shared/access.py` in order
(`approve`, `approve for this session`, `deny`). `test/consent_options_test.dart` reads the
Python module at test time and fails if the two lists differ, so no prettified, capitalised or
reordered variant can reach the server. After an answer the card is marked answered and its
chips stop accepting taps; it is never removed and never a modal.

`ask_user` works the same way: its options are chips with the exact suggested labels, and the
composer stays active so a free-text answer is possible (the question card says so).

## State model

Riverpod providers, one owner per concern:

| Provider | Owns |
|---|---|
| `pairingStoreProvider` | the storage seam (`DevicePairingStore` in the app, a map in tests) |
| `themeStoreProvider` | the theme preference seam (`DeviceThemeStore` over `cortex.theme_mode` in the app, `MemoryThemeStore` in tests and when storage is unavailable) |
| `historyCacheProvider` | the device history-cache seam (`SharedPreferencesHistoryCache` in the app, a map in tests) |
| `pairingProvider` | load/save/unpair; the app's paired-or-not decision |
| `launchSourceProvider` | the `cortex/launch` seam (`LaunchSource`; `SystemLaunchSource` in the app, a fake in tests) |
| `widgetBridgeProvider` | the `cortex/widget` seam (`WidgetBridge`; `SystemWidgetBridge` in the app, a fake in tests) |
| `cortexApiProvider` | the client, built from the pairing; overridden by a fake in widget tests |
| `connectionTesterProvider` | the pairing test's throwaway `/health` call |
| `healthProvider` | the last `/health` answer |
| `healthHistoryProvider` | the in-memory last-12 per-component `/health` sample history: recorded on successful answers, cleared on pairing save/unpair |
| `sessionsProvider` | the session list and the end/resume mutations |
| `goalsProvider` | the goal list and creation |
| `goalDetailProvider` | one goal, polled while its screen is open |
| `minionsProvider` | the registered-minions list and its manual refresh |
| `minionDetailProvider` | one minion's detail, no polling |
| `chatProvider` | the session, the turns, the stream subscription |
| `hapticsProvider` | the platform haptics gate |
| `sharePlatformProvider` | the share platform seam (`cortex/share` in the app, a fake in widget tests) |
| `pendingShareProvider` | the one pending share: `drain()` writes it, `take()` hands it over once |
| `voiceRecognizerProvider` | the speech recognition seam (`cortex/voice/recognizer` in the app, a fake in widget tests) |
| `speakerProvider` | the text-to-speech seam (`cortex/voice/speaker` in the app, a fake in widget tests) |
| `voiceProvider` | dictation phase, composer edits, read-aloud turn id and inline notices |
| `tabProvider` | the selected tab |
| `launchControllerProvider` | consumes the launch intent once, routes shortcut/openTab ids to `tabProvider`, holds the pending tab while unpaired |
| `widgetPresenceControllerProvider` | publishes pairing base URL, `presenceState(chatProvider)` and `healthProvider` results to the widget bridge |
| `themeModeProvider` | dark (default) or light, restored at bootstrap from `cortex.theme_mode` and written back on change |

`ChatController` owns the one stream subscription for the open turn; a new turn cancels the
previous one. It never uses `ref` inside `dispose` (a screen-captured notifier does the
teardown), and the goal poll is stopped by the detail screen on the way out. `ShareIntake`
wraps the app's home and drains `pendingShareProvider` at start and on resume; `ChatScreen` is
the only consumer (`take()`), the pairing screen only watches it.

Goal progress: `GoalDetailScreen` polls `GET /goals/{id}` every 2 s while the goal is open and
still running, and stops on the first terminal status or when the screen closes. There is no
websocket.

## Status, appearance and health history

Status shows the last `/health` answer per component and keeps a bounded history of the checks
the phone already saw (#255, spec [`mobile-theme-health.md`](mobile-theme-health.md)).

| Concern | Behaviour |
|---|---|
| Theme choice | The Appearance switch sets dark or light and writes `cortex.theme_mode` (`dark` / `light`) through the same `SharedPreferences` instance as `cortex.base_url`. `main.dart` reads it synchronously at bootstrap before `runApp`, so the first frame is already in the chosen theme; a missing key, unknown value or unavailable storage resolves dark, and a failed write keeps the in-memory choice. Unpairing removes only `cortex.base_url` and `cortex.token`, so the chosen theme survives. |
| System overlay | Status-bar and navigation-bar icon brightness follows the active theme (dark icons on light, light icons on dark) from launch in `main.dart`, through `AppBarTheme.systemOverlayStyle`, and at runtime through the `AnnotatedRegion` wrapping `MaterialApp` in `CortexApp`. |
| Health history | Every successful `/health` answer (first build, pull-to-refresh, app resume) appends one sample per component (status, latency, observation time) to an in-memory history capped at the last 12 samples per component (`CortexHealthHistory.capacity`); nothing is persisted across cold starts. A failed answer records nothing and keeps the samples already held while the existing error card shows. Pairing save and unpair clear the history so two servers never mix. |
| Caption | From the second sample onwards, `ComponentRow` adds one muted `labelSmall` caption from `trendCaption`: `stable <status> for N checks` or `last change: <from> → <to>, N checks ago`, plus ` · <duration> faster` / `slower` / `unchanged` (omitted when either sample has no server latency; a movement below `CortexHealthHistory.minLatencyDeltaMs = 0.5 ms` is `unchanged`). Spacing, colour and type come from design tokens only, and a long component name and caption wrap at 320 dp with 2.0× text scale without overflow. |

The static contract for the `cortex.theme_mode` key, the single-`SharedPreferences` bootstrap, dark
fallbacks, the 12-sample history bound and the caption tokens is
`tests/unit/test_mobile_theme_health_contract.py`, which also pins the Dart test names above.

## Design system

`mobile/lib/design/` holds every value a widget needs:

- `tokens.dart` — the colour ramp (`CortexColors`, a `ThemeExtension`, dark and light), spacing
  (`CortexSpace`), radii (`CortexRadius`), sizes (`CortexSize`: touch target, mascot diameters,
  modeless widths, the scroll-follow slop), elevation, motion durations and curves
  (`CortexMotion`), and the type scale (`CortexType`).
- `theme.dart` — the two `ThemeData`s and the `context.cortex` / `context.cortexText` accessors,
  built from those tokens; Material 3; 48 dp minimum button and tile heights.
- `mascot.dart` — the four states and the breathing widget.
- `components.dart` — card, section label, status dot, caret, empty state, banner, chip and the
  enter-once animation.

Rules, both enforced by `test/design_system_test.dart`:

- Every text role clears 4.5:1 against the canvas, the surface and the raised surface in both
  themes; so does `textPrimary` on the accent tint.
- No widget file outside `lib/design/` may carry a raw construction number: `EdgeInsets`,
  `SizedBox`, `Duration`, `fontSize`, `BorderRadius.circular`, `Icon(size:)`, `strokeWidth`,
  min/max sizes and wrap spacing are scanned. A named constant (a timeout, a poll interval)
  is not a magic number and is allowed beside the behaviour it times.

The mascot is the presence, not a logo. `idle` and `acting` use
`assets/cortex-mascot.png`; `thinking` and `error` use `assets/cortex-mascot-thinking.png`;
the state is carried by the ring colour (outline, accent, success, danger) and by the semantics
label ("Cortex is idle / thinking / using a tool / hit an error"). It breathes slowly
(3.8 s, ±3 % scale) except in `error`, which holds still, and it does not animate at all when
the platform asks for reduced motion. Both PNGs are downscaled to 1024 px on the long edge
(860 KB and 750 KB) and the test pins the dimension and the PNG signature.

Haptics: a mascot state change is one `lightImpact`. `Haptics` asks Android's
`View.isHapticFeedbackEnabled` over the `cortex/haptics` method channel (answered by
`MainActivity`), caches the answer for 5 s, refreshes on app resume, and fires nothing when the
setting is off or the channel is missing (tests, desktop). `test/mascot_test.dart` pins both
answers with a recording sink.

## Launcher shortcuts and home widget

Two Android home-screen surfaces expose the app's presence without adding a server endpoint
(#250, spec [`mobile-home-widget.md`](mobile-home-widget.md)).

| Surface | Contract |
|---|---|
| Launcher shortcuts | Three static shortcuts (`New chat`, `Goals`, `Status`) encode `cortex://tab/<chat\|goals\|status>` and open the existing `singleTop` `MainActivity` on the matching tab through the `cortex/launch` channel (`initialTab` once on cold start, `openTab` on `onNewIntent`). `tabs.dart` owns the id mapping; `LaunchController` holds a pending tab across an unpaired start and applies it once after pairing. `New chat` selects Chat only — it never creates a session or clears the conversation. |
| Presence widget | A native Kotlin `AppWidgetProvider`/`RemoteViews` renders from the app-internal `cortex_widget` SharedPreferences filled by Dart over the `cortex/widget` channel (`setPairing`, `setMascotState`, `setHealth`) and read by the widget. States: `Not paired`, `Not checked`, `Checking…`, `healthy` (success), `unhealthy`/`offline` (danger), with the mascot pose/ring from `MascotState`; tapping the body opens the app with the plain launcher intent, the 48 dp refresh control refreshes in place. `updatePeriodMillis = 0`: no timed poll; a refresh is one unauthenticated `GET <baseUrl>/health` (10 s timeout, single-flight, no retry, no `Authorization` header). Two disjoint health records (`app_health_*` from Dart, `widget_health_*` from the widget refresh) are rendered as the newer whole record by `checked_at`; unpair clears `base_url` and both records in one commit. |
| Token boundary | The widget path never reads `FlutterSecureStorage` or `FlutterSharedPreferences` and sends no token; the pairing token stays in the keystore under `cortex.token`. |
| Resources and tokens | The widget XML mirrors `CortexColors.dark` / `CortexSpace` / `CortexRadius` / `CortexType` and ships two 256 px copies of the mascot PNGs; shortcut labels live in string resources. |

## Share entry

Cortex appears in Android's share sheet for `text/plain` (#252, spec
[`mobile-share-intent.md`](mobile-share-intent.md)). The manifest puts an `ACTION_SEND` +
`CATEGORY_DEFAULT` + `text/plain` filter on `MainActivity`; `exported`, `launchMode="singleTop"`
and the empty `taskAffinity` are what they were, and the share path adds no permission.

| Step | Behaviour |
|---|---|
| Native | `MainActivity` keeps one pending share (`mimeType`, `text` from `intent.type` and `EXTRA_TEXT`), taken from the launch intent and replaced in `onNewIntent`; the `cortex/share` → `takeSharedContent` answer hands it over and clears it |
| Drain | `ShareIntake` (wrapping the app's home) drains `pendingShareProvider` at start and on every `AppLifecycleState.resumed`; a missing or failing channel is read as "no share" |
| Gate | `sharedTextOf` accepts only a `text/plain` mime type with non-blank text and returns it verbatim — no trimming, no `EXTRA_SUBJECT` |
| Prefill | `ChatScreen` takes the pending share into the composer: the text (replacing any draft), the cursor at the end, no focus and no keyboard, the Chat tab selected; nothing is sent |
| Conversation | An ended or idle session (where the screen shows a bar instead of the composer) clears on screen so the composer appears; no session is resumed or created until the user sends |
| Unpaired | The share stays pending and the pairing screen shows one info-tone `CortexBanner`: "The text you shared is waiting. Pair Cortex and it lands in your composer." Pairing then hands the text to the composer |
| Ignored | A body that is not `text/plain`, or is blank, leaves the composer and the app untouched |

Nothing in the share path calls `ChatController.send`: the Send button (or the keyboard's submit)
is the only thing that starts a turn. The Kotlin half has no Android test source set; it is pinned
from the repository files by `tests/unit/test_mobile_share_contract.py` and unverified on a device.

## Voice input and read-aloud

The composer can dictate a message and a completed answer can be read aloud, device-only and with
no server change (#253, ticket #269, spec [`mobile-voice.md`](mobile-voice.md)).

| Surface | Contract |
|---|---|
| Composer microphone | A 48 dp `Voice input` / `Stop dictation` control beside Send starts `VoiceController.startDictation(prefix)`; Android `SpeechRecognizer` partial results replace only the dictated tail through `composeDictationText`, a final result stays in the field, and Stop keeps the transcript. A manual edit stops dictation and keeps the edit; an empty or failed dictation restores the pre-dictation prefix; only Send calls `ChatController.send`, and dictation keeps working while a turn streams with Send gated by `chat.canSend` |
| Permission and manifest | `<uses-permission android:name="android.permission.RECORD_AUDIO"/>` is requested only when the user taps the microphone (`VoiceBridge.startDictation`, forwarded from `MainActivity.onRequestPermissionsResult`); denial, no recognizer and unsupported locale show an inline info banner and leave the composer usable. `<queries>` adds `android.speech.RecognitionService` and `android.intent.action.TTS_SERVICE`; `INTERNET` stays and no other permission is added |
| Language | The device locale picks Italian (`it-*`) or English (`en-*`); any other locale tries English then Italian (`voiceLanguageOrder`). An engine with no supported locale shows a `localeUnsupported` notice and never speaks or recognizes a different language. UI strings stay English |
| Read-aloud | Only `TurnStatus.complete` turns with non-empty answer text show the 48 dp `Read aloud` / `Stop reading aloud` control, including reopened history turns; nothing plays automatically. The spoken text is `markdownToPlainText(turn.answerMarkdown)` — the concatenated `TextPart` answer text with markdown markers stripped, never reasoning, tool output, errors or done metadata. One utterance at a time; Stop silences immediately; a new turn, clear, leaving or disposing stops playback; starting dictation stops speech and starting read-aloud cancels dictation keeping the field text. A missing engine or unsupported language shows an inline notice and attempts no playback |
| Seams and bridge | `VoiceRecognizer` and `Speaker` are injected Dart seams (`mobile/lib/src/platform/voice.dart`) over `cortex/voice/recognizer` + `/events` and `cortex/voice/speaker` + `/events`; `VoiceController` (`voiceProvider`) owns dictation phase, `ComposerEdit` revisions, the speaking turn id and notices. The Android half (`VoiceBridge.kt`, registered from `MainActivity`) wraps `SpeechRecognizer` and `TextToSpeech`, normalises every failure to a typed `VoiceFailureReason`, and never lets an exception escape; no Dart package and no server route, schema or SSE frame changes |

The Kotlin half has no Android instrumentation test in this environment: it is compiled by
`flutter build apk --release` and pinned from the repository files by
`tests/unit/test_mobile_voice_contract.py`; live recognition and synthesis stay unverified on a
device.

## Errors, offline, and what the app does not do

- **Saved state when offline.** The sessions list and the turns of the most recently opened
  sessions (up to three, including the open turn's parts and its stream cursor) are kept in
  `shared_preferences` under `cortex.cache.*` as one versioned JSON entry scoped to the pairing's
  `baseUrl`. Offline, both screens open to that state immediately, under the banner
  `Saved state · last synced HH:mm` carrying `cachedAt`; when the server answers, its truth
  replaces the cached state, the banner disappears and the cache is rewritten. An entry for
  another `baseUrl` or schema version, or a malformed payload, is ignored without an error, and
  the cache never contains the token or an auth header (the token stays in the keystore).
- **A 401 is a pairing problem.** It is named as such and points at Status; saved history is
  kept, never wiped.
- **A cut turn resumes, never resends.** A transport failure mid-stream keeps everything already
  rendered, marks the turn `disconnected`, and shows a banner. **Reconnect** (and the same
  attempt once on app resume, or on opening a cached session whose last turn is `disconnected`
  or `streaming`) calls `GET /chat/stream/resume` with the cached `turn_id` and `lastSeq`; it
  never calls `streamChat` or `createSession`. The turn is `resuming` with the composer disabled
  until the first replayed frame moves it to `streaming` (or straight to a terminal state), the
  replay and live tail feed the same turn, and after every resumed stream the app refetches
  `GET /sessions/{id}` so server truth replaces the open turns. One user bubble, one answer, no
  duplicated tool card.
- **Never invent an answer.** On `no_resumable_turn` (or any non-200 answer to the resume) the
  app drops the cut turn's unconfirmed tail, reloads `GET /sessions/{id}`, keeps the user message
  and marks the turn `incomplete` with the note `Interrupted — the server no longer holds this
  turn`; answered `ask_user`/`consent_requested` cards survive the reconcile.
- An `error` frame keeps its text and code (`max_iterations` gets its own headline), leaves the
  session usable, and offers Retry. `retryLast()` is only for `incomplete`/`failed` turns and is
  not wired to the Reconnect banner.
- A stream that ends without `done` is `incomplete`: the parts stay, and the note says the
  closing metadata is what is missing.
- Unpair removes the pairing and every `cortex.cache.*` key with it (the `cortex.theme_mode`
  preference is kept). There is no background polling and no websocket, and no local cache of
  history (the per-component `/health` history is held in memory only, for the life of the
  process): the calls the app makes without the user starting them are `/health` (on the pairing
  test, when the Status screen is built, on app resume, and one unauthenticated `GET /health`
  from the home widget on its explicit refresh tap or system update — never on a timer) and the
  push-subscription registration after pairing and on launch. No analytics. Notifications exist
  per [`mobile-notifications.md`](mobile-notifications.md): push is inbound — the server pushes
  through a self-hosted ntfy server (UnifiedPush) and the app polls nothing — and local
  notifications fire only when a turn or a watched goal ends while the app is not resumed.
- Android's back gesture and the app bar both pop; predictive back is enabled in the manifest.

## Verification

```bash
cd mobile
flutter pub get
flutter analyze          # no issues
flutter test             # 471 tests
flutter build apk --release
```

The same four commands are the `mobile` job in `.github/workflows/ci.yml`, run on every pull
request: Flutter 3.44.2 and JDK 21 on the runner, and the built
`build/app/outputs/flutter-apk/app-release.apk` uploaded as the `cortex-android-apk` artifact.
A CI build has no keystore, so it is signed with the debug key — an artifact to try, not a release
to ship.

What the tests pin, by file:

| Test | Pins |
|---|---|
| `sse_parser_test.dart` | chunk-split frames, multi-line data, `\r\n` split across chunks, comments, EOF with and without a blank line, unknown event types, non-JSON data, every wire name and the `done` renames |
| `api_client_test.dart` | bearer header and base path, per-route URLs and shapes, the goal union, non-2xx and transport errors, frame decoding across chunk boundaries, `resumeTurn`'s route/query/auth and the pre-stream `404 no_resumable_turn`, and `ChatMessage`/`ToolCall` parsing `tool_calls`/`tool_call_id` leniently with object-string arguments |
| `consent_options_test.dart` | the Dart list equals `CONSENT_OPTIONS` read from the Python source, in order |
| `chat_turn_test.dart` | delta append into one run, caret, thinking without a bubble, markdown arriving mid-stream (half a fence, then a closed one) with no marker drawn and the caret at the end, tool card start→done with duration and mark, expansion, consent options equal `CONSENT_OPTIONS` and the exact label sent on the same session, ask_user chips plus free text, error frame leaves the session usable, Retry, EOF without `done`, dropped connection and Reconnect, reconnect resumes via `/chat/stream/resume` without resending, the `resuming` state moving on the first replayed frame, `no_resumable_turn` reconciling from server history, cached turns under the saved banner until the server answers, answered ask/consent cards surviving a resume, app resume attempting the resume once, text scale 2.0 on 320 dp without overflow, 48 dp targets and labels |
| `history_cache_test.dart` | the versioned codec round-trip of every part (including `ToolPart.arguments`), answered state and cursor, the token-free payload, unpair clearing every `cortex.cache.*` key, another `baseUrl` ignored and corrupt/old-version JSON discarded, the stale mark and its reconciliation with server truth, and the three-opened-sessions bound |
| `history_tool_cards_test.dart` | reopened history reconstruction from stored rows: one turn per user message with tool cards in order, success/output vs `Error: ` failure/error, preserved arguments and call ids, out-of-order matching by `tool_call_id`, legacy id-less in-order pairing, orphan drop, unmatched call unresolved, multi-turn isolation, empty rows ignored, `ThinkText` reasoning/answer split with `answerMarkdown` excluding tool output, cache round-trip of arguments, cached-open-then-server-truth and reconcile-after-cut keeping one card per call, reopened `ToolCard` rendering with expandable arguments above output, no plain tool-result bubble, read-aloud speaking only the answer, and 320 dp / text scale 2.0 without overflow |
| `history_tool_cards_demo_test.dart` | the lib-surface demo of reconstructed history tool cards on public model, state and widget seams: AC-2..AC-8 of `mobile-history-tool-cards.md` |
| `markdown_test.dart` | the block subset (paragraphs and their line breaks, headings 1–3, bullet and numbered lists, quotes, fenced code with its language and indentation), the inline subset (code span, strong, emphasis, http link), an unsafe scheme reduced to its label, the two streaming prefixes (an unterminated fence runs to the end, an unterminated marker stays literal), and `markdownToPlainText` (markers stripped, link labels without URLs, malformed markers literal) |
| `markdown_view_test.dart` | structure drawn with no marker visible, strong/emphasis as styles, a fenced block selectable on its own horizontal scroll view, a long URL at text scale 2.0 on 320 dp, a link handed to the injected opener with its exact URL, an unterminated fence and a half-emphasis marker mid-stream |
| `mascot_test.dart` | the four states' assets and semantics, the ring colours, breathing (and stillness on error), reduced motion, the four presence states, haptics on state change and silence when the system setting is off |
| `design_system_test.dart` | contrast in both themes, token ordering, the no-magic-numbers scan, the mascot files |
| `pairing_test.dart` | validation, the component list from the test connection, save and unpair of both halves |
| `sessions_goals_test.dart` | session list with last activity, open into chat, end and resume in place, cached sessions under the saved banner when offline, goal list, creation, and polling that stops at a terminal status |
| `minions_test.dart` | the passive Status entry with no fetch on build, list rows in server order with id, type, version, state and last seen, loading, empty, error and refresh states, detail fields, null fallbacks, metadata, 404, errors and refresh, 320 dp layout at text scale 2.0, 48 dp targets, and the read-only no-write-affordance boundary |
| `minions_demo_test.dart` | the lib-surface demo of AC-1..AC-4 and AC-7 of `mobile-minions.md` over the real client and recording transport |
| `offline_resume_demo_test.dart` | the lib demo of AC-7..AC-11: cache-first open under the saved banner then reconcile with server truth, the token-free/scoped/unpair-cleared cache, reconnect resuming without resending, `no_resumable_turn` reconcile from history, answered ask/consent cards surviving a resume and app resume attempting the resume once |
| `think_split_test.dart` | tags cut across deltas, a partial tag that never leaks into the answer, a block that never closes, `flush`, and the stream agreeing with the complete-text split |
| `chat_reasoning_test.dart` | the tag never reaches the answer, a `done` frame with an inline block, and a reopened session splitting its stored messages |
| `architecture_boundaries_test.dart` | the declared module map and allowed area edges, acyclic imports, the thin design kernel, `MethodChannel` only under `platform/`, feature tests inject seams, and the scanner can fail |
| `widget_controller_test.dart` | shortcut ids map to tabs cold/warm, unknown ids ignored, unpaired pending tab applied once after pairing, New chat never creates a session or clears a conversation, the presence publisher pushes pairing/mascot/health values (loading keeps the previous value, error is offline) and unpair clears server state without a token |
| `widget_boundary_test.dart` | no token in snapshots/payloads/Kotlin/resources, `cortex_widget` owned by the native widget, Dart never touches its prefs, disjoint `app_health_*`/`widget_health_*` records, newest whole record wins, one bounded single-flight unauthenticated refresh, and the health route has no auth |
| `widget_resources_test.dart` | three shortcuts with labels and explicit intents, manifest meta-data and widget receiver/info (`updatePeriodMillis = 0`, 110 dp minimums), every widget state has a label and token colour, widget XML equals the Dart dark tokens, mascot pose/ring mapping, 48 dp refresh target, and two 256 px PNG copies |
| `widget_demo_test.dart` | the lib-surface demo of the shortcuts and presence widget on public seams (AC-1, AC-2, AC-3, AC-7, AC-9, AC-13 of `mobile-home-widget.md`) |
| `share_intent_test.dart` | the `text/plain` gate (accepted verbatim, other types and blank rejected), and the real `cortex/share` → `takeSharedContent` channel contract with the `mimeType`/`text` keys, a missing handler and a `PlatformException` |
| `share_prefill_test.dart` | a share fills the composer, sets the cursor at the end, sends nothing and creates no session, selects the Chat tab, leaves a non-text share untouched, fills the field with Send disabled during a streaming turn, clears an ended or idle conversation, replaces a draft, and waits as an info-tone notice on the pairing screen until pairing |
| `share_demo_test.dart` | the demo of the share entry driven from the Android side only (a mock `cortex/share` handler): AC-2..AC-9 of `mobile-share-intent.md`, including that the app asks `takeSharedContent` |
| `theme_persistence_test.dart` | the theme store mapping (`cortex.theme_mode` light/dark, missing/unknown dark, write failure swallowed), first-frame restore, toggle writes, in-memory fallback, unpair survival, and overlay icon brightness in both themes |
| `health_history_test.dart` | per-component sampling (status, latency, time), the 12-sample cap, last-change and latency-trend derivation, exact caption strings, Status captions (none under two samples, after refresh, preserved across a failed refresh, 320 dp / 2.0× wrap) and provider recording plus pairing clear |
| `theme_health_demo_test.dart` | the lib-surface demo of the persisted theme choice and health history on the public seams: AC-1..AC-12 of `mobile-theme-health.md` |
| `notifications_test.dart` | the notification center keys/ids, resumed suppression, tap navigation, permission read/request/settings, registration/rotation/unpair, rationale and consent card |
| `notifications_payload_test.dart` | the payload decoder, `notificationText`, FNV-1a id, forward compatibility, no consent answer fields, and the wire contract pinned against the Python source |
| `notifications_background_test.dart` | the `--unifiedpush-bg` flag, `appNotificationFromPayload`, and the headless registrar→gateway wiring |
| `voice_test.dart` | locale order (Italian, English, fallback), prefix+transcript splicing, failure messages, `markdownToPlainText`, `Turn.answerMarkdown`, dictation partial/final/Stop/manual-edit/restore, error notices while streaming, English/Italian locale fallback, read-aloud visibility (complete vs streaming/empty/history), plain-text speech, Stop, one utterance at a time, new-turn/clear/dispose stops, mutual exclusion, missing TTS engine/unsupported language notices, stop timeout and await-stop ordering, and 48 dp semantics labels at 320 dp text scale 2.0 |
| `voice_demo_test.dart` | the lib-surface demo of voice input and read-aloud from the Android side only (mocked `cortex/voice/*` channels, no feature imports): AC-1..AC-8 of `mobile-voice.md` |

## Not done (deferred, not hidden)

- iOS — out of scope by the ticket.
  Push notifications are no longer deferred: they are delivered by
  [`mobile-notifications.md`](mobile-notifications.md) (local notifications for foreground events,
  UnifiedPush push over a self-hosted ntfy server for background events).
- Offline composing and queued sending: a message sent with no connection fails honestly and is
  not queued for later. Only the sessions list and the turns of the last three opened sessions
  are cached; the Goals and Status screens stay live-only with their existing error states.
- Multi-worker server deployments: the turn buffer and resume contract are process-local in the
  single uvicorn process (ADR-0035). After a server restart or on another worker a resume answers
  `no_resumable_turn` and the app reconciles from server history.
- Live Android speech recognition and text-to-speech have not been exercised on a device or
  emulator: the Kotlin `VoiceBridge` is compiled by the release APK build and its channel,
  permission and manifest contract is pinned by `tests/unit/test_mobile_voice_contract.py`, while
  the Dart seams are covered by fakes and the mocked-channel demo (`mobile-voice.md` § *Testing
  decisions*).
- Syntax highlighting per language, LaTeX, mermaid and embedded HTML in an answer — out of scope,
  and not implied by the markdown subset above.
- The release APK has been built but not run on a physical device or emulator: this environment
  has no Android device attached, so the 16 ms frame budget during a 10-turn streaming demo
  (`flutter run --profile`) is **unverified**, as is appearance on a real screen. The launcher
  long-press delivery, the App Widget rendering/refresh path on a home screen and the real
  `HttpURLConnection` call are likewise covered by source/resource guards and the APK compile,
  not by a device test.
- The app has not been driven against a live Cortex instance (no token or server was available);
  every API interaction above is verified against the route code, the shipped shapes and a fake,
  not against a running server.

## Delivery

- #236 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/237 · Model: n/a — no model document; the app consumes the shipped API contract · Mutation: n/a — no ### System invariants in the spec
