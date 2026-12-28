---
feature: mobile-home-widget
repo: salvatorebottiglieri/botti-agent
branch: feat-250-mobile-home-widget
tracker: #250
---

# Mobile home widget and launcher shortcuts

> Tracker: issue #250. Parent contract: [`mobile-app.md`](mobile-app.md), ADR-0032.

## Phase plan

| Phase | Decision | Reason | Condition | Demo |
|---|---|---|---|---|
| 1 · Design & alignment | run | spec, premises, model and design answers | — | — |
| 2 · Product review | run | widget and shortcuts are home-screen UI (layout, launcher labels) | — | — |
| 3 · System architecture | run | native widget/token seam and the keystore boundary | — | — |
| 4 · Tickets | run | shortcuts, widget provider, presence data | — | — |
| 5 · Program design | run | widget native bridge and refresh contract | — | — |
| 6 · Implement-loop | run | — | — | lib |

Approved: 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)"

## Review level

| Field | Value |
|---|---|
| Paths | `docs/specs/mobile-home-widget.md`, `mobile/lib/`, `mobile/test/`, `mobile/android/app/src/main/` |
| Stored data | no |
| Public surface | no |
| Tickets | 1 |
| Suggested | med — read paths: docs/specs/mobile-home-widget.md, mobile/android/app/src/main/, mobile/lib/, mobile/test/; stored data: no; public surface: no; tickets: 1; not low because mobile/android/app/src/main/ is code, not a document or a test |
| Decision | med |
| Approved | 2026-12-28, owner in chat — "Approva piani, review suggerito (Recommended)" |
