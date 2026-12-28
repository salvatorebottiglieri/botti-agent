---
feature: mobile-share-intent
repo: salvatorebottiglieri/botti-agent
branch: feat-252-mobile-share-intent
tracker: #252
---

# Share text and links into Cortex

> Tracker: issue #252. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | share-sheet entry and composer prefill UX | — | — |
| 3 · System architecture | skip | client-only intent handling and composer prefill; no new server or module contract | — | — |
| 4 · Tickets | run | share intent, prefill flow, tests | — | — |
| 5 · Program design | run | intent mapping and composer state | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-share-intent.md`, `mobile/lib/`, `mobile/test/`, `mobile/android/app/src/main/AndroidManifest.xml` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-share-intent.md, mobile/android/app/src/main/AndroidManifest.xml, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/android/app/src/main/AndroidManifest.xml is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |

## Product review

Decision: **run** — the feature adds UI: a new way into the app (Android's share sheet), a composer
state it does not have today (prefilled text the user did not type), and a notice on the pairing
screen.

Mockup: `.scratch/product-review/mobile-share-intent/index.html` (self-contained HTML, no JS, no
images, no SVG; palette and geometry from `mobile/lib/design/tokens.dart`, the app's dark ramp, and
its spacing/radii).

The mockup renders the problem card, the success criteria — a group per persona in the user stories
(paired Cortex user, unpaired Cortex user, maintainer) plus the edge-case states (ignored share, no
loading state, missing channel / unpaired, long content, 320 dp at text scale 2.0) — and ten
wireframe panels: (1) the Android share sheet with Cortex among the targets, (2) a shared URL
prefilled in the composer with the cursor at the end and Send enabled, (3) a long shared note
clamped to the field's five lines, (4) a share during a streaming turn with Send disabled, (5) a
share into an ended session before/after, (6) a share into an idle session before/after, (7) a
second share replacing a typed draft before/after, (8) the unpaired pairing screen with the waiting
notice, (9) an ignored share (wrong type or blank) leaving the screen unchanged, and (10) the edge
states: the first frame before the platform read answers, 320 dp at text scale 2.0 with a long URL,
and a share arriving while the Goals tab is open landing on Chat.

Product decisions taken here (copy and placement, inside the approved plan; L-007):

- The waiting notice is one `CortexBanner` in the info tone at the top of the pairing screen, above
  the mascot: “The text you shared is waiting. Pair Cortex and it lands in your composer.” No action
  button — Pair is already on the screen.
- No toast, snackbar, chip or “shared” mark: the prefilled field is the feedback.
- An ignored share says nothing: a body the app never accepted is not an outcome worth a banner.
- A second share replaces what is in the field, with no confirmation dialog.
- No new button: the existing send control is the only action, and there is no “send shared text”
  shortcut anywhere in the app.
- No loading indicator for the drain: the normal screen is the loading state.
- Sessions, Goals, Status, the consent card and the ask-user card are unchanged.

No owner question is open: this review fixes copy and placement only.

## Problem Statement

The Android client has one entry point — `MAIN`/`LAUNCHER`, and nothing else (P1) — so text and
links the user is reading in another app cannot reach Cortex. A page, a message, a note: the only
path today is to switch apps by hand, open Cortex and paste it. That is the most ordinary "send
this to my agent" gesture on a phone, and it is missing from a phone-first client.

## Solution

Cortex appears in Android's share sheet for `text/plain`. A share opens the app with the shared
text already in the composer of the conversation on screen: the user reads it, may edit it, and
presses Send. Nothing is sent by the share itself — sending is a model call and a tool boundary
(ADR-0032), so the share is an input, never an action.

- **Paired:** the composer is filled, the Chat tab is on screen, the Send button is the only thing
  that turns the text into a message.
- **Unpaired:** the share is kept and the pairing screen says why it is waiting; the text reaches
  the composer once Cortex is paired, without sharing again.
- **A running app:** the activity is `singleTop`, so a share reaches the running instance instead
  of starting a second one over a live stream.
- **Ignored:** a body that is not `text/plain`, and an empty one.
- **No server change:** the shared text becomes an ordinary message through the shipped
  `POST /chat/stream`; no route, field or frame is added (P16).

## User Stories

1. As a Cortex user on Android, I want Cortex to appear in the share sheet when I share text, so
   that I can send what I am looking at to my agent without switching apps.
2. As a Cortex user, I want the shared text to arrive already in the composer, so that I do not
   have to paste it myself.
3. As a Cortex user, I want to read and edit the shared text before anything is sent, so that a
   share never spends a model call or crosses a tool boundary I did not ask for.
4. As a Cortex user, I want the Send button to be the only way the shared text becomes a message,
   so that I stay the one who decides when a turn starts.
5. As a Cortex user who shares a URL from a browser, I want the URL to arrive exactly as it was
   shared, so that it renders through the same markdown and link path as any other message.
6. As a Cortex user in the middle of a conversation, I want the share to land in that
   conversation's composer, so that the context I already have stays open.
7. As a Cortex user whose open session has ended or gone idle, I want the share to open a fresh
   conversation with the text in the composer, so that a share is never dropped on a conversation
   that cannot take input.
8. As a Cortex user who was on another tab (Sessions, Goals, Status), I want a share to bring me
   to Chat with the text in the composer, so that I can see where it went.
9. As a Cortex user who shares a second thing while a draft is in the composer, I want the newest
   share in the field and the draft replaced in front of me, so that I always send what I see.
10. As a Cortex user who has not paired the app yet, I want the share kept and told why it is
    waiting, so that I understand what pairing has to do with the text I just shared.
11. As a Cortex user who pairs after sharing, I want the waiting text in the composer without
    sharing it again, so that the share is not lost to a pairing step.
12. As a Cortex user, I want a share that is not plain text, or is empty, to be ignored silently,
    so that the app never fills the composer with something I did not share.
13. As a Cortex user who shares while a turn is still streaming, I want the text prefilled and
    Send disabled until the turn ends, so that nothing is queued behind my back and nothing is
    lost either.
14. As a Cortex user, I want a share while the app is already running to reach the running app
    rather than a second copy of it, so that the stream, the conversation and my tab are never
    duplicated.
15. As a Cortex user, I want to come back to the app's normal home state (Chat) after a share, so
    that the feature leaves no dialog, no extra screen and no extra back step.
16. As a Cortex user, I want the cursor at the end of the prefilled text and no keyboard taking
    over the screen, so that I can read what I shared and then decide.
17. As a Cortex user, I want the app to ask for no new permission and the server to need no
    change, so that the feature costs nothing to deploy and nothing to trust.
18. As a maintainer, I want the Android wiring pinned by a test that reads the manifest, so that a
    later manifest edit cannot silently drop the app out of the share sheet.
19. As a maintainer, I want the "only `text/plain`" gate as a pure Dart function, so that it is
    testable without a device.
20. As a maintainer, I want the channel name, the method and the payload shape pinned by a test,
    so that the Kotlin and Dart halves cannot drift apart unnoticed.

## Acceptance

- [ ] AC-1: `text/plain` shares list Cortex — the manifest puts an `ACTION_SEND` + `CATEGORY_DEFAULT` + `text/plain` filter on the exported `singleTop` `MainActivity`, and the share entry adds no permission (`INTERNET` and notifications' `POST_NOTIFICATIONS` are the only ones).
- [ ] AC-2: the channel contract — Android answers `cortex/share` → `takeSharedContent` with `{mimeType, text}` taken from `ACTION_SEND` (`intent.type`, `EXTRA_TEXT`) and clears the pending share on that answer; the Kotlin and Dart halves name the same channel, method and keys.
- [ ] AC-3: the prefill — a `text/plain` share fills the composer with the text verbatim (a URL keeps its query and fragment), leaves the cursor at the end, does not open the keyboard, enables Send and selects the Chat tab.
- [ ] AC-4: never auto-send — the share creates no session and calls no `POST /chat/stream`; only the Send button (or the keyboard's submit) starts a turn.
- [ ] AC-5: an ignored share — a body that is not `text/plain`, or is blank, leaves the composer and the app untouched: no text, no notice.
- [ ] AC-6: a share during a streaming turn — the composer is filled and Send stays disabled until the turn ends.
- [ ] AC-7: a share into an ended or idle session — an empty conversation appears with the shared text in the composer, and no session is resumed or created.
- [ ] AC-8: a second share replaces the draft in the composer — nothing is appended and no dialog appears.
- [ ] AC-9: an unpaired share — the share is kept and the pairing screen shows one info-tone notice saying why; after pairing the text is in the composer without sharing again.

## Traceability

The acceptance criteria above are pinned at the app seam by the Dart suite
(`mobile/test/share_intent_test.dart`, `mobile/test/share_prefill_test.dart`), which the `mobile`
CI job runs with `flutter test`. The workflow harness's `check_traceability.py` guard (not vendored
in this repository) resolves Python test nodeids only, so the resolvable check named in each row is
the Python contract test in `tests/unit/test_mobile_share_contract.py`: it reads this table and
asserts that every Dart test named here exists as a `testWidgets(...)`/`test(...)` in the file
named beside it, and that CI runs `flutter test` on the mobile suite. AC-1 and AC-2 are verified
in Python directly: the manifest
filter is read from `AndroidManifest.xml`, and the channel name, method and payload keys are read
from both `MainActivity.kt` and `share_intent.dart` (no Dart test can read the Kotlin source).

| RF | Tests | Mobile test (Dart, run by the `mobile` CI job) | NFR |
|---|---|---|---|
| AC-1 | `tests/unit/test_mobile_share_contract.py::test_manifest_offers_cortex_in_the_share_sheet_for_text_plain` | - | — |
| AC-2 | `tests/unit/test_mobile_share_contract.py::test_channel_contract_agrees_between_kotlin_and_dart` | - | — |
| AC-3 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-3]` | `mobile/test/share_prefill_test.dart` — "a share fills the composer with the text and selects Chat" | — |
| AC-4 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-4]` | `mobile/test/share_prefill_test.dart` — "a share fills the composer and sends nothing" | — |
| AC-5 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-5]` | `mobile/test/share_intent_test.dart` — "sharedTextOf rejects other mime types and blank text"; `mobile/test/share_prefill_test.dart` — "a non-text share leaves the composer untouched" | — |
| AC-6 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-6]` | `mobile/test/share_prefill_test.dart` — "a share during a streaming turn fills the field and disables Send" | — |
| AC-7 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-7]` | `mobile/test/share_prefill_test.dart` — "a share into an ended or idle session prefills an empty conversation" | — |
| AC-8 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-8]` | `mobile/test/share_prefill_test.dart` — "a second share replaces the composer draft" | — |
| AC-9 | `tests/unit/test_mobile_share_contract.py::test_the_acceptance_criterion_names_a_mobile_test_that_exists[AC-9]` | `mobile/test/share_prefill_test.dart` — "unpaired a share waits on the pairing screen and prefills after pairing" | — |

No `N-n` row is referenced: phase 3 is skipped by the approved plan, so the spec carries no
`### System invariants` table; the design's contracts and their exits are the phase-5 artefact
(`docs/design/mobile-share-intent.md`).

## Implementation decisions

Decisions taken inside the approved plan (L-007); where the codebase had no precedent, the shapes
considered are listed (L-010). Phase 3 is skipped for this feature, so the module boundaries are
fixed here too.

**D1 — The share rides a method channel of the app's own.** Dart asks Android for the pending
share over `MethodChannel('cortex/share')`, method `takeSharedContent` — the same shape as the
shipped `cortex/haptics`: a `SharePlatform` interface, a `SystemSharePlatform` implementation that
answers `null` on `MissingPluginException` or `PlatformException`, and a provider so a widget test
injects a fake (P13 is the precedent). *Why:* ADR-0032 fixes the dependency set, and the app
carries no share plugin today (P4); a share-intent package would be a fifth dependency, its own
delivery model, and a plugin lifecycle the app does not control, for roughly twenty lines of
Kotlin. *Alternatives considered:* a plugin (`receive_sharing_intent`, `share_plus`) — rejected: a
new dependency that still needs Dart-side work, and ADR-0032 keeps plugins to what the platform
cannot do in the app's own component; an `EventChannel` stream — rejected: a stream for a value
that is pulled once, plus a second delivery path to keep in sync.

**D2 — The channel carries a payload; Dart decides what it accepts.** Native answers with
`{mimeType, text}` lifted from the `ACTION_SEND` intent (`intent.type`, `EXTRA_TEXT`), and a pure
Dart function `sharedTextOf(payload)` returns the text only when the mime type starts with
`text/plain` and the text is not blank; otherwise `null`. The text is returned verbatim — never
trimmed, joined or normalised. `EXTRA_SUBJECT` / `EXTRA_TITLE` is ignored. *Why:* the manifest
filter keeps other types out of the sheet, but a sender can still hand over another type, and the
gate that can be tested is the one in Dart — the repo has no Android test setup to test a Kotlin
gate (P18). Ignoring the subject is deliberate: browsers put the URL in `EXTRA_TEXT` and the page
title in `EXTRA_SUBJECT`, and joining them would put words the user never reviewed into the
composer and break "a shared URL arrives intact". *Alternatives considered:* any `text/*` —
rejected: the ticket names `text/plain`; subject + text joined — rejected above.

**D3 — Native holds the pending share; Dart drains it (pull, not push).** `MainActivity` keeps one
private pending share, set from the launch intent in `configureFlutterEngine` and replaced in
`onNewIntent` (`FlutterActivity.onNewIntent` is overridable, P14); `takeSharedContent` answers the
payload and clears the field, so a share is delivered exactly once. Dart drains at app start and
on every `AppLifecycleState.resumed`, from one app-level intake widget (`ShareIntake`) that hosts
the lifecycle observer which today exists only in `HomeShell` — and `HomeShell` exists only when
paired (P11). *Why:* one delivery path, no native-to-Dart push to keep in sync, and the user is
necessarily in another app while sharing, so a resume follows the share; the drain is idempotent
because native clears on read. *Risk recorded:* a share delivered without a following resume
stays pending until the next one; the remedy would be a native `invokeMethod('shared')`, not a
redesign. This ordering cannot be verified in this environment — no device or emulator is
attached, the same gap `mobile-app.md` records for the APK.

**D4 — Two shares in a row: the last one wins.** Native overwrites the pending share; the Dart
slot holds one text. *Why:* the composer holds one message, and queueing shares would assemble a
message nobody composed.

**D5 — The pending share is not persisted.** It is lost if the process dies before it reaches the
composer. *Why:* a share is a hand-off, not a draft store; persisting it would add a second
source of truth, with its own staleness and a copy of the shared text on disk that outlives the
intent that carried it (L-009: add only what the promise needs).

**D6 — The composer is the only destination, and consuming is `ChatScreen`'s job.** A
`pendingShare` notifier holds the text; `ChatScreen` listens, sets the composer's
`TextEditingController.text`, puts the cursor at the end, clears the slot, and selects the Chat
tab through `tabProvider`. *Why:* the shell keeps all four tabs alive in an `IndexedStack` (P12),
so the composer exists whichever tab is on screen, and the listener runs even while another tab
is selected; the composer's controller is widget-local (P5), so the widget is the honest place to
write it. Consumption living in `ChatScreen` also gives the unpaired case for free: `HomeShell`
does not exist while unpaired, so nothing consumes the share until pairing builds the shell.
*Alternatives considered:* moving the draft into a provider — rejected: it rewrites the
composer's lifecycle for no behaviour gain; putting the shared text into `ChatState` — rejected:
a share is not a turn, and `ChatState` is the conversation.

**D7 — A share replaces the composer draft; nothing is appended.** The field shows exactly what
will be sent. *Why:* appending would silently rewrite the user's own draft into a new sentence,
and two places holding text (a draft and a share) would show one and send the other. The
replacement happens in front of the user and nothing is sent, so nothing is lost silently.
*Alternatives considered:* append — rejected above; keep both and ask — rejected: a dialog in
front of a message field, and a second place to look; fill only when empty — rejected: a share
that silently does nothing is worse than a replaced draft.

**D8 — A conversation that cannot take input makes way for a fresh one.** When the open session
is `ended` or `idle` the screen shows a bar instead of the composer (P6), so the share clears the
conversation on screen (`ChatController.clear()`; the session on the server is untouched) and the
composer appears with the text. No session is created and no resume is called until the user
sends. While a turn is streaming the composer is visible but disabled: the text is filled and
Send stays disabled until the turn ends. *Why:* the promise "the composer shows the shared text"
must hold in every state the screen has, and resuming or creating a session on the user's behalf
would be a server call the share did not ask for (ADR-0032: the app owns no policy).

**D9 — Never auto-send.** The share path ends at `TextEditingController.text`. `ChatController.send`
stays reachable only from the Send button and the keyboard's submit (P7), and a test asserts the
fake API saw no `streamChat` and no session created after a share. *Why:* sending is a model call
and a tool boundary; the app never acts on the user's behalf.

**D10 — Unpaired: keep the share and say why.** The pairing screen gains one `CortexBanner`
(info tone — the existing component, P10; the screen shows no notice today, P9) while a share is
pending: the shared text is waiting and will appear in the composer once Cortex is paired. The
pending share survives pairing and is consumed by the same `ChatScreen` listener — no second
drain path. The exact wording belongs to the phase-2 product review; the behaviour (one banner,
info tone, the existing component) is fixed here. *Why:* dropping the share would punish the
user for a step the app can resolve, and an unexplained pairing screen after a share looks like
a bug.

**D11 — Prefill does not take focus and does not open the keyboard.** The cursor lands at the end
of the text; the composer has no `FocusNode` and no `autofocus` today (P17). *Why:* the user has
to read what was shared before sending, and a keyboard covering the conversation before the text
is read is in the way. *Alternative considered:* focus the field — fewer taps, but the text to
review ends up behind the keyboard.

**D12 — Android: one more intent-filter on the existing activity.** `ACTION_SEND` +
`CATEGORY_DEFAULT` + mime type `text/plain` on `MainActivity`; `exported="true"`,
`launchMode="singleTop"` and `taskAffinity=""` stay as they are (P3). *Why:* the manifest filter
is what puts Cortex in the share sheet at all (P1: it is not there today), and `singleTop` is what
delivers a share to the running activity through `onNewIntent` instead of starting a second
instance over a live stream. No permission is added by the share entry; `INTERNET` and notifications' `POST_NOTIFICATIONS` are the only ones.

**D13 — The server is untouched.** No route, no field, no frame; nothing in `src/` mentions
sharing (P16). The shared text becomes an ordinary message through `POST /chat/stream`.

**D14 — Module map** (phase 3 is skipped, so the boundaries are fixed here):

| Module | Role | New? |
|---|---|---|
| `mobile/lib/src/platform/share_intent.dart` | `SharePlatform` interface, `SystemSharePlatform` (`cortex/share` → `takeSharedContent`), pure `sharedTextOf` | new |
| `mobile/lib/src/state/share.dart` | `sharePlatformProvider`, `pendingShareProvider` (`drain()`, `take()`) | new |
| `mobile/lib/src/ui/share_intake.dart` | the app-level widget that drains on start and on resume | new |
| `mobile/lib/src/ui/chat/chat_screen.dart` | consumes the pending share into the composer, selects Chat | modified |
| `mobile/lib/src/ui/pairing_screen.dart` | the waiting notice | modified |
| `mobile/lib/app.dart` | mounts the intake around the pairing-or-shell decision | modified |
| `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | holds the pending share, answers the channel method | modified |
| `mobile/android/app/src/main/AndroidManifest.xml` | the share intent-filter | modified |

## Testing decisions

A good test here observes what the user gets and what the app sends: the text in the field, the
screen shown, and — above all — that no turn was started. Nothing asserts on a controller's
internals.

- **Pure gate.** `sharedTextOf`: accepts `text/plain` and `text/plain; charset=utf-8`; rejects
  `text/html`, `image/png`, a missing type, a null payload and blank text; returns the text
  verbatim, including a real URL with a query and a fragment (no placeholder host — LESSONS B4).
- **Widget tests at the app seam** (`CortexApp` with the overrides `pairing_test.dart` already
  uses, plus a fake `SharePlatform`): paired + share fills the composer, leaves the cursor at the
  end, and sends nothing (no `streamChat`, no session created); an ended or idle session turns
  into a fresh conversation with the text in the composer; a streaming turn fills the composer
  with Send disabled; a second share replaces the first; a share while on Goals selects Chat;
  unpaired shows the pairing screen with the banner and keeps the text pending, and pairing then
  hands it to the composer; a non-`text/plain` payload leaves the composer untouched.
- **The real channel once.** One test drives `cortex/share` through
  `TestDefaultBinaryMessengerBinding`'s mock handler, pinning the channel name, the method
  `takeSharedContent` and the payload keys `mimeType` and `text`, so the fake in the other tests
  cannot drift from the Kotlin side (LESSONS B3: at least one test through the real entry point).
- **The manifest as a file.** A test reads `AndroidManifest.xml` as text (precedent:
  `consent_options_test.dart` reads `../src/cortex/shared/access.py`, P19) and pins `ACTION_SEND`,
  `CATEGORY_DEFAULT`, the `text/plain` mime type, `exported="true"` and `launchMode="singleTop"`.
  Without it a manifest edit could drop the app out of the share sheet with the suite still
  green.
- **Named gap.** The Kotlin side (the pending share, `onNewIntent`, the method handler) has no
  test: the Android module has no test source set (P18). It is verified only on a device, which
  this environment does not have. Phase 6 states this in the PR the way `mobile-app.md` states
  its unverified items, and phase 6 does not claim device verification.
- **Regression.** `flutter analyze` clean, `flutter test` (122 tests before, P15), and the CI
  `mobile` job's `flutter build apk --release`.

## Tickets

One tracer-bullet ticket: the feature is a single vertical slice — the share filter on the Android
activity, the pending share and the method channel, the pure gate and the pending-share state, the
composer prefill, the pairing notice and the tests that pin them — and it fits one context window.
The tracker item is the feature's own issue; no sub-issue is opened, and the approved review level
counts one ticket.

- #252 — share `text/plain` from Android into the Cortex composer end to end: the `ACTION_SEND` filter on the activity, the pending share and `cortex/share` (`takeSharedContent`), the pure `text/plain` gate, the pending-share notifier and its start/resume drain, the composer prefill with the Chat tab selected, the ended/idle fresh conversation, the pairing notice, and their tests. Blocked by: none.

| Piece | What lands | Pinned by |
|---|---|---|
| Android component | `ACTION_SEND` + `CATEGORY_DEFAULT` + `text/plain` filter on `MainActivity`; a private pending share captured from the launch intent and replaced in `onNewIntent`; the `takeSharedContent` answer that clears it | the manifest pin test, the channel pin test; the Kotlin half named as untested (no Android test source set) |
| Dart platform seam | `SharePlatform` + `SystemSharePlatform` over `cortex/share`; the pure `sharedTextOf` gate (`text/plain` prefix, non-blank, verbatim) | pure gate unit test, channel mock-handler test |
| Dart state | `sharePlatformProvider`, `pendingShareProvider` (`drain()`, `take()`), the app-level `ShareIntake` draining at start and on resume | widget tests at the `CortexApp` seam |
| UI | composer prefill (cursor at end, no focus, no keyboard), Chat tab selected, ended/idle → fresh conversation, the `CortexBanner` waiting notice on the pairing screen | widget tests |
| Docs | `docs/specs/mobile-app.md` (share-sheet entry and the *Not done* line), `docs/models/mobile-share-intent.md` (as-built model), this spec's `## Delivery` row | the phase-6 model gate and the `Delivery` row |

Order of work inside the slice follows the seams: the manifest filter and its pin test first (it
fails before the filter exists), then the gate, the channel and the pending-share state with their
tests, then the composer prefill and the pairing notice with the widget tests, then the docs. Work
the frontier: the only ticket can start immediately. No server change is part of it, and phase 3 is
skipped by the approved plan.

## Premises

Measured on 2026-12-28 in this worktree (`feat-252-mobile-share-intent` at `2173664`) with
read-only commands; no device is attached, so nothing about live Android behaviour is claimed
here.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | The Android app has one entry point and is not in the share sheet | `grep -c "android.intent.action.SEND" mobile/android/app/src/main/AndroidManifest.xml` | `0` | Confirmed |
| P2 | `MainActivity` registers one platform channel and never reads an intent or overrides `onNewIntent` | `grep -n "MethodChannel(" mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt; grep -c "onNewIntent" mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt` | `13:        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "cortex/haptics")` then `0` | Confirmed |
| P3 | The activity is exported, `singleTop`, with an empty `taskAffinity` | `grep -n exported= mobile/android/app/src/main/AndroidManifest.xml; grep -n launchMode= mobile/android/app/src/main/AndroidManifest.xml; grep -n taskAffinity= mobile/android/app/src/main/AndroidManifest.xml` | `13:            android:exported="true"`; `14:            android:launchMode="singleTop"`; `15:            android:taskAffinity=""` | Confirmed |
| P4 | No share-intent plugin is declared; the only "share" in the manifest of packages is `shared_preferences` | `grep -in "share" mobile/pubspec.yaml; grep -ic "share_plus" mobile/pubspec.lock` | `39:  shared_preferences: ^2.5.6`; `0` | Confirmed |
| P5 | The composer's text lives in a widget-local `TextEditingController` | `grep -rn TextEditingController mobile/lib/src/ui/chat/chat_screen.dart` | `25:  final TextEditingController _composer = TextEditingController();` | Confirmed |
| P6 | An ended or idle session shows a bar instead of the composer | `grep -n "Bar" mobile/lib/src/ui/chat/chat_screen.dart` | `78:      appBar: AppBar(`; `167:              _EndedBar(`; `172:              _IdleBar(`; `176:              _composerBar(chat),`; `219:  Widget _composerBar(ChatState chat) {`; `286:class _EndedBar extends StatelessWidget {`; `287:  const _EndedBar({required this.onNewSession});`; `321:class _IdleBar extends StatelessWidget {`; `322:  const _IdleBar({required this.onResume});` | Confirmed |
| P7 | `ChatController.send` is the only path that opens a turn stream | `grep -rn "streamChat(" mobile/lib/src/state; grep -rn "\.send(" mobile/lib/src/ui` | `mobile/lib/src/state/chat_controller.dart:151:    _subscription = _api.streamChat(sessionId: sessionId, message: message).listen(`; `mobile/lib/src/ui/chat/chat_screen.dart:69:    await ref.read(chatProvider.notifier).send(text);` | Confirmed |
| P8 | Unpaired, the app's home is the pairing screen | `grep -n "PairingScreen()" mobile/lib/app.dart` | `28:      home = const PairingScreen();` | Confirmed |
| P9 | The pairing screen shows no notice today | `grep -c "CortexBanner" mobile/lib/src/ui/pairing_screen.dart` | `0` | Confirmed |
| P10 | A reusable banner component exists with a message and a tone | `grep -n "class CortexBanner" mobile/lib/design/components.dart` | `254:class CortexBanner extends StatelessWidget {` | Confirmed |
| P11 | The only lifecycle observer is `HomeShell`'s, which exists only once paired | `grep -rn WidgetsBindingObserver mobile/lib` | `mobile/lib/src/ui/home_shell.dart:25:class _HomeShellState extends ConsumerState<HomeShell> with WidgetsBindingObserver {` | Confirmed |
| P12 | All four tabs stay alive in an `IndexedStack`, so the composer exists whichever tab is shown | `grep -n "IndexedStack" mobile/lib/src/ui/home_shell.dart; grep -n "ChatScreen()," mobile/lib/src/ui/home_shell.dart` | `55:      body: IndexedStack(`; `58:          ChatScreen(),` | Confirmed |
| P13 | A method-channel wrapper with an injectable platform interface is the existing precedent | `grep -n "MethodChannel(" mobile/lib/src/platform/haptics.dart; grep -n "MissingPluginException" mobile/lib/src/platform/haptics.dart` | `36:  static const MethodChannel channel = MethodChannel('cortex/haptics');`; `42:    } on MissingPluginException {` | Confirmed |
| P14 | `FlutterActivity` exposes an overridable `onNewIntent`, so a share to a running instance can be captured | `grep -n "protected void onNewIntent" "$FLUTTER_ROOT/engine/src/flutter/shell/platform/android/io/flutter/embedding/android/FlutterActivity.java"` | `931:  protected void onNewIntent(@NonNull Intent intent) {` | Confirmed |
| P15 | The installed toolchain is Flutter 3.44.2 and the mobile suite is green at 122 tests, analyze clean | `cd mobile && flutter --version; flutter analyze; flutter test` | `Flutter 3.44.2 • channel stable`; `No issues found! (ran in 3.7s)`; last line `00:17 +122: All tests passed!` | Confirmed |
| P16 | The server has no share surface, so no server change is needed | `grep -rn ACTION_SEND src/` | no matches, exit `1` | Confirmed |
| P17 | The composer takes no focus automatically and holds no `FocusNode` | `grep -c autofocus mobile/lib/src/ui/chat/chat_screen.dart; grep -c FocusNode mobile/lib/src/ui/chat/chat_screen.dart` | `0`; `0` | Confirmed |
| P18 | The Android module has no test source set, so the Kotlin side cannot be tested here | `ls mobile/android/app/src` | `debug main profile` | Confirmed |
| P19 | A test already reads a non-Dart source file at test time, so a manifest pin test has precedent | `grep -n "File(" mobile/test/consent_options_test.dart` | `25:  final python = File('../src/cortex/shared/access.py');` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| Pending share | yes — arrives, waits (possibly while unpaired), consumed once by the composer | required |
| Composer | yes — empty, prefilled by a share, or a typed draft; cleared on send | required |
| Turn | yes — already modelled in [`mobile-app.md`](mobile-app.md) § "Turning events into a turn"; this feature adds no status and no transition | — (unchanged) |
| Pairing | yes — unpaired/paired, already shipped; the pending share merely waits on it | — (unchanged) |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `MainActivity` | module | `MainActivity` (gains the pending share and the channel method) | `mobile/android/app/src/main/kotlin/com/cortex/cortex_mobile/MainActivity.kt:7` |
| `AndroidManifest` | module | component and intent-filters (gains the share filter) | `mobile/android/app/src/main/AndroidManifest.xml` |
| `SharePlatform` | module | `cortex/share` → `takeSharedContent` (design-time, new) | `mobile/lib/src/platform/share_intent.dart` |
| `sharedTextOf` | symbol | pure gate: `text/plain`, non-blank, verbatim (design-time, new) | `mobile/lib/src/platform/share_intent.dart` |
| `pendingShare` | module | pending-share notifier (design-time, new) | `mobile/lib/src/state/share.dart` |
| `ShareIntake` | module | lifecycle drain on start and resume (design-time, new) | `mobile/lib/src/ui/share_intake.dart` |
| `ChatScreen` | module | composer consumer and tab selection | `mobile/lib/src/ui/chat/chat_screen.dart:17` |
| `ChatController` | module | `send`, `clear` | `mobile/lib/src/state/chat_controller.dart:23` |
| `PairingScreen` | module | the waiting notice | `mobile/lib/src/ui/pairing_screen.dart:19` |
| `CortexBanner` | symbol | the notice component | `mobile/lib/design/components.dart:254` |
| `tabProvider` | symbol | selects the Chat tab | `mobile/lib/src/state/tabs.dart:12` |
| `CortexApi` | module | `POST /chat/stream`, the only path a message takes | `mobile/lib/src/api/cortex_api.dart` |

### Flow

Happy path and the ignored share:

```mermaid
flowchart LR
    App[Another app: ACTION_SEND text/plain] --> Sheet[Android share sheet]
    Sheet --> Act[MainActivity: pending share held]
    Act -->|app start or resume| Intake[ShareIntake drains cortex/share]
    Intake -->|not text/plain, or blank| Drop[Ignored, composer untouched]
    Intake -->|text/plain, non-blank| Share[pending share]
    Share -->|paired, ChatScreen alive| Composer[Composer prefilled, Chat tab on screen]
    Composer -->|user presses Send| Turn[POST /chat/stream]
```

The conversation the share lands in, and the unpaired path:

```mermaid
flowchart LR
    Share[pending share] --> Paired{Paired?}
    Paired -->|no| Notice[Pairing screen: waiting notice, share kept]
    Notice -->|pairing saved| Shell[HomeShell builds with Chat alive]
    Shell --> Composer
    Paired -->|yes| Fit{Open conversation can take input?}
    Fit -->|active or none| Composer[Composer prefilled]
    Fit -->|turn streaming| Held[Composer prefilled, Send disabled until the turn ends]
    Fit -->|session ended or idle| Fresh[Conversation cleared on screen, composer prefilled]
```

### Sequence

```mermaid
sequenceDiagram
    participant App as Sharing app
    participant OS as Android share sheet
    participant Act as MainActivity
    participant Ch as cortex/share
    participant In as ShareIntake / pending share
    participant Ui as ChatScreen composer
    participant Api as Cortex API

    App->>OS: ACTION_SEND text/plain
    OS->>Act: intent (type, EXTRA_TEXT)
    Act->>Act: pending share = {mimeType, text}
    Note over Act,In: app start or resume
    In->>Ch: takeSharedContent()
    Ch-->>In: {mimeType, text} (native clears it)
    In->>In: sharedTextOf(payload) — text/plain, non-blank
    In-->>Ui: pending share arrives
    Ui->>Ui: composer text, cursor at end, Chat tab
    Note over Ui: nothing is sent by the share
    Ui->>Api: POST /chat/stream — only on the user's Send
```

### Pending share

```mermaid
stateDiagram-v2
    %% Pending share
    [*] --> Pending : share drained from the activity
    Pending --> Pending : another share replaces it
    Pending --> Consumed : ChatScreen takes it into the composer
    Consumed --> [*]
```

While the app is unpaired there is no composer to take it: the pairing screen only reads the
pending share to show the notice, so the share stays `Pending` until pairing builds the shell.

### Composer

```mermaid
stateDiagram-v2
    %% Composer
    [*] --> Empty
    Empty --> Prefilled : share arrives
    Draft --> Prefilled : share arrives (replaces the draft)
    Empty --> Draft : user types
    Prefilled --> Draft : user edits
    Prefilled --> Empty : send()
    Draft --> Empty : send()
```

No transition leaves `Prefilled` except the user's own edit or `send()`: the share fills the
field and stops there.

## Design answers

nessuna domanda aperta — the owner gave no separate design answer for this feature and #252
already fixes the behaviour; every remaining choice is a technical one, decided inside the
approved plan and recorded with its rationale in **Implementation decisions** (L-007 and
L-010). No question of direction, irreversible action, or external account or cost was found.

## Out of scope

- iOS (the app is Android only).
- `ACTION_PROCESS_TEXT` (in-place text selection), `ACTION_SEND_MULTIPLE`, images and other
  binary payloads, and any `text/*` type other than `text/plain`.
- Persisting a share across a process death, or a share history.
- Any server change: no route, field or frame.
- Sending, queueing or answering anything from the share itself, and any "send on open" setting.
- Device verification: no emulator or phone is attached here, so the share sheet's appearance,
  the resume ordering in D3 and the keyboard behaviour are unverified until a device runs the
  APK.

## Verification

```bash
cd mobile
flutter pub get
flutter analyze          # no issues
flutter test             # 122 tests before + the new share/manifest/channel tests
flutter build apk --release
```

The same four commands are the `mobile` job in `.github/workflows/ci.yml`, run on every pull
request (Flutter 3.44.2, JDK 21). A green run proves the Dart gate, the prefill behaviour, the
channel contract and the manifest wiring; it does not prove the Kotlin side or the live share
sheet (see *Testing decisions* and *Out of scope*).

## Program Design

The program design lives in `docs/design/mobile-share-intent.md` (prose plus the machine
`json design` block: call stack, file tree, signatures, data flow, contracts with all four exits,
and the external frontier's residual). It passes `python3 guards/check_design.py
 docs/design/mobile-share-intent.md .` in full mode (exit 0) before this section was appended.

Its shape, in one screen:

- **Dart**: `SystemSharePlatform.takeSharedContent()` over `cortex/share`; the pure `sharedTextOf`
  gate; `PendingShareController` (`drain()`, `take()`) behind `pendingShareProvider`; the
  `ShareIntake` widget draining at start and resume; `_ChatScreenState._consumeShare()` /
  `_applySharedText(text)` on the composer; `_PairingScreenState._waitingNotice()` on pairing.
- **Kotlin**: `MainActivity.pendingShare` set from the launch intent and replaced in
  `onNewIntent` via `shareFrom(intent)`; `registerShareChannel` answering `takeSharedContent` and
  clearing it.
- **Manifest**: one `ACTION_SEND` + `CATEGORY_DEFAULT` + `text/plain` filter on `MainActivity`.
- **New files**: `mobile/lib/src/platform/share_intent.dart`, `mobile/lib/src/state/share.dart`,
  `mobile/lib/src/ui/share_intake.dart`, and the three test files; everything else is a change
  inside an existing file.
- **Load-bearing choice** (external contract of the app): the decision section *the share entry is
  an `ACTION_SEND` `text/plain` filter plus a pull-only `cortex/share` channel inside `mobile/`*,
  with its rejected alternatives, consequences and the owner's sign-off.
- **Frontier**: everything the design calls outside the repo is the Android platform channel; its
  non-enumerated exits are declared as residuals, and the Kotlin half is named as device-only.

## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" | sha256:6a19698d0142b9d60d83f1594881c859bbce3dc58e0038faa82b70c5e80f7c33 | sig:XC9lXiPcuTe3X4XdOds8kgt2IIIFFwiexDXB5MM1KsqYOI8PzfQDWfzAfo2wlVE7dSISFTLrZQIJbEj00U/9DA== |

## Delivery

- #252 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/272 · Model: docs/models/mobile-share-intent.md · Mutation: n/a — waived at review level med
