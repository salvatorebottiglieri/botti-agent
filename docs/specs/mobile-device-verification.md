---
feature: mobile-device-verification
repo: salvatorebottiglieri/botti-agent
branch: feat-254-mobile-device-verification
tracker: #254
---

# Mobile device verification — checklist and scripts for a physical device

> Tracker: issue #254. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | verification checklist, premise falsification and model | — | — |
| 2 · Product review | skip | no UI: checklist and verification scripts only | — | — |
| 3 · System architecture | skip | verification preparation only: no architecture change | — | — |
| 4 · Tickets | run | checklist, device run, live-instance script | — | — |
| 5 · Program design | skip | no production code or program-design signatures; checklist and scripts only | — | — |
| 6 · Implement-loop | run | — | — | cli |

Approved: 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-device-verification.md`, `docs/verification/`, `tests/app/demo/mobile-device-verification.sh` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | low — read paths: docs/specs/mobile-device-verification.md, docs/verification/, tests/app/demo/mobile-device-verification.sh; stored data: no; public surface: no; tickets: 1 |
| Decision | low |
| Axis | spec |
| Approved | 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)" |

## Problem Statement

The Android client in `mobile/` is covered by widget and unit tests and a CI-built, debug-signed
APK, but its two real-world claims are still unverified: the release APK has never run on a
physical device or emulator (so the 16 ms frame budget during a 10-turn streaming demo and the
appearance on a real screen are unverified), and the app has never been driven against a live
Cortex instance (every API interaction is verified against route code, shipped shapes and a
fake) — see `docs/specs/mobile-app.md` § *Not done*. The owner has an Android phone on the
tailnet (`xiaomi-14t-pro`, online) and a healthy Cortex reachable at
`http://100.84.179.16:8000`; this machine has no Android device, no emulator and no `adb`, and
only the Linux and Chrome Flutter devices, which the app does not declare as platforms. So the
physical pass belongs to the owner — but nothing yet tells them exactly what to do on the phone,
what to record, or how to tell a client bug from a network or server one, and nothing exercises
the HTTP/SSE contract the app consumes against a real live instance before they pick the phone up.

## Solution

A verification package that prepares the owner's physical pass and runs everything that can be
checked without a phone. No change to the app, the server, or any route.

1. **Owner checklist** — `docs/verification/mobile-device-verification.md`: one section per item
   of issue #254's list, each with the action, the expected result and the evidence to record:
   - pairing over Tailscale: `http://<tailnet>:8000`, Test connection, save, token read back,
     unpair;
   - a streaming turn end-to-end: text, tools, consent (`approve`, `approve for this session`,
     `deny`), `ask_user`, markdown/code blocks, error with Retry;
   - sessions list/open/end/resume against real data; goal create + poll to terminal status;
   - profile-mode frame timings (`flutter run --profile` + DevTools timeline) on a 10-turn
     streaming demo, recording the device model, Android version and result;
   - appearance at text scale 2.0 on the small screen, dark and light, reduced motion on/off,
     system haptics on/off.
   A results table pins device, Android version, APK git SHA + `sha256`, date and pass/fail per
   item; a failing row is filed as a focused issue with device + repro (or fixed in a follow-up
   ticket); the closing step updates `docs/specs/mobile-app.md` § *Not done* with the result and
   date.
2. **Automated checks** — `tests/app/demo/mobile-device-verification.sh`:
   - `preflight`: runs the CI `mobile` job commands in `mobile/` (`flutter analyze`,
     `flutter test`, `flutter build apk --release`) and prints Flutter/Dart versions, the APK
     path and its SHA-256, the attached Flutter devices and the tailnet URL of this machine.
     Exits 0 only if all pass, and states plainly that no Android device is attached here.
   - `live`: drives the same HTTP/SSE sequence the client performs — `GET /health` without a
     token, `GET /sessions?limit=20` (401 without token, 200 with it), `POST /sessions`,
     `POST /chat/stream` asserting the SSE framing and the `done` field names (`final_message`,
     `tool_calls`, `iterations`), `GET /sessions/{id}?limit=50`, `POST /sessions/{id}/end`,
     `POST /sessions/{id}/resume`, `POST /goals`, `GET /goals/{id}` polled to a terminal status
     (`completed`/`failed`) — against `--base-url` + `--token` (`CORTEX_BASE_URL`,
     `CORTEX_TOKEN`), default `http://127.0.0.1:8000`, with goal polling bounded by
     `CORTEX_GOAL_TIMEOUT_S` (default 120 s, capped at 600 s). Every artefact it creates
     is prefixed `mobile-verify-`, and the session it opens is ended at the end.
   - `live --fixture`: boots the real FastAPI app with a fake in-memory pool and a scripted LLM
     (the shape of `tests/app/demo/admin-panel-server.py`) and runs the deterministic matrix
     without touching the owner's data or credentials: a text turn, `tool_start`/`tool_done`, a
     `consent_requested` answered with each of the three `CONSENT_OPTIONS` labels read from
     `src/cortex/shared/access.py`, `ask_user` + reply, an `error` frame + Retry (a second turn
     on the same session), session end/resume, and goal create + poll to terminal.
   - the script prints a markdown result block that can be pasted into the checklist's results
     table; exit code is the verdict.

### Decisions taken inside the approved plan (L-007)

- **Owner pass vs automated checks**: the owner's "Sessione prepara, tu provi" is made concrete
  as a checklist + script split. The script does not fake a phone or run the Android UI on
  Linux/Chrome (the app has only an `android/` platform directory, P2).
- **Fixture is the deterministic home of consent/ask_user/error**: a live LLM's choices are not
  reproducible, so `--fixture` asserts the full event matrix (tool, consent labels, ask_user,
  error/Retry, goal terminal poll); `live` asserts only deterministic contract facts (auth,
  session lifecycle, SSE framing and `done` field names, goal create + terminal poll) and reports
  the event names it observed without asserting the model's choices.
- **Live mode proves the path the phone will use**: the running instance answers on loopback and
  on the tailnet address (P3); the default target is loopback, `--base-url` accepts the tailnet
  address. The running container predates this branch (P13), so the checklist records the server
  version/commit with the device result and tells the owner to run the server under test when
  closing the pass.
- **No app or server code change**: anything the physical pass finds is filed as a focused issue
  with device + repro (or fixed in a follow-up ticket), per issue #254.
- **Results record lives in the checklist doc**: the automated results from phase 6 are pasted
  in; the owner's device rows stay empty until the physical pass, and updating
  `docs/specs/mobile-app.md` § *Not done* with the result and date is the checklist's closing
  step (not done by this feature, because the device pass has not happened yet).

Out of scope: iOS; fixing bugs the pass may find; adding an emulator or installing `adb` here;
changing any API route or the mobile client.

## User Stories

1. As the owner, I want one checklist covering pairing over Tailscale, a streaming turn (consent,
   `ask_user`, error with Retry), sessions and goals, profile frame timings and appearance
   settings, so that I can run the physical pass on my phone without inventing steps.
2. As the owner, I want each checklist step to state the exact action, the expected result and
   the evidence to record, so that pass or fail is unambiguous and reproducible.
3. As the owner, I want a results table that pins device model, Android version, APK git SHA +
   `sha256` and date, so that every result is attributable to an exact build.
4. As the owner, I want the preflight to run the CI mobile commands and print the APK path and
   checksum, so that I install exactly the verified artefact.
5. As the owner, I want live-instance checks that drive the same endpoints and SSE frames the app
   uses (including the verbatim consent labels), so that server/client drift is caught before I
   pick up the phone.
6. As the owner, I want the live checks to target my running Cortex over loopback or the tailnet
   address with a token I supply, so that the check proves the same network path the phone will
   use.
7. As the owner, I want a fixture mode that boots the real API app with fakes, so that the
   deterministic scenarios (consent labels, `ask_user`, error/Retry, goal terminal poll) run
   without touching my live sessions, goals, tokens or data.
8. As the owner, I want the checklist to name the 10-turn streaming demo and where to read frame
   timings (`flutter run --profile` + DevTools timeline), so that the frame-budget claim is
   confirmed or refuted on the real device.
9. As the owner, I want the appearance checks spelled out at text scale 2.0 on a small screen in
   dark and light, with reduced motion and system haptics each on and off, so that nothing in the
   design system is left untested on a real display.
10. As a maintainer, I want a failure found on the device filed as a focused issue with device
    and repro (or fixed in a follow-up ticket), so that this feature does not become an
    unreviewed bug-fix batch.
11. As a maintainer, I want the closing step that records the result and date in
    `docs/specs/mobile-app.md` § *Not done*, so that the deferred claims are either closed or
    stay visible as open.
12. As a maintainer, I want the automated runs to print a paste-ready markdown result block and
    fail loudly with a non-zero exit code, so that the checklist record is not transcribed by
    hand.

## Premises

Measured on 2026-12-28 in this worktree
(`feat-254-mobile-device-verification@20317eb`), against the live instance running on this host.

| # | Premise | Command | Output | Verdict |
|---|---|---|---|---|
| P1 | No Android device or emulator is attached; `adb` is not installed | `flutter devices --machine \| jq -r '.[] \| "\(.id) \(.targetPlatform)"' ; command -v adb \|\| echo "adb absent"` | `linux linux-x64`<br>`chrome web-javascript`<br>`adb absent` | Confirmed |
| P2 | The app declares no Linux/web platform directory, so it cannot be run on the two Flutter devices present | `ls mobile` | `README.md analysis_options.yaml android assets lib pubspec.lock pubspec.yaml test` | Confirmed |
| P3 | No live Cortex instance is reachable here (as `mobile-app.md` § *Not done* implies: "no token or server was available") | `curl -sS -m 3 -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/health; curl -sS -m 5 -o /dev/null -w '%{http_code}\n' http://100.84.179.16:8000/health` | `200`<br>`200` | Falsified — a healthy instance answers on loopback and on the tailnet address; live mode can target it (a token is still needed, P9) |
| P4 | Tailscale is up on this host and an Android phone is on the tailnet | `tailscale ip -4; tailscale status \| awk '$4=="linux" \|\| $4=="android" {print $1, $2, $4}'` | `100.84.179.16`<br>`100.84.179.16 muletto linux`<br>`100.84.113.30 fedora linux`<br>`100.86.154.43 pc-acn linux`<br>`100.110.221.81 raspberrypi linux`<br>`100.96.191.79 salvatore-omen linux`<br>`100.112.31.9 xiaomi-14t-pro android`<br>`100.102.164.60 xiaomi-redmi-note-8t android` | Confirmed — `xiaomi-14t-pro` is an online candidate device |
| P5 | No `docs/verification/` directory and no mobile-device verification script exist yet | `ls -d docs/verification 2>&1; ls tests/app/demo` | `ls: cannot access 'docs/verification': No such file or directory`<br>`admin-panel-server.py`<br>`admin-panel.mjs` | Confirmed |
| P6 | A precedent exists for booting the real FastAPI app with fakes in a demo harness | `grep -n "class FakePool\|from cortex.api.main import create_api_app\|app = create_api_app" tests/app/demo/admin-panel-server.py` | `229:class FakePool:`<br>`425:    from cortex.api.main import create_api_app`<br>`466:    app = create_api_app(get_settings())` | Confirmed |
| P7 | Local Flutter matches the CI pin and CI runs the four mobile commands | `flutter --version \| head -1; grep -n "flutter-version" .github/workflows/ci.yml` | `Flutter 3.44.2 • channel stable • https://github.com/flutter/flutter.git`<br>`144:          flutter-version: 3.44.2` | Confirmed |
| P8 | `/health` answers without a token and data routes reject a missing token with 401 | `curl -sS -m 3 -o /dev/null -w 'health=%{http_code}\n' http://127.0.0.1:8000/health; curl -sS -m 3 -o /dev/null -w 'sessions=%{http_code}\n' http://127.0.0.1:8000/sessions` | `health=200`<br>`sessions=401` | Confirmed |
| P9 | The worktree carries no `.env` or token, so live mode needs a token supplied by the caller (or fixture mode) | `ls .env 2>&1` | `ls: cannot access '.env': No such file or directory` | Confirmed |
| P10 | `docs/specs/mobile-app.md` § *Not done* still records the two unverified claims | `grep -n "physical device or emulator\|not been driven against a live" docs/specs/mobile-app.md` | `350:- The release APK has been built but not run on a physical device or emulator: this environment`<br>`353:- The app has not been driven against a live Cortex instance (no token or server was available);` | Confirmed |
| P11 | The route surface the app calls exists in the API | `ls src/cortex/api/routes` | `__init__.py admin_auth.py admin_panel.py chat.py goals.py health.py minions.py sessions.py` | Confirmed |
| P12 | The consent labels the app must send are pinned to the Python source by a mobile test | `grep -n "access.py" mobile/test/consent_options_test.dart` | `16:  expect(declaration, isNotNull, reason: 'CONSENT_OPTIONS not found in access.py');`<br>`25:  final python = File('../src/cortex/shared/access.py');` | Confirmed |
| P13 | The running container predates this branch, so live checks validate the deployed instance's contract, not the branch's | `docker inspect cortex-app --format '{{.Config.Image}} created={{.Created}}'; git log -1 --format='%D %h %ci'` | `botti-agent-cortex created=2026-12-25T13:29:55.955053247Z`<br>`HEAD -> feat-254-mobile-device-verification 20317eb 2026-12-28 10:39:13 +0000` | Confirmed |

## Model

### Lifecycle inventory

| Entity | Moves in time? | Statechart |
|---|---|---|
| `Verification run` (the checklist's results record, filled by the script and the owner) | yes — outcome/status advances through the pass | required |
| `Checklist item` | no — static prompt with a pass/fail cell | — |
| `APK` | no — build artefact (built, hashed) | — |
| `Session`, `Goal` | yes, already in the server — created, listed, opened, ended, resumed and polled by the checks | no new statechart — existing server lifecycles, unchanged by this feature |

### Elements

| ID | Kind | Code | Source |
|---|---|---|---|
| `mobile-device-verification.sh` | module | design-time — `tests/app/demo/mobile-device-verification.sh` | to fill in phase 6 |
| `mobile-device-verification.md` | doc | design-time — `docs/verification/mobile-device-verification.md` | to fill in phase 6 |
| `CortexApi` | entity | `mobile/lib/src/api/cortex_api.dart` | `mobile/lib/src/api/cortex_api.dart` (call list the checks mirror) |
| `POST /chat/stream` | route | `cortex.api.routes.chat.chat_stream` | `src/cortex/api/routes/chat.py:126` |
| `/sessions` | route | `cortex.api.routes.sessions` | `src/cortex/api/routes/sessions.py` |
| `/goals` | route | `cortex.api.routes.goals` | `src/cortex/api/routes/goals.py` |
| `/health` | route | `cortex.api.routes.health.health_check` | `src/cortex/api/routes/health.py` |
| `CONSENT_OPTIONS` | symbol | `cortex.shared.access.CONSENT_OPTIONS` | `src/cortex/shared/access.py:209` |
| `admin-panel-server.py` | module | `tests/app/demo/admin-panel-server.py` | fixture precedent |
| `Live Cortex` | external | `http://100.84.179.16:8000` (running container) | measured P3 |
| `Fixture Cortex` | external | real API app + fake pool + scripted LLM | design-time |
| `Phone` | external | owner's Android device on the tailnet (`xiaomi-14t-pro`) | measured P4 |

### Flow

Automated checks (no phone):

```mermaid
flowchart LR
  Session --> Script["mobile-device-verification.sh"]
  Script -->|preflight| Flutter["flutter analyze / test / build apk"]
  Flutter --> APK["release APK + sha256"]
  Script -->|live or --fixture| Cortex["Cortex API"]
  Cortex -->|health, sessions, SSE frames, goals| Script
  Script --> Result["markdown result block + exit code"]
```

Owner's physical pass:

```mermaid
flowchart LR
  Owner --> Checklist["docs/verification checklist"]
  Checklist --> Pair["Pair over tailnet"]
  Pair --> Turn["Streaming turn: text, tools, consent, ask_user, error"]
  Turn --> SessionsGoals["Sessions and goals"]
  SessionsGoals --> Profile["Profile-mode frame timings, 10-turn demo"]
  Profile --> Appearance["Text scale 2.0, dark/light, reduced motion, haptics"]
  Appearance -->|all pass| Record["Record result, update mobile-app.md Not done"]
  Appearance -->|failure| Issue["Focused issue with device + repro"]
```

### Sequence

```mermaid
sequenceDiagram
  participant Script as mobile-device-verification.sh
  participant API as Cortex API
  Script->>API: GET /health (no token)
  API-->>Script: 200 components + version
  Script->>API: GET /sessions?limit=20 (no token)
  API-->>Script: 401
  Script->>API: POST /sessions
  API-->>Script: 200 session id
  Script->>API: POST /chat/stream
  API-->>Script: SSE frames (text/tool/consent/ask_user/done/error)
  Script->>API: GET /sessions/{id}?limit=50
  API-->>Script: 200 session + messages
  Script->>API: POST /sessions/{id}/end then /resume
  API-->>Script: 200 state
  Script->>API: POST /goals then poll GET /goals/{id}
  API-->>Script: 200 goal, terminal completed/failed
```

### State machines

### Verification run

```mermaid
stateDiagram-v2
  %% Verification run
  [*] --> Prepared
  Prepared --> AutomatedGreen : preflight + live checks exit 0
  Prepared --> Blocked : automated check fails
  Blocked --> Prepared : fix or file issue
  AutomatedGreen --> AwaitingDevicePass : no Android device on this machine
  AwaitingDevicePass --> Passed : owner records every checklist row pass
  AwaitingDevicePass --> Failed : owner records a failing row with device + repro
  Passed --> Recorded : results table filled, mobile-app.md Not done updated
  Failed --> Recorded : focused issue filed with device + repro
  Recorded --> [*]
```

The states are documented outcomes in the checklist's results table, not code enum values.

## Design answers

| # | Question | Answer |
|---|---|---|
| Q1 | Physical-device verification: how do we handle it? | 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)" |

## Approvals

| Target | Approved | Digest | Signature |
|---|---|---|---|
| Design answers | 2026-12-28, owner in chat — "Sessione prepara, tu provi (Recommended)" | sha256:570c4d7e67b260208ffc330ff1001c686c4de3bb84d5f95c319b4f0c19dbf7e4 | sig:rmT7LEW6Uy4nl8IolUwbgIWYdmuwI4SwNEp3ILaO9nrHMgLhzNjiLeUQThizv6TCJTOAiRvHefS/SziZ1MeqDQ== |

## Tickets

- #268 — Mobile device verification: owner checklist, preflight and live-instance checks. Blocked by: none. One ticket because the review level is `low` with `Tickets: 1`: delivers the owner checklist in `docs/verification/mobile-device-verification.md` and `tests/app/demo/mobile-device-verification.sh` (`preflight`, `live`, `live --fixture`), runs the automated checks on the branch and records the paste-ready result block in the checklist; the physical-device pass and the `docs/specs/mobile-app.md` § *Not done* closing update stay with the owner.

## Traceability

| RF | Tests | NFR |
|---|---|---|
| AC-1 | `tests/unit/test_mobile_device_verification.py::test_checklist_covers_every_scope_item` | — |
| AC-2 | `tests/unit/test_mobile_device_verification.py::test_checklist_results_table_closing_step_and_automated_block` | — |
| AC-3 | `tests/unit/test_mobile_device_verification.py::test_preflight_with_stub_flutter_runs_ci_commands_and_hashes_apk`, `tests/unit/test_mobile_device_verification.py::test_preflight_fails_when_flutter_test_fails` | — |
| AC-4 | `tests/unit/test_mobile_device_verification.py::test_live_fixture_end_to_end_matrix_and_markdown_block`, `tests/unit/test_mobile_device_verification.py::test_live_unreachable_base_url_exits_nonzero_and_never_prints_token`, `tests/unit/test_mobile_device_verification.py::test_live_env_base_url_and_token_are_used_without_printing_token` | — |
| AC-5 | `tests/unit/test_mobile_device_verification.py::test_live_fixture_end_to_end_matrix_and_markdown_block` | — |
| AC-6 | `tests/unit/test_mobile_device_verification.py::test_checklist_results_table_closing_step_and_automated_block` | — |

## Delivery

- #268 — PR: https://github.com/salvatorebottiglieri/botti-agent/pull/271 · Model: docs/models/mobile-device-verification.md · Mutation: n/a — waived at review level low
