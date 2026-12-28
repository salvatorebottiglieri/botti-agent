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
