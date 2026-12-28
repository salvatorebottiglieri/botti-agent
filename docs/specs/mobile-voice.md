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
