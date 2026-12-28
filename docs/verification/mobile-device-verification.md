# Mobile device verification checklist

> Owner's physical-device pass for issue #254 (ticket #268). Parent contract:
> [`docs/specs/mobile-app.md`](../specs/mobile-app.md); preparation spec:
> [`docs/specs/mobile-device-verification.md`](../specs/mobile-device-verification.md).

## Purpose

The Android client is covered by widget/unit tests and a CI-built APK, but two claims
stay unverified until the app runs on a real phone against a real Cortex: the release APK
has never run on a physical device (so the 16 ms frame budget during a 10-turn streaming
demo and the appearance on a real screen are unverified), and the app has never been
driven against a live Cortex instance. This checklist is the exact physical pass for the
owner; everything that does not need a phone is automated by
`tests/app/demo/mobile-device-verification.sh` and recorded in
[Automated run results](#automated-run-results) below.

Each item states the **Action**, the **Expected result** and the **Evidence to record**.
Record the result in the [Results record](#results-record). The owner's device rows are
left empty until the physical pass.

## Prerequisites

- **Cortex running and reachable over the tailnet** at `http://<tailnet>:8000` (this
  host's tailnet IP is `100.84.179.16`, so `http://100.84.179.16:8000`; its MagicDNS
  name `http://<machine>:8000` also works). From the phone's browser, first confirm
  `http://100.84.179.16:8000/health` answers without a token — if it does not, the
  problem is the network, not the app. Run the server under test and record its
  **Server version/commit** in the results header.
- **API token** created once with `uv run cortex token:create phone` (printed once; keep
  it out of screenshots and logs). The phone needs the token to pair.
- **APK built from the commit under test** (or the CI `cortex-android-apk` artifact):
  run `tests/app/demo/mobile-device-verification.sh preflight` and install
  `mobile/build/app/outputs/flutter-apk/app-release.apk`. Record the **APK git SHA** and
  **APK sha256** in the results header. A CI APK is debug-signed (artifact to try, not a
  store release).
- **Preflight toolchain** (if building here): JDK 21 and the Android SDK are required for
  `flutter build apk --release`. In this environment they live under
  `/mnt/muletto/workspace/.local/toolchain` (`jdk21`, `sdk`); export `JAVA_HOME`,
  `ANDROID_HOME` and `ANDROID_SDK_ROOT` before running `preflight` (the script honours
  the caller's environment and hardcodes none of these paths). The phone is on the same
  tailnet as this machine; this machine itself has no Android device attached.

## 1. Pairing over Tailscale

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 1a | On the phone, open Cortex (first launch shows the pairing screen). Enter the base URL `http://<tailnet>:8000` (or `http://100.84.179.16:8000`, or the MagicDNS name `http://<machine>:8000`) and the token from `uv run cortex token:create phone`. Tap **Test connection**. | `GET /health` succeeds without needing a token; the test lists each component (`database`, `mqtt`, `llm`) with its status and latency, plus the server version. A failed test shows the error and pairs nothing. | Screenshot or notes of the component list and server version. |
| 1b | Tap **Save**. Force-stop and reopen the app; open the **Status** screen and send one turn on **Chat** after the restart. | The URL is saved in shared preferences; the token is stored and read back from the Android keystore-backed storage (`flutter_secure_storage`, key `cortex.token`). Status shows the last health answer; a turn works after the app restart. | Screenshot of Status and confirmation that a turn succeeded after restart. |
| 1c | On **Status**, tap **Unpair** and confirm. | Both the URL and token are removed; the app returns to the pairing screen; sending a turn is impossible until re-paired. | Screenshot/notes of the confirmation, the pairing screen, and the removed pairing. |

## 2. A streaming turn end-to-end

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 2a | Send a prompt that produces a long answer. Watch the text while it arrives. | Text arrives incrementally (deltas append into one answer, not one final blob); the thinking state appears where the answer will be; the turn finishes with a complete answer. | Screen recording or screenshots showing partial text arriving, plus the final answer. |
| 2b | Send a prompt that needs a tool (for example a file read or grep against the workspace). | A tool card appears on `tool_start` and resolves on `tool_done` with the matching call id, duration and output/error; the card enters once and does not recreate other cards. | Screenshot of the tool card before and after it resolves. |
| 2c | Trigger a tool that needs consent (a host tool outside the policy; ask the server/tool config if unsure). On the frozen consent card answer with each of the exact labels in separate turns/runs: `approve`, `approve for this session`, `deny`. | The card shows the tool, call id, question and the three chips in the exact order `approve`, `approve for this session`, `deny`. `approve` and `approve for this session` execute the tool (tool card resolves); `deny` executes no tool and the session stays usable. The answered card remains in the conversation with chips disabled. | One screenshot/notes per label with the observed outcome (tool executed or not). |
| 2d | Send a prompt that makes the model call `ask_user` (for example an ambiguous request about which file to open). Answer once with an option chip and once with free text. | A frozen question card shows the question with option chips; the composer stays active so free text is possible; the answer is sent as the next message on the same session and completes the turn. | Screenshots/notes of the question card, chip answer and free-text answer. |
| 2e | Ask for an answer containing markdown: a heading, a bullet list, `**bold**`, inline code, a link and a fenced code block. | Headings, lists, strong/emphasis and inline code render per the design system; the code block sits on a raised surface in mono type, scrolls horizontally without wrapping, is selectable and does not drag the page scroll; a link opens the system browser. | Screenshot of the rendered markdown and code block; note link opening. |
| 2f | Trigger an error frame (for example a request that hits `max_iterations`, or a server-side error). Then tap **Retry**. | An error card shows the code and error text (`max_iterations` gets its own headline); the error is the last event of that turn only and the session remains usable; **Retry** resends the last user message on the same session and the retry succeeds. | Screenshot/notes of the error card and the successful Retry on the same session. |

## 3. Sessions list/open/end/resume against real data

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 3a | Send two messages on one session, then open **Sessions**. | The real session from the server is listed with its last activity, newest first; `GET /sessions?limit=20` returns it. | Screenshot of Sessions list. |
| 3b | Tap the session to open it; check the stored messages render. | `GET /sessions/{id}?limit=50` loads the session's messages into Chat; history matches what was sent. | Screenshot/notes of reopened conversation. |
| 3c | End an idle session, then resume it; end it again and try to resume. | End marks it `ended`; resume of an idle session returns it to `active` and messages can be sent; an `ended` session is terminal and cannot be resumed. | Notes/screenshots of the session states; keep the session ended at the end. |

## 4. Goal create + poll to terminal status

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 4a | On **Goals**, create a small goal with a clear terminal outcome. Open its detail screen and leave it open while it runs. | `POST /goals` creates the goal; Goal detail polls `GET /goals/{id}` every 2 s while it runs and stops on the first terminal status, observing **completed** or **failed** (not stuck on pending/running). | Screenshot/notes of the terminal status and detail screen; note that polling stopped. |

## 5. Profile-mode frame timings (10-turn streaming demo)

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 5a | With a device attached, run `cd mobile && flutter run --profile -d <device>`. Open DevTools timeline / performance overlay, then run a 10-turn streaming demo (10 consecutive turns, mixing plain text, markdown and a tool call). | Record the device model, Android version, observed frame timings and whether the 16 ms frame budget holds (no sustained jank / UI-thread frames over 16 ms during streaming). If DevTools timeline is unavailable, use a visual substitute: a profile run plus documented observation from the performance overlay/noted behaviour and say so explicitly. | Device model, Android version, DevTools export or screenshot with frame timings, and a yes/no on the 16 ms budget (or the documented substitute and observation). |

## 6. Appearance

| Step | Action | Expected result | Evidence to record |
|---|---|---|---|
| 6a | Set system text scale to 2.0 (largest font) and open Chat, Sessions, Goals, Status on the small screen. | Text scale 2.0 renders with no overflow, clipping or truncated controls on a real small screen; content scrolls and 48 dp touch targets remain reachable. | Screenshots of each screen at text scale 2.0; note any overflow/clipping as a failure. |
| 6b | Switch between dark and light themes (Status screen). | Both themes are readable with the design-system contrast; dark is the default and light is composed from the same token roles. | Screenshots in dark and light of Chat and Status. |
| 6c | Turn system reduced motion on, then off, and watch the mascot and reasoning breathing. | With reduced motion on, the mascot and reasoning breathing are static (no animation); with it off, they breathe. | Notes/screenshots for reduced motion on and off. |
| 6d | Turn system haptics on, then off, and observe a mascot state change (for example sending a turn). | `lightImpact` fires on the mascot state change only when system haptics are enabled; nothing fires when haptics are off. | Notes for haptics on and off with the expected behaviour. |

## Results record

### Header facts

| Field | Value |
|---|---|
| Device model | `<to be filled by the owner>` |
| Android version | `<to be filled by the owner>` |
| APK git SHA | `<to be filled by the owner>` |
| APK sha256 | `<to be filled by the owner>` |
| Server version/commit | `<to be filled by the owner>` |
| Date | `<to be filled by the owner>` |
| Tester | `<to be filled by the owner>` |

### Results table

One row per scope item. Leave the device rows empty/placeholder until the owner's
physical pass; fill Pass/Fail/Blocked and the evidence or issue link.

| # | Item | Pass/Fail/Blocked | Evidence or issue link |
|---|---|---|---|
| 1 | Pairing over Tailscale (test connection, save, token read back, unpair) | `<empty — owner>` | `<empty — owner>` |
| 2 | Streaming turn end-to-end (text, tool card, consent `approve` / `approve for this session` / `deny`, `ask_user`, markdown/code block, error + Retry) | `<empty — owner>` | `<empty — owner>` |
| 3 | Sessions list/open/end/resume against real data | `<empty — owner>` | `<empty — owner>` |
| 4 | Goal create + poll to terminal status (`completed`/`failed`) | `<empty — owner>` | `<empty — owner>` |
| 5 | Profile-mode frame timings on a 10-turn streaming demo (16 ms budget) | `<empty — owner>` | `<empty — owner>` |
| 6 | Appearance (text scale 2.0, dark/light, reduced motion on/off, haptics on/off) | `<empty — owner>` | `<empty — owner>` |

## Automated run results

Automated checks were run on this branch on **2026-12-28**; the device rows above stay
empty until the owner's physical pass. Commands run: `tests/app/demo/mobile-device-verification.sh live --fixture` and
`tests/app/demo/mobile-device-verification.sh preflight` (which runs `flutter pub get`,
`flutter analyze`, `flutter test`, `flutter build apk --release` in `mobile/`). These
blocks are printed by the script and pasted here verbatim.

### `tests/app/demo/mobile-device-verification.sh live --fixture`

### Automated run — live --fixture (http://127.0.0.1:55647) — 2026-12-28 13:26 UTC

| Check | Result | Evidence |
|---|---|---|
| GET /health (no token) -> 200 components + version | PASS | HTTP 200; components=database,mqtt,llm; version=0.1.0 |
| GET /sessions?limit=20 (no token) -> 401 | PASS | HTTP 401 |
| GET /sessions?limit=20 (with token) -> 200 | PASS | HTTP 200; sessions=0 |
| POST /sessions -> id | PASS | HTTP 200; id=91c798fe-3ac9-47ee-9db1-8e52544c1414 |
| POST /sessions/{id}/resume -> 200 | PASS | HTTP 200; state=active |
| POST /chat/stream -> SSE framing + done fields | PASS | HTTP 200; frames=thinking,text,text,done; done_fields=final_message,tool_calls,iterations; iterations=1 |
| matrix: text turn -> thinking/text then done | PASS | frames=thinking,text,text,done; done_fields=final_message,tool_calls,iterations |
| matrix: tool turn -> tool_start + tool_done same call id | PASS | tool=fixture_tool; call_id=call-fixture-tool-1; paired=True |
| matrix: consent answer "approve" | PASS | decision=approve; tool_start=1; tool_done=1 |
| matrix: consent answer "approve for this session" | PASS | decision=approve_session; tool_start=1; tool_done=1 |
| matrix: consent answer "deny" | PASS | decision=deny; tool_start=0; tool_done=0 |
| matrix: consent options == CONSENT_OPTIONS | PASS | options=approve + approve for this session + deny; equals CONSENT_OPTIONS=True |
| matrix: ask_user -> question + options, reply completes turn | PASS | question=Which option do you want?; options=Option A + Option B; reply_done=True |
| matrix: error frame -> session stays usable, retry succeeds | PASS | error_code=max_iterations; retry_done=True; same_session=True |
| GET /sessions/{id}?limit=50 -> 200 messages list | PASS | HTTP 200; messages=23 |
| POST /sessions/{id}/end -> state ended | PASS | HTTP 200; state=ended |
| POST /goals (mobile-verify-) -> id | PASS | HTTP 200; id=90add9f1-4843-4482-816c-26be6e137c31; description=mobile-verify-fixture-1798464402 |
| GET /goals/{id} poll -> terminal status | PASS | terminal=completed; polls=2; last_status=running |
| POST /sessions/{id}/resume after end -> 404 (terminal) | PASS | HTTP 404; state=ended |
| matrix: session end/resume -> ended then resume 404 | PASS | resume_200=True; end_state=ended; resume_after_end=404 |
| matrix: goal create + poll -> terminal status | PASS | terminal=completed; polls=2; description_prefix=mobile-verify- |

**Verdict:** PASS (21/21 checks passed)

### `tests/app/demo/mobile-device-verification.sh preflight`

Run with the Android toolchain environment (`JAVA_HOME`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`)
pointed at `/mnt/muletto/workspace/.local/toolchain`.

### Automated run — preflight — 2026-12-28 13:10 UTC

| Check | Result | Evidence |
|---|---|---|
| flutter --version | PASS | Flutter 3.44.2 • channel stable • https://github.com/flutter/flutter.git |
| Dart version | PASS | Dart 3.12.2 |
| flutter devices | PASS | Found 2 connected devices: |
| flutter pub get | PASS | $ flutter pub get; exit 0 |
| flutter analyze | PASS | $ flutter analyze; exit 0 |
| flutter test | PASS | $ flutter test; exit 0 |
| flutter build apk --release | PASS | $ flutter build apk --release; exit 0 |
| APK sha256 | PASS | /mnt/muletto/workspace/cortex-mobile-device-verification/mobile/build/app/outputs/flutter-apk/app-release.apk sha256=9068c32898a5dd46407ebe194e9e32e1d83340699f511a3fbfae0abd2c925f24 |
| Tailnet URL | INFO | http://100.84.179.16:8000 |

**Verdict:** PASS (8/8 checks passed)

### `live` against the live Cortex instance

Not run here — needs a token from the owner (`uv run cortex token:create phone`). When a
token and the live instance are available, run:

```bash
CORTEX_BASE_URL=http://100.84.179.16:8000 CORTEX_TOKEN=<token> \
  tests/app/demo/mobile-device-verification.sh live
```

Goal polling is bounded by `CORTEX_GOAL_TIMEOUT_S` seconds (default 120, capped at 600).

## Closing step

- Any failing row is filed as a **focused issue on GitHub with device + repro** (the exact
  action, observed vs expected, device model/Android version, APK SHA and server
  version/commit) and the issue link is recorded in the results table — or it is fixed in
  a follow-up ticket, never mixed into this verification change.
- Once the physical pass is done, update `docs/specs/mobile-app.md` § **Not done** with
  the result and date, closing the deferred physical-device/16 ms-frame-budget and
  live-instance claims if every row passed.
